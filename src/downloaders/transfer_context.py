"""Per-job transfer state shared by every file a job downloads.

One :class:`TransferContext` is created per job (CLI run, batch URL, or web
job) and handed to every ``MediaDownloader`` of that job, including the
album retry pass:

- ``settings``: the job's resolved :class:`~src.config.TransferSettings`
  (built-in < env < per-job value), resolved once.
- ``governor``: the job's own :class:`ConnectionGovernor`, sized
  ``max(settings.max_connections, max_workers)`` so a worker is never starved
  of a slot; every segment worker and single stream holds one slot. When
  ``MAX_TOTAL_CONNECTIONS`` is set, the job governor's parent is the one
  process-wide :func:`process_ceiling`, so a slot counts against both.
- ``cancel_event``: set by the web cancel endpoint or by Ctrl-C in the CLI;
  workers check it between chunks and before every backoff sleep, so a
  cancel stops the transfer within one chunk and leaves a resumable partial.
- ``skipped_tasks``: task ids the user asked to skip for this job (web UI
  only; the CLI never populates it). :meth:`TransferContext.task_stop_event`
  hands the downloaders an ``Event``-compatible view that is set when the job
  is cancelled *or* when that one task is skipped, so a skip stops a single
  file between chunks without touching the job-wide cancel flag.
- ``started_at``: wall-clock start of the job; files modified since then
  belong to this run and are never treated as leftovers of an old build.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from src import config
from src.config import MAX_WORKERS, TransferSettings, resolve_transfer_settings

from .connection_governor import ConnectionGovernor

if TYPE_CHECKING:
    from argparse import Namespace


class EventLike(Protocol):
    """Structural type for the stop/cancel events the chunk loops poll.

    ``threading.Event`` satisfies it, and so does :class:`_TaskStopEvent`
    (the per-task view): the downloaders only ever call ``is_set()`` and
    ``wait()``, so either can be handed to the same slot/chunk machinery.
    """

    def is_set(self) -> bool:
        """Whether the event has been set."""
        ...

    def wait(self, timeout: float | None = ...) -> bool:
        """Block until set or ``timeout`` expires; True when set."""
        ...

_CEILING_LOCK = threading.Lock()
#: Poll slice for :meth:`_TaskStopEvent.wait` (matches the governor's 0.2 s).
_WAIT_POLL_SECONDS = 0.2
_CEILING: ConnectionGovernor | None = None


def process_ceiling() -> ConnectionGovernor | None:
    """The process-wide governor for ``MAX_TOTAL_CONNECTIONS``; ``None`` when unset (0).

    Built once and shared by every job; rebuilt only if the configured limit
    changes (tests reload the config).
    """
    global _CEILING  # pylint: disable=global-statement
    limit = int(config.MAX_TOTAL_CONNECTIONS)
    if limit <= 0:
        return None
    with _CEILING_LOCK:
        if _CEILING is None or _CEILING.limit != limit:
            _CEILING = ConnectionGovernor(limit)
        return _CEILING


class _TaskStopEvent:
    """``threading.Event``-compatible view: set when the job is cancelled OR
    when this one task id is user-skipped.

    The downloaders only ever call ``is_set()`` / ``wait()`` on the event they
    are handed, so this duck type lets a per-task skip stop a single file
    between chunks without touching the job-wide cancel flag.
    """

    def __init__(self, ctx: "TransferContext", task_id: int) -> None:
        self._ctx = ctx
        self._task_id = task_id
        self._own = threading.Event()

    def is_set(self) -> bool:
        """True when the job is cancelled or this task was skipped."""
        return (
            self._ctx.cancel_event.is_set()
            or self._own.is_set()
            or self._ctx.is_task_skipped(self._task_id)
        )

    def set(self) -> None:
        """Set only this task's view (the job-wide cancel flag is untouched)."""
        self._own.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until set or ``timeout`` expires; True when set.

        Both wake sources are honoured: the wait returns as soon as the
        job-wide cancel flag is set *or* this task is skipped, so swapping
        a chunk loop's event over to this view never lets a cancel or a
        skip sit out a backoff sleep.
        """
        if self.is_set():
            return True
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            poll = (
                _WAIT_POLL_SECONDS
                if deadline is None
                else max(0.0, min(_WAIT_POLL_SECONDS, deadline - time.monotonic()))
            )
            if self._own.wait(poll):
                return True
            if self.is_set():
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return False


@dataclass
class TransferContext:
    """Settings, connection cap and cancel flag for one job."""

    settings: TransferSettings
    governor: ConnectionGovernor
    cancel_event: threading.Event = field(default_factory=threading.Event)
    started_at: float = field(default_factory=time.time)
    # Task ids the user asked to skip for this job (web UI only; the CLI
    # never populates it). Keyed by the manager-assigned task id so the
    # download pipeline can honour a skip without knowing the web layer.
    skipped_tasks: set[int] = field(default_factory=set)
    _skip_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def cancelled(self) -> bool:
        """Whether the job has been cancelled."""
        return self.cancel_event.is_set()

    def skip_task(self, task_id: int) -> None:
        """Mark one task as skipped by the user; idempotent."""
        with self._skip_lock:
            self.skipped_tasks.add(task_id)

    def is_task_skipped(self, task_id: int) -> bool:
        """Whether the user has asked to skip ``task_id``."""
        with self._skip_lock:
            return task_id in self.skipped_tasks

    def task_stop_event(self, task_id: int) -> "_TaskStopEvent":
        """Event view for one task: set when the job is cancelled OR it is skipped.

        Hand this to the chunk loops in place of ``cancel_event`` so a user
        skip stops a single file without disturbing the rest of the job.
        """
        return _TaskStopEvent(self, task_id)


def make_transfer_context(
    args: Namespace | None, *, cancel_event: threading.Event | None = None,
    ceiling: ConnectionGovernor | None | object = ...,
) -> TransferContext:
    """Resolve the job's settings and build its governor and cancel flag.

    ``ceiling`` defaults to :func:`process_ceiling`; pass ``None`` for none.
    """
    settings = resolve_transfer_settings(args)
    max_workers = getattr(args, "max_workers", MAX_WORKERS) or MAX_WORKERS
    parent = process_ceiling() if ceiling is ... else ceiling
    assert parent is None or isinstance(parent, ConnectionGovernor)
    governor = ConnectionGovernor(max(settings.max_connections, int(max_workers)), parent=parent)
    return TransferContext(
        settings=settings,
        governor=governor,
        cancel_event=cancel_event if cancel_event is not None else threading.Event(),
    )

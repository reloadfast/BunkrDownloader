"""Unit tests for src/url_utils URL-shape validation.

Pins the raise-based contract: unrecognised URL shapes must raise
``ValueError`` (recoverable), never ``SystemExit`` (which kills the web
event loop mid-batch).
"""

# pylint: disable=missing-function-docstring

from __future__ import annotations

import pytest

from src.url_utils import check_url_type, get_album_id


class TestCheckUrlType:
    """check_url_type() returns a bool or raises ValueError — never exits."""

    def test_album_url_is_true(self) -> None:
        assert check_url_type("https://bunkr.cr/a/sam2uHCq") is True

    def test_file_url_is_false(self) -> None:
        assert check_url_type("https://bunkr.cr/f/zvBvVQXA6lgQx") is False

    def test_trailing_slash_tolerated(self) -> None:
        assert check_url_type("https://bunkr.cr/a/sam2uHCq/") is True

    def test_unknown_shape_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Invalid URL format"):
            check_url_type("https://cdn9.bunkr.ru/some/file.jpg")

    def test_host_only_url_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Invalid URL format"):
            check_url_type("https://bunkr.cr/")

    def test_raises_value_error_not_system_exit(self) -> None:
        """SystemExit is a BaseException — an ``except Exception`` arm misses it."""

        with pytest.raises(ValueError):
            check_url_type("https://example.com/nope")


class TestGetAlbumId:
    """get_album_id() is total: it never raises and never exits."""

    def test_returns_last_segment(self) -> None:
        assert get_album_id("https://bunkr.cr/a/sam2uHCq") == "sam2uHCq"

    def test_empty_string_degrades_to_empty(self) -> None:
        assert get_album_id("") == ""

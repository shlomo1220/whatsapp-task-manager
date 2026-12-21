from datetime import UTC, datetime

import pytest

from app.tasks.time import local_datetime_to_utc


def test_regular_local_time_is_converted_to_utc() -> None:
    result = local_datetime_to_utc(datetime(2026, 1, 15, 18, 30), "Asia/Jerusalem")

    assert result == datetime(2026, 1, 15, 16, 30, tzinfo=UTC)


def test_nonexistent_time_during_dst_jump_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not exist"):
        local_datetime_to_utc(datetime(2026, 3, 27, 2, 30), "Asia/Jerusalem")


def test_ambiguous_time_during_dst_fall_is_rejected() -> None:
    with pytest.raises(ValueError, match="is ambiguous"):
        local_datetime_to_utc(datetime(2026, 10, 25, 1, 30), "Asia/Jerusalem")


def test_local_time_outside_utc_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="outside the supported range"):
        local_datetime_to_utc(datetime(1, 1, 1, 0, 0), "Asia/Jerusalem")

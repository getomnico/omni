from datetime import UTC, datetime, timedelta

import pytest

from agents.cron_utils import compute_next_run, is_due, validate_schedule

pytestmark = pytest.mark.unit

BASE = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def test_interval_next_run_adds_seconds():
    assert compute_next_run("interval", "90", BASE) == BASE + timedelta(seconds=90)


def test_cron_next_run_is_the_next_matching_minute():
    assert compute_next_run("cron", "*/15 * * * *", BASE) == BASE + timedelta(
        minutes=15
    )


def test_cron_next_run_rolls_over_to_the_next_day():
    after_nine = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)

    assert compute_next_run("cron", "0 9 * * *", after_nine) == datetime(
        2026, 12, 10, 9, 0, tzinfo=UTC
    )


def test_unknown_schedule_type_is_rejected():
    with pytest.raises(ValueError):
        compute_next_run("weekly", "1", BASE)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("schedule_type", "value", "expected"),
    [
        ("interval", "60", True),
        ("interval", "0", False),
        ("interval", "-5", False),
        ("interval", "abc", False),
        ("cron", "0 9 * * 1-5", True),
        ("cron", "not a cron", False),
        ("cron", "61 * * * *", False),
    ],
)
def test_validate_schedule(schedule_type, value, expected):
    assert validate_schedule(schedule_type, value) is expected


def test_is_due_only_once_the_next_run_time_has_passed():
    assert not is_due("interval", "60", BASE, BASE + timedelta(seconds=59))
    assert is_due("interval", "60", BASE, BASE + timedelta(seconds=60))
    assert is_due("cron", "0 * * * *", BASE, BASE + timedelta(hours=1))
    assert not is_due("cron", "0 * * * *", BASE, BASE + timedelta(minutes=59))

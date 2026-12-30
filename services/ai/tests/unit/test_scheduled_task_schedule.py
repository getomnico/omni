from datetime import UTC, datetime

from scheduled_tasks.models import Once, Recurring
from scheduled_tasks.schedule import latest_run_until, next_run_after

EIGHT_IN_NEW_YORK = Recurring(cron="0 8 * * *", timezone="America/New_York")


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def test_a_daily_task_keeps_its_local_time_when_the_clocks_change():
    before = next_run_after(EIGHT_IN_NEW_YORK, utc(2027, 3, 13, 0))
    assert before == utc(2027, 3, 13, 13)
    assert next_run_after(EIGHT_IN_NEW_YORK, before) == utc(2027, 3, 14, 12)


def test_weekdays_are_those_of_the_task_time_zone():
    mondays = Recurring(cron="0 8 * * 1", timezone="Pacific/Auckland")
    # 8:00 on Monday in Auckland is still Sunday in UTC.
    assert next_run_after(mondays, utc(2027, 6, 1)) == utc(2027, 6, 6, 20)


def test_a_task_that_runs_once_has_no_run_after_that():
    once = Once(at=utc(2027, 1, 5, 9), timezone="UTC")
    assert next_run_after(once, utc(2027, 1, 1)) == once.at
    assert next_run_after(once, once.at) is None
    assert latest_run_until(once, once.at, utc(2027, 2, 1)) == once.at


def test_after_an_outage_only_the_latest_run_counts():
    hourly = Recurring(cron="0 * * * *", timezone="UTC")
    latest = latest_run_until(hourly, utc(2027, 1, 1, 3), utc(2027, 1, 2, 7, 30))
    assert latest == utc(2027, 1, 2, 7)

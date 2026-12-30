"""When a scheduled task runs.

Cron expressions are read in the task's own time zone, so 8:00 stays 8:00 when the
clocks change.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from croniter import croniter

from scheduled_tasks.models import Once, Schedule


def next_run_after(schedule: Schedule, after: datetime) -> datetime | None:
    if isinstance(schedule, Once):
        return schedule.at if schedule.at > after else None
    local = after.astimezone(ZoneInfo(schedule.timezone))
    return croniter(schedule.cron, local).get_next(datetime).astimezone(UTC)


def latest_run_until(schedule: Schedule, due: datetime, now: datetime) -> datetime:
    """The last time the task should have run by now, given that it was due before."""
    latest = due
    while (following := next_run_after(schedule, latest)) and following <= now:
        latest = following
    return latest

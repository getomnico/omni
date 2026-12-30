from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# db imports this module, so importing db here when it runs would be circular.
if TYPE_CHECKING:
    from db.models import UserConfiguration


def resolve_zone(user_configuration: UserConfiguration | None = None) -> ZoneInfo:
    timezone = user_configuration.timezone if user_configuration else None
    if not timezone:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(timezone)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def format_datetime(
    dt: datetime | None = None,
    user_configuration: UserConfiguration | None = None,
    fmt: str = "%A, %B %d, %Y %H:%M {zone}",
) -> str:
    zone = resolve_zone(user_configuration)
    if dt is None:
        dt = datetime.now(UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    local_dt = dt.astimezone(zone)
    zone_label = getattr(zone, "key", "UTC")
    return local_dt.strftime(fmt.format(zone=zone_label))


def format_search_date(
    dt: datetime, user_configuration: UserConfiguration | None = None
) -> str:
    return format_datetime(dt, user_configuration, fmt="%Y-%m-%d %H:%M {zone}")


def document_content_date(
    metadata: Mapping[str, object] | None,
    attributes: Mapping[str, object] | None,
) -> datetime | None:
    """When a document's content last changed, as recorded by its connector.

    Prefers metadata updated_at/created_at (ISO strings) over the unix timestamps
    some connectors store in attributes.
    """
    raw_date = (metadata or {}).get("updated_at") or (metadata or {}).get("created_at")
    if isinstance(raw_date, str):
        try:
            return datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        except ValueError:
            pass
    raw_ts = (attributes or {}).get("updated_at") or (attributes or {}).get(
        "created_at"
    )
    if isinstance(raw_ts, (int, float)):
        try:
            return datetime.fromtimestamp(raw_ts, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    return None

"""The limits the user sets for one source: how much a day, during which hours, and for whom."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .db import Database
from .settings import Settings, SourceConfig


def used_today(db: Database, source: str, now: datetime, timezone: str) -> int:
    """Requests sent to a source and searches prepared for it since midnight, where the user is."""
    midnight = datetime.combine(now.astimezone(ZoneInfo(timezone)).date(), time(), ZoneInfo(timezone))
    since = midnight.astimezone(UTC).isoformat(timespec="seconds")
    return (db.value("SELECT count(*) FROM visit WHERE source = ? AND at >= ?", source, since)
            + db.value("SELECT count(*) FROM request WHERE source = ? AND created_at >= ?", source, since))


def held(db: Database, settings: Settings, source: str, now: datetime) -> tuple[datetime, str] | None:
    """Until when the user's own limits keep a source waiting, and why. None when they do not."""
    config = settings.sources.get(source)
    if config is None:
        return None
    here = now.astimezone(ZoneInfo(settings.timezone))
    start, end = config.work_from, config.work_to
    if start is not None and end is not None and not _within(here.hour, start, end):
        opens = here.replace(hour=start, minute=0, second=0, microsecond=0)
        if opens <= here:
            opens += timedelta(days=1)
        return opens.astimezone(UTC), "Outside the hours you set for it."
    if config.per_day and used_today(db, source, now, settings.timezone) >= config.per_day:
        morning = here.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return morning.astimezone(UTC), f"It has reached your limit of {config.per_day} a day."
    return None


def _within(hour: int, start: int, end: int) -> bool:
    return start <= hour < end if start < end else hour >= start or hour < end


def for_whom(db: Database, config: SourceConfig | None, person_id: int) -> bool:
    """Whether the user lets a source be searched for this person. A branch is someone and all their ancestors."""
    if config is None or config.who == "everyone" or person_id == config.who_id:
        return True
    return config.who == "branch" and db.one(
        "WITH RECURSIVE up(id) AS (SELECT ? UNION SELECT l.parent_id FROM parent_link l JOIN up ON l.child_id = up.id) "
        "SELECT 1 FROM up WHERE id = ?", config.who_id, person_id) is not None

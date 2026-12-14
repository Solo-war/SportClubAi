from datetime import datetime, time, timedelta, timezone
import os
from uuid import UUID
from zoneinfo import ZoneInfo


def club_tz() -> ZoneInfo:
    """Return configured club timezone (defaults to Asia/Novosibirsk)."""
    return ZoneInfo(os.environ.get("CLUB_TIMEZONE") or "Asia/Novosibirsk")


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive (e.g. SQLite) or offset-aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc_now(override_now: datetime | None = None) -> datetime:
    """Return current UTC timestamp or normalized override."""
    if override_now is None:
        return datetime.now(timezone.utc)
    return ensure_utc(override_now)


def absence_days(last_visited_at: datetime, now: datetime) -> int:
    """Return whole club-timezone calendar days elapsed between last visit and now."""
    tz = club_tz()
    last_date = ensure_utc(last_visited_at).astimezone(tz).date()
    now_date = ensure_utc(now).astimezone(tz).date()
    return max(0, (now_date - last_date).days)


def next_midnight_utc(after_days: int, from_dt: datetime) -> datetime:
    """Return UTC timestamp for club midnight `after_days` after `from_dt`'s local date."""
    tz = club_tz()
    local_date = ensure_utc(from_dt).astimezone(tz).date()
    target_midnight = datetime.combine(local_date + timedelta(days=after_days), time.min, tzinfo=tz)
    return target_midnight.astimezone(timezone.utc)


def make_period_key(visited_at: datetime, visit_id: UUID) -> str:
    """Build deterministic absence period key from UTC ISO timestamp and visit ID."""
    return f"{ensure_utc(visited_at).isoformat()}:{visit_id}"

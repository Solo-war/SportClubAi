from datetime import datetime, time, timedelta, timezone
import os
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


def calendar_days(earlier: datetime, later: datetime) -> int:
    """Return whole club-timezone calendar days elapsed between earlier and later."""
    tz = club_tz()
    earlier_date = ensure_utc(earlier).astimezone(tz).date()
    later_date = ensure_utc(later).astimezone(tz).date()
    return max(0, (later_date - earlier_date).days)


def next_midnight_utc(after_days: int, from_dt: datetime) -> datetime:
    """Return UTC timestamp for club midnight `after_days` after `from_dt`'s local date."""
    tz = club_tz()
    local_date = ensure_utc(from_dt).astimezone(tz).date()
    target_midnight = datetime.combine(local_date + timedelta(days=after_days), time.min, tzinfo=tz)
    return target_midnight.astimezone(timezone.utc)

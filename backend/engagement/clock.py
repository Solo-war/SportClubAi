from datetime import datetime
from uuid import UUID

from backend.clock import calendar_days, club_tz, ensure_utc, next_midnight_utc, utc_now

absence_days = calendar_days


def make_period_key(visited_at: datetime, visit_id: UUID) -> str:
    """Build deterministic absence period key from UTC ISO timestamp and visit ID."""
    return f"{ensure_utc(visited_at).isoformat()}:{visit_id}"


__all__ = [
    "absence_days",
    "calendar_days",
    "club_tz",
    "ensure_utc",
    "make_period_key",
    "next_midnight_utc",
    "utc_now",
]

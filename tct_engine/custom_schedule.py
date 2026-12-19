"""Authoritative custom publication schedule, in Treasure Coast local time."""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")


def publication_target(publish_on=None, publish_at=None):
    """Return an aware Eastern release instant, or None for an unscheduled item.

    publish_on is YYYY-MM-DD (midnight Eastern). Optional publish_at is a
    local YYYY-MM-DDTHH:MM, explicitly interpreted in America/New_York.
    Reject mismatched dates, invalid times and ambiguous DST transition times
    instead of guessing or silently publishing on the wrong day.
    """
    day = str(publish_on or "").strip()
    clock = str(publish_at or "").strip()
    if not day and not clock:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError(f"Invalid custom article publish_on date '{day}'. Expected YYYY-MM-DD.")
    try:
        day_value = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"Invalid custom article publish_on date '{day}'. Expected YYYY-MM-DD.") from exc
    if not clock:
        return datetime.combine(day_value, datetime.min.time(), tzinfo=EASTERN)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", clock):
        raise ValueError(f"Invalid publish_at '{clock}'; expected YYYY-MM-DDTHH:MM Eastern, without an offset.")
    try:
        local = datetime.strptime(clock, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ValueError(f"Invalid publish_at '{clock}'; expected a valid Eastern date and time.") from exc
    if local.date() != day_value:
        raise ValueError("publish_at local date must match publish_on")
    a = local.replace(tzinfo=EASTERN, fold=0)
    b = local.replace(tzinfo=EASTERN, fold=1)
    if a.utcoffset() != b.utcoffset():
        raise ValueError(f"publish_at '{clock}' is ambiguous or nonexistent during an Eastern daylight-saving transition")
    if a.astimezone(timezone.utc).astimezone(EASTERN).replace(tzinfo=None) != local:
        raise ValueError(f"publish_at '{clock}' is not a valid Eastern local time")
    return a


def schedule_ready(publish_on=None, publish_at=None, *, now=None):
    target = publication_target(publish_on, publish_at)
    if target is None:
        return True
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=EASTERN)
    return now.astimezone(timezone.utc) >= target.astimezone(timezone.utc)

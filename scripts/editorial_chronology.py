"""Shared public-archive/editor chronology. Only validated material updates promote stories."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo


def _archive_parse_datetime(raw) -> datetime | None:
    """Interpret persisted publication and verified update receipts in UTC."""
    if not raw:
        return None
    value = str(raw).strip()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is None:
        # A date-only record represents the original calendar date in Florida.
        parsed = parsed.replace(tzinfo=ZoneInfo("America/New_York"))
    return parsed.astimezone(timezone.utc)


def _archive_editorial_activity(entry: dict) -> tuple[datetime | None, bool]:
    """Match Latest News: original publication or a *validated* material update.

    Ignore lastmod, updated_at and ordinary corrections. A newer article body or
    changed headline alone is not evidence of a material update; only the
    explicit validation receipt can promote an existing story in chronology.
    """
    published = (
        _archive_parse_datetime(entry.get("first_published"))
        or _archive_parse_datetime(entry.get("date"))
    )
    if entry.get("meaningful_update_validated") is not True:
        return published, False
    updates = [
        timestamp
        for key in ("canonical_last_material_update_at", "last_meaningful_update_at")
        if (timestamp := _archive_parse_datetime(entry.get(key))) is not None
    ]
    if not updates:
        return published, False
    updated = max(updates)
    if published is not None and updated <= published:
        return published, False
    return updated, True


def _archive_activity_sort_key(entry: dict):
    activity, _ = _archive_editorial_activity(entry)
    return (
        activity or datetime.min.replace(tzinfo=timezone.utc),
        str(entry.get("slug") or ""),
    )



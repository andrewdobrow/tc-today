"""Bounded, non-sensitive research history for the isolated shadow desk."""
import hashlib
import json
from datetime import date
from pathlib import Path

RECHECK_DAYS = 2
RETENTION_DAYS = 30
MAX_ENTRIES = 1000

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                    separators=(",", ":")).encode()).hexdigest()

def identity(item, today):
    meeting = item["meeting"]["date"]
    key = digest([item["client"], item.get("file") or item["url"], meeting])
    payload = {k:item.get(k) for k in ("title", "agenda_row", "document_type",
               "attachment_refs", "alternate_documents", "packet_excerpt", "packet_support", "outcome_links")}
    return key, digest(payload), "post" if meeting < today.isoformat() else "pending"

def load_history(path, today):
    """Only hashes, stage and dates survive; no drafts, URLs or evidence in cache."""
    if path is None:
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError):
        return {}
    clean = {}
    for key, row in raw.items():
        try:
            if (len(key) != 64 or any(c not in "0123456789abcdef" for c in key)
                or not isinstance(row, dict) or set(row) != {"fingerprint","stage","date"}
                or len(row["fingerprint"]) != 64
                or any(c not in "0123456789abcdef" for c in row["fingerprint"])
                or row["stage"] not in {"pending","post"}
                or not 0 <= (today-date.fromisoformat(row["date"])).days <= RETENTION_DAYS):
                continue
            clean[key] = row
        except (TypeError, ValueError, KeyError):
            continue
    return dict(sorted(clean.items(), key=lambda p:p[1]["date"], reverse=True)[:MAX_ENTRIES])

def state(item, history, today):
    key, fingerprint, stage = identity(item, today)
    old = history.get(key)
    if old is None:
        return "new"
    if old["fingerprint"] != fingerprint or old["stage"] != stage:
        return "changed"
    if (today-date.fromisoformat(old["date"])).days >= RECHECK_DAYS:
        return "due"
    return "deferred"

def remember(history, snapshot, today):
    key, fingerprint, stage = snapshot
    history[key] = {"fingerprint":fingerprint,"stage":stage,"date":today.isoformat()}

def save_history(path, history):
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    trimmed = dict(sorted(history.items(), key=lambda p:p[1]["date"], reverse=True)[:MAX_ENTRIES])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(trimmed, sort_keys=True), encoding="utf-8")
    tmp.replace(path)

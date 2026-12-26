"""Exact-route projection into the two browser-consumed public indexes.

Never change rankings, dates, other publications, or guess by a headline.
Unknown schema/field additions require review, even for a media-only edit.
"""
from copy import deepcopy
import html
import re

SEARCH = "data/story-index.json"
RANKING = "data/top-stories-ranking-report.json"
INDEXES = frozenset((SEARCH, RANKING))
SEARCH_FIELDS = {"url", "headline", "teaser", "category", "date", "cities", "counties"}
RANK_FIELDS = {"headline", "slug", "input_position", "category_key", "urgency_score",
               "age_hours", "priority_score", "timestamp_basis", "primary_eligible",
               "fallback_eligible", "eligibility_reason", "pinned", "rank"}


def project_index(path, doc, row, locks):
    """Return a copy, preserving rank/identity; fail closed on stale copy or schema."""
    if not isinstance(doc, dict) or doc.get("schema_version") != (2 if path == SEARCH else 1):
        raise ValueError("Unknown public index schema: " + path)
    result = deepcopy(doc)
    slug = row["slug"]
    if path == SEARCH:
        stories = result.get("stories")
        if not isinstance(stories, dict):
            raise ValueError("Invalid search stories")
        match = stories.get(slug)
        if match is None:
            return result
        if (not isinstance(match, dict) or set(match) != SEARCH_FIELDS
                or match.get("url") != "/articles/" + slug + ".html"):
            raise ValueError("Search record identity or schema changed")
        targets = [(match, ("headline", "teaser"))]
    elif path == RANKING:
        targets = []
        for key in ("selected", "excluded"):
            if not isinstance(result.get(key), list):
                raise ValueError("Invalid ranking records")
            for item in result[key]:
                if not isinstance(item, dict):
                    raise ValueError("Invalid ranking record")
                if item.get("slug") == slug:
                    required = RANK_FIELDS - ({"rank"} if key == "excluded" else set())
                    if set(item) != required:
                        raise ValueError("Ranking record schema changed")
                    targets.append((item, ("headline",)))
        if len(targets) > 1:
            raise ValueError("Duplicate rank index route")
    else:
        raise ValueError("Unknown public index")
    for item, fields in targets:
        for field in fields:
            if field in locks:
                lock = locks[field]
                normalize = (lambda v: re.sub(r"\s+", " ", html.unescape(str(v or ""))).strip()) if path == SEARCH and field == "teaser" else (lambda v: v)
                if item[field] not in [normalize(value) for value in lock["accepted"]]:
                    raise ValueError("Conflicting " + path + " " + field)
                item[field] = normalize(lock["desired"])
    return result



def verify_index_delta(path, before, after, approvals):
    """Independently confine the Git boundary to approved exact-route copy.

    No authority to change scores, order, URLs, metadata or another record.
    Reconstruct the only allowed after-image and require exact equality.
    """
    expected = deepcopy(before)
    for approval in approvals:
        slug = approval["slug"]
        fields = set(approval["fields"])
        if path == SEARCH:
            old = expected.get("stories", {}).get(slug)
            new = after.get("stories", {}).get(slug)
            pairs = [(old, new)] if old is not None else []
            copy_fields = ("headline", "teaser")
        elif path == RANKING:
            pairs = []
            for key in ("selected", "excluded"):
                for old in expected.get(key, []):
                    if old.get("slug") == slug:
                        matches = [r for r in after.get(key, []) if r.get("slug") == slug]
                        if len(matches) != 1:
                            raise ValueError("Public ranking identity changed")
                        pairs.append((old, matches[0]))
            copy_fields = ("headline",)
        else:
            raise ValueError("Unknown public index")
        project_index(path, expected, {"slug": slug}, {})
        project_index(path, after, {"slug": slug}, {})
        for old, new in pairs:
            if not isinstance(new, dict):
                raise ValueError("Public index identity changed")
            locks = {}
            for field in copy_fields:
                if field in fields and old[field] != new[field]:
                    if not isinstance(new[field], str):
                        raise ValueError("Invalid public copy value")
                    locks[field] = {"accepted": [old[field]], "desired": new[field]}
            expected = project_index(path, expected, {"slug": slug}, locks)
    if expected != after:
        raise ValueError("Public index changed outside approved route copy: " + path)

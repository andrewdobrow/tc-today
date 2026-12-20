"""Headline-only contradiction evidence for individual missing-person incidents.

A contradiction can veto attachment; lack of one is never positive identity proof.
Do not import names or ages from related-story text or an article's body.
"""
from __future__ import annotations

import re
from itertools import combinations

_ALERT = re.compile(r"\b(?:missing|found safe|located safe|amber alert|search(?:ing)? for)\b", re.I)
_AGE = re.compile(r"\b(\d{1,2})[- ]year[- ]old\b|\b(?:girl|boy|child|juvenile|teen|teenager|student|woman|man)\s*,?\s*(\d{1,2})\b", re.I)
_ROLE = re.compile(r"\b(?:girl|boy|woman|man)\b", re.I)
# Names immediately following an explicit age are unusually strong headline
# evidence. Reject location/preposition-like starts, not ordinary apostrophes.
_NAME = re.compile(r"^\s*(?:(?:girl|boy|child|juvenile|teen|teenager|student|woman|man)\s+)?([A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,2})\b")
_NON_NAME = {"Fort", "Port", "St", "Saint", "Indian", "Martin", "Vero", "Palm", "Amber", "Florida", "Police", "Sheriff", "Treasure", "County"}


def missing_person_subject(title):
    headline = str(title or "")
    if not _ALERT.search(headline):
        return None
    ages = list(_AGE.finditer(headline))
    # Multi-person headlines cannot safely identify a single subject.
    distinct_ages = {int(m.group(1) or m.group(2)) for m in ages}
    if len(distinct_ages) > 1:
        return None
    age = next(iter(distinct_ages), None)
    roles = {m.group(0).lower() for m in _ROLE.finditer(headline)}
    sexes = {"female" if r in {"girl", "woman"} else "male" for r in roles}
    sex = next(iter(sexes)) if len(sexes) == 1 else None
    name = ""
    if ages:
        match = _NAME.match(headline[ages[0].end():])
        if match:
            words = match.group(1).split()
            if not any(w.rstrip(".") in _NON_NAME for w in words):
                name = " ".join(words).casefold().replace("’", "'")
    if age is None and sex is None and not name:
        return None
    return age, sex, name


def subjects_conflict(left, right):
    if not left or not right:
        return False
    la, ls, ln = left
    ra, rs, rn = right
    if ln and rn and ln == rn:
        # Same explicit name may have a corrected age.
        return bool(ls and rs and ls != rs)
    return bool(
        (la is not None and ra is not None and la != ra)
        or (ls and rs and ls != rs)
        or (ln and rn and ln != rn)
    )


def missing_person_headlines_conflict(left, right):
    return subjects_conflict(missing_person_subject(left), missing_person_subject(right))


def missing_person_story_conflicts(title, existing_titles):
    subject = missing_person_subject(title)
    return bool(subject and any(subjects_conflict(subject, missing_person_subject(value)) for value in existing_titles))


def missing_person_story_contaminated(titles):
    subjects = {s for title in titles if (s := missing_person_subject(title))}
    return any(subjects_conflict(a, b) for a, b in combinations(subjects, 2))

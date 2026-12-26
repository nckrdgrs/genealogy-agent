"""Which leads to open first: those that look like the person, before those that look like someone else."""

from __future__ import annotations

import re
from typing import Any

from .db import Database
from .matching import place_words
from .names import fold, same_given, same_surname
from .tree import Known

ENOUGH_STRANGERS = 3  # opened from one search, before its other leads give way
_TELLING = re.compile(r"\b(obituar\w*|funeral|died|death|born|birth|baptism|marriage|married|wedding|probate|bible"
                      r"|(?:son|daughter|children|parents) of|genealogy|family)\b", re.I)


def fit(person: Known, title: str, detail: str) -> int:
    """How much a lead looks like the person, going by the little a search says of it. More is better."""
    text = f"{title} {detail}"
    found = fold(text).split()
    score = 2 * any(same_surname(w, part) for _, s in person.names for part in fold(s).split() for w in found
                    if len(part) > 2)
    score += 2 * any(len(w) > 1 and same_given(w, g.split()[0]) for g, _ in person.names if g.split() for w in found)
    score += bool(set().union(*(place_words(p) for p in person.places)) & place_words(text)) if person.places else 0
    years = {int(y) for y in re.findall(r"\b1[5-9]\d\d\b|\b20\d\d\b", text)}
    score += bool(years & {person.birth_year, person.death_year})
    return score + bool(_TELLING.search(text))


def spent(db: Database, person_id: int) -> set[int]:
    """Searches whose opened leads were all about someone else, or named nobody of use."""
    return {r["search_id"] for r in db.all(
        "SELECT l.search_id, count(DISTINCT l.id) AS opened, "
        "sum(c.outcome IN ('match', 'unnamed')) AS useful FROM lead l "
        "JOIN reading r ON r.artifact_id = l.artifact_id "
        "JOIN comparison c ON c.reading_id = r.id AND c.person_id = l.person_id "
        "WHERE l.person_id = ? AND l.search_id IS NOT NULL AND l.status = 'fetched' GROUP BY l.search_id", person_id)
        if r["opened"] >= ENOUGH_STRANGERS and not r["useful"]}


def ranked(db: Database, person: Known) -> tuple[list[Any], list[Any]]:
    """The leads still to open, best first: those to open now, and those to open once fresh searches are done."""
    rows = db.all("SELECT * FROM lead WHERE person_id = ? AND status = 'new' ORDER BY id", person.id)
    if not rows:
        return [], []
    # A lead for a sibling is not expected to look like the person, so it keeps its place.
    score = {r["id"]: 2 if r["sibling"] else fit(person, r["title"], r["detail"]) for r in rows}
    rows.sort(key=lambda r: -score[r["id"]])
    cold = spent(db, person.id)
    return [r for r in rows if r["search_id"] not in cold], [r for r in rows if r["search_id"] in cold]

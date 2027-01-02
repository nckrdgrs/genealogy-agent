"""What records say of whether someone was single, married, widowed or divorced, and when."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .dates import years
from .db import Database
from .deductions import Family
from .names import fold
from .stated import AGAIN

SINGLE, MARRIED, WIDOWED, DIVORCED = "single", "married", "widowed", "divorced"
# As censuses and certificates write it, in full or as a mark. Who lives apart is still married.
_WORDS = {SINGLE: "s|sgl|single|unmarried|never married|nev(er)?|bachelor|spinster",
          MARRIED: r"m\d?|mar|married|sep|separated", WIDOWED: "w|wd|wid|widow|widowed|widower",
          DIVORCED: "d|div|divorced"}
_ASKED = re.compile(r"marital (?:status|condition)\s*:\s*([^;,(]+)", re.I)


@dataclass(frozen=True)
class Status:
    """What one record says. ``first`` and ``last`` are the years it can be from."""

    status: str
    first: int
    last: int
    record_person_id: int
    artifact_id: int
    title: str
    quote: str
    record_type: str

    @property
    def side(self) -> dict[str, Any]:
        """As one side of a conflict."""
        when = str(self.first) if self.first == self.last else f"{self.first}–{self.last}"
        return {"kind": "record", "id": self.record_person_id, "text": f"{self.status.capitalize()} in {when}",
                "source": self.title, "artifact_id": self.artifact_id, "quote": self.quote}


def read(label: str, value: str) -> str:
    """The status a detail of a record gives, or nothing if it is about something else or cannot be read."""
    asked = _ASKED.search(f"{label}: {value}")
    said = " ".join(fold(asked[1]).strip(" .").split()) if asked else ""
    return next((status for status, words in _WORDS.items() if re.fullmatch(words, said)), "")


def setting_aside(record_person_id: int) -> str:
    """The key under which your word that a record is wrong about this is kept, among the conflicts you settled."""
    return f"marital {record_person_id}"


def found(db: Database) -> dict[int, list[Status]]:
    """What records say of each person, oldest first. Only records that you linked to them or approved count.

    A record that has someone single beside a husband or wife of theirs contradicts itself, so it says nothing. That is
    a common slip in the indexes of censuses.
    """
    result: dict[int, dict[int, Status]] = defaultdict(dict)  # by record, because one may have been read twice
    for r in db.all(
            "WITH who AS (SELECT record_person_id AS rp, person_id FROM record_link "
            "UNION SELECT record_person_id, person_id FROM fact WHERE record_person_id IS NOT NULL "
            "  AND status = 'confirmed' AND set_aside = 0 "
            "UNION SELECT e.child_rp, p.child_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id "
            "  AND p.status = 'approved' WHERE e.sibling = '' "
            "UNION SELECT CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END, l.parent_id FROM evidence e "
            "  JOIN proposal p ON p.id = e.proposal_id AND p.status = 'approved' "
            "  JOIN parent_link l ON l.proposal_id = p.id AND l.child_id = p.child_id) "
            "SELECT who.person_id, d.label, d.value, d.quote, d.record_person_id AS rp, r.record_date, r.record_type, "
            "a.id AS artifact_id, a.title, EXISTS (SELECT 1 FROM record_relation x WHERE x.type = 'spouse_of' "
            "  AND d.record_person_id IN (x.a_id, x.b_id)) AS paired "
            "FROM who JOIN record_detail d ON d.record_person_id = who.rp AND d.quote_ok = 1 "
            "JOIN reading r ON r.id = d.reading_id JOIN artifact a ON a.id = r.artifact_id AND a.kind != 'clue' "
            "ORDER BY r.id, d.id"):
        status, (first, last) = read(r["label"], r["value"]), years(r["record_date"])
        if not status or not first or not last or status == SINGLE and r["paired"]:
            continue
        result[r["person_id"]][r["artifact_id"]] = Status(
            status, first, last, r["rp"], r["artifact_id"], r["title"], r["quote"], r["record_type"])
    wrong = {r["key"] for r in db.all("SELECT key FROM settled WHERE key LIKE 'marital %'")}
    return {person: kept for person, seen in result.items() if (kept := sorted(
        (s for s in seen.values() if setting_aside(s.record_person_id) not in wrong),
        key=lambda s: (s.first, s.last)))}


def lost(family: Family, person: int, seen: list[Status], said: set[str],
         born: Callable[[int], int | None]) -> tuple[int, Status] | None:
    """The husband or wife whose death a record that has this person widowed tells of, and that record.

    Only where there can be no doubt about whom: the one person they married, before the record was made. ``born`` gives
    the last year a child can have been born in. A record of a marriage is left out, since it may be of the next one.
    """
    pairs = family.couples.get(person, [])
    if len(pairs) != 1 or len(family.spouses_of(person)) != 1 or said & AGAIN:
        return None
    [other] = family.spouses_of(person)
    both = {k["child_id"] for k in family.children_of(person)} & {k["child_id"] for k in family.children_of(other)}
    since = min((y for y in (years(pairs[0]["date"])[1], *map(born, both)) if y), default=None)
    return next(((other, s) for s in seen if s.status == WIDOWED and s.record_type != "marriage"
                 and since and since < s.first), None)

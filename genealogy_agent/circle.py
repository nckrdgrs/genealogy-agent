"""The people around a family: witnesses, sponsors, neighbors and those who gave information.

Families married, moved and signed papers among the same friends and kin. Someone who turns up beside them twice helps
to tell them from strangers of the same name, and may have left a record that names them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .copies import same
from .court import Wanted
from .dates import years
from .db import Database
from .matching import Outcome
from .names import fold, full, same_name
from .tree import LIVING_SPAN, Known

COMMON = 6  # someone in more records than this is a clerk or has a common name, and tells nothing
MOST_SHOWN = 6
MOST_SOUGHT = 2
Name = tuple[str, str]


@dataclass
class Associate:
    """Someone named beside the family for another reason than being family."""

    name: Name
    seen: list[Any] = field(default_factory=list)  # the records, each a row of ``_around``

    @property
    def parts(self) -> str:
        return " and ".join(dict.fromkeys(r["role"] for r in self.seen))

    @property
    def last(self) -> int | None:
        found = [y for r in self.seen if (y := years(r["record_date"])[1])]
        return max(found) if len(found) == len(self.seen) else None


def _around(db: Database, reading_ids: list[int]) -> list[Any]:
    """Everyone with a part in these records who is not an official."""
    return db.all(
        "SELECT rp.id, rp.given, rp.surname, rp.role, r.id AS reading_id, r.record_type, r.record_date, "
        "r.record_place, r.transcription, a.id AS artifact_id, a.title, a.ai_allowed, a.mentions_living "
        "FROM record_person rp JOIN reading r ON r.id = rp.reading_id JOIN artifact a ON a.id = r.artifact_id "
        "WHERE rp.role NOT IN ('', 'official') AND rp.given != '' AND rp.surname != '' "
        f"AND r.id IN ({','.join('?' * len(reading_ids))}) ORDER BY rp.id", *reading_ids)


def family_records(db: Database, person_id: int) -> list[int]:
    """Records held to be about this person, their parents, or their brothers and sisters."""
    return [r[0] for r in db.all(
        "WITH near(id) AS (SELECT ?1 UNION SELECT parent_id FROM parent_link WHERE child_id = ?1 "
        "  AND status != 'provisional' UNION SELECT o.child_id FROM parent_link l JOIN parent_link o "
        "  ON o.parent_id = l.parent_id WHERE l.child_id = ?1 AND l.status != 'provisional' "
        "  AND o.status != 'provisional') "
        "SELECT e.reading_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id JOIN near ON near.id = p.child_id "
        "WHERE p.status IN ('pending', 'approved') AND e.verdict = 'yes' "
        "UNION SELECT rp.reading_id FROM record_link l JOIN near ON near.id = l.person_id "
        "JOIN record_person rp ON rp.id = l.record_person_id ORDER BY 1", person_id)]


def _ordinary(db: Database, name: Name) -> bool:
    """Whether the name turns up in so many records that meeting it twice means nothing."""
    return db.value("SELECT count(DISTINCT reading_id) FROM record_person WHERE lower(given) = lower(?) "
                    "AND lower(surname) = lower(?)", *name) > COMMON


def find(db: Database, person: Known, extra: tuple[int, ...] = ()) -> list[Associate]:
    """Those who had a part in the family's records, most often seen first. Copies of a record count once."""
    family = [*person.names, *person.spouses, *person.children]
    found: list[Associate] = []
    for r in _around(db, [*family_records(db, person.id), *extra]):
        name = (r["given"], r["surname"])
        if any(same_name(name, n) for n in family if n[0]):
            continue
        one = next((a for a in found if same_name(a.name, name)), None)
        if one is None:
            found.append(one := Associate(name))
        if not any(x["reading_id"] == r["reading_id"] or same(x, r) for x in one.seen):
            one.seen.append(r)
    return sorted((a for a in found if not _ordinary(db, a.name)), key=lambda a: -len(a.seen))


def recurring(db: Database, person: Known) -> list[Associate]:
    return [a for a in find(db, person) if len(a.seen) > 1][:MOST_SHOWN]


def weigh(db: Database, reading: Any, person: Known, outcome: Outcome) -> Outcome:
    """Count it for a record when someone with a part in it also had one in the family's other records."""
    if outcome.kind not in ("match", "weak") or outcome.weighed is None:
        return outcome
    for a in find(db, person, (reading["id"],)):
        here = next((r for r in a.seen if r["reading_id"] == reading["id"]), None)
        other = next((r for r in a.seen if r["reading_id"] != reading["id"]), None)
        if here and other:
            m = outcome.weighed
            m.supports.append(f"{full(*a.name)}, {here['role']} here, is also in {other['title']} as {other['role']}.")
            return Outcome("match", match=m, weighed=m, person=outcome.person)
    return outcome


def wanted(db: Database, person: Known) -> list[Wanted]:
    """The estates of those who keep turning up. Only of people who cannot be living any more."""
    this_year = datetime.now(UTC).year
    return [Wanted("probate", "associate", *a.name, a.last, a.last + 40, "",
                   f"{full(*a.name)} was {a.parts} in {len(a.seen)} records of this family, so may be kin. A will "
                   "often names relatives.", fold(a.name[1]))
            for a in recurring(db, person) if a.last and a.last <= this_year - LIVING_SPAN][:MOST_SOUGHT]


def told(db: Database, person: Known) -> tuple[list[str], bool]:
    """Those who recur, for the review of a case, and whether any of it may be about someone living."""
    lines, private = [], False
    for a in recurring(db, person):
        shown = [r for r in a.seen if r["ai_allowed"]]
        if len(shown) > 1:
            lines.append(f"{full(*a.name)}: " + ", ".join(f"{r['role']} in {r['title']}" for r in shown))
            private |= any(r["mentions_living"] for r in shown)
    return lines, private


def shown(db: Database, person: Known) -> list[dict[str, Any]]:
    return [{"name": full(*a.name), "records": [{"artifact_id": r["artifact_id"], "title": r["title"],
                                                 "role": r["role"]} for r in a.seen]} for a in recurring(db, person)]

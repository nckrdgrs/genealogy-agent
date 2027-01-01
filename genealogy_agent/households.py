"""Following a family from one census to the next.

A name and an age fit many people. The same father, mother and children together, each ten years older, fit hardly
anyone else, so a household tells far more than any one line in it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .dates import years
from .db import Database
from .matching import Outcome, birth_years
from .names import first_name, same_given
from .tree import Known

SLACK = 3  # years by which ages in a census are commonly off
AT_HOME = 16  # below this age a child was nearly always still with the family
ENOUGH = 2  # others in the household who must fit


@dataclass(frozen=True)
class Member:
    given: str
    sex: str
    born: int


@dataclass
class Household:
    """Those listed with someone in one census, without that person."""

    year: int
    title: str
    others: list[Member]


def of(db: Database, record_person_id: int) -> Household | None:
    """The household someone is listed in, or None if the page is no census or gives no others with an age."""
    me = db.one("SELECT rp.id, r.id AS reading_id, r.record_type, r.record_date, a.title FROM record_person rp "
                "JOIN reading r ON r.id = rp.reading_id JOIN artifact a ON a.id = r.artifact_id WHERE rp.id = ?",
                record_person_id)
    year = years(me["record_date"])[0] if me else None
    if me is None or me["record_type"] != "census" or not year:
        return None
    ties: dict[int, set[int]] = {}
    for x in db.all("SELECT a_id, b_id FROM record_relation WHERE reading_id = ?", me["reading_id"]):
        ties.setdefault(x["a_id"], set()).add(x["b_id"])
        ties.setdefault(x["b_id"], set()).add(x["a_id"])
    inside, left = {me["id"]}, [me["id"]]
    while left:
        new = ties.get(left.pop(), set()) - inside
        inside |= new
        left += new
    others = []
    for rp in db.all("SELECT * FROM record_person WHERE reading_id = ? ORDER BY id", me["reading_id"]):
        low, high, _ = birth_years(rp, me["record_date"])
        if rp["id"] in inside - {me["id"]} and rp["given"] and low and high:
            others.append(Member(rp["given"], rp["sex"], (low + high) // 2))
    return Household(year, me["title"], others) if others else None


def shared(a: Household, b: Household) -> list[str]:
    """The first names found in both households at an age that fits, each counted once."""
    left, found = list(b.others), []
    for x in a.others:
        for y in left:
            if same_given(x.given, y.given) and (not x.sex or not y.sex or x.sex == y.sex) \
                    and abs(x.born - y.born) <= SLACK:
                left.remove(y)
                found.append(x.given)
                break
    return found


def fits(a: Household | None, b: Household | None) -> bool:
    return bool(a and b and a.year != b.year and len(shared(a, b)) >= ENOUGH)


def _strangers(a: Household, b: Household, born: int | None) -> bool:
    """Whether someone still a child in both is among entirely different people, which one family rarely explains."""
    first, last = sorted((a, b), key=lambda h: h.year)
    if a.year == b.year or not born or born > first.year or last.year - born >= AT_HOME:
        return False
    names = {first_name(x.given) for x in last.others}
    return len(first.others) >= 3 and len(last.others) >= 3 and not any(
        same_given(x.given, n) for x in first.others for n in names)


def known_ones(db: Database, person_id: int, reading_id: int, settled: bool = False) -> list[Household]:
    """The households this person is already held to be in, in other records, or only those you confirmed."""
    rows = db.all(
        "SELECT e.child_rp AS id FROM evidence e JOIN proposal p ON p.id = e.proposal_id WHERE p.child_id = ?1 "
        "AND p.status IN ('approved', CASE WHEN ?3 THEN 'approved' ELSE 'pending' END) "
        "AND e.sibling = '' AND e.verdict = 'yes' AND e.reading_id != ?2 "
        "UNION SELECT l.record_person_id FROM record_link l JOIN record_person rp ON rp.id = l.record_person_id "
        "WHERE l.person_id = ?1 AND rp.reading_id != ?2 ORDER BY 1", person_id, reading_id, settled)
    return [h for r in rows if (h := of(db, r["id"]))]


def weigh(db: Database, reading: Any, person: Known, outcome: Outcome) -> Outcome:
    """Add what the household says to a comparison. A family that fits can lift a record too vague by itself."""
    if outcome.kind not in ("match", "weak") or outcome.weighed is None or reading["record_type"] != "census":
        return outcome
    here = of(db, outcome.weighed.child["id"])
    if here is None:
        return outcome
    m = outcome.weighed
    for other in known_ones(db, person.id, reading["id"]):
        if fits(here, other):
            names = shared(here, other)
            m.supports.append(f"The household fits: {', '.join(names[:-1])} and {names[-1]} are also in {other.title} "
                              f"({other.year}), each of the right age.")
            if any(fits(here, x) for x in known_ones(db, person.id, reading["id"], settled=True)):
                m.telling.add("household")
            return Outcome("match", match=m, weighed=m, person=outcome.person)
        if _strangers(here, other, person.birth_year):
            m.against.append(f"Nobody else in this household is in {other.title} ({other.year}), although "
                             f"{person.given} was a child in both.")
            return outcome
    return outcome


def look_again(conn: Any, person_id: int) -> None:
    """A newly accepted household can speak for census pages that were too vague before, so they are compared afresh."""
    conn.execute("DELETE FROM comparison WHERE person_id = ? AND outcome = 'weak' AND reading_id IN "
                 "(SELECT id FROM reading WHERE record_type = 'census')", (person_id,))

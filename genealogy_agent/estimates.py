"""Likely years of birth and death for people without a date, from what is known of their family and from
a record that has the one they married widowed.

These are never stored, never evidence and never sent to a source or a model. They change as the tree does.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from . import marital
from .dates import years
from .db import Database
from .deductions import Family
from .tree import maybe_living

PARENT = {"father": (16, 60), "mother": (16, 45)}  # usual ages at the birth of a child
MARRIED = (16, 60)
SIBLINGS = 25  # the most years usual between a couple's first child and their last
LIFE = 105
WIDEST = 60  # a wider range than this says nothing useful


@dataclass
class Estimate:
    type: str  # birth or death
    low: int | None
    high: int | None
    reasons: list[str]

    @property
    def text(self) -> str:
        if self.low and self.high:
            return str(self.low) if self.low == self.high else f"{self.low}–{self.high}"
        return f"{self.low} or later" if self.low else f"{self.high} or earlier"


Span = tuple[int | None, int | None]


class _Bounds:
    """A range drawn in from both ends. Only the reasons that set an end are kept."""

    def __init__(self) -> None:
        self.low: tuple[int, str] | None = None
        self.high: tuple[int, str] | None = None

    def after(self, year: int | None, why: str) -> None:
        if year and (self.low is None or year > self.low[0]):
            self.low = year, why

    def before(self, year: int | None, why: str) -> None:
        if year and (self.high is None or year < self.high[0]):
            self.high = year, why

    def estimate(self, kind: str) -> Estimate | None:
        low, high = self.low, self.high
        if low and high and not 0 <= high[0] - low[0] <= WIDEST:
            return None  # the family does not fit together, or the range is too wide to help
        reasons = list(dict.fromkeys(x[1] for x in (low, high) if x))
        return Estimate(kind, low and low[0], high and high[0], reasons) if reasons else None


def _plus(year: int | None, more: int) -> int | None:
    return year + more if year else None


def _show(span: Span) -> str:
    low, high = span
    return str(low) if low == high else f"{low}–{high}" if low and high else f"after {low}" if low else f"before {high}"


def find(db: Database, family: Family) -> dict[int, list[Estimate]]:
    # Claims nobody has approved are left out, as they are from deductions.
    dated: dict[int, dict[str, list[Span]]] = defaultdict(lambda: defaultdict(list))
    for f in db.all("SELECT person_id, type, date FROM fact WHERE set_aside = 0 AND status != 'provisional' "
                    "ORDER BY status = 'imported', id"):
        if (span := years(f["date"])) != (None, None):
            dated[f["person_id"]][f["type"]].append(span)
    for f in db.all("SELECT person_id FROM fact WHERE set_aside = 0 AND type = 'baptized when older'"):
        dated[f["person_id"]].pop("baptism", None)  # says nothing of when they were born

    def first(person: int, *kinds: str) -> Span:
        return next((dated[person][k][0] for k in kinds if person in dated and dated[person][k]), (None, None))

    said: dict[int, set[str]] = defaultdict(set)
    for f in db.all("SELECT person_id, type FROM fact WHERE set_aside = 0"):
        said[f["person_id"]].add(f["type"])
    widowed: dict[int, tuple[int, marital.Status]] = {}  # who had died by then, and whom that left widowed
    for person, seen in marital.found(db).items():
        if person in family.people and (gone := marital.lost(
                family, person, seen, said[person], lambda child: first(child, "birth", "baptism")[1])):
            widowed[gone[0]] = person, gone[1]

    found: dict[int, list[Estimate]] = {}
    for person in family.people:
        birth, death = first(person, "birth", "baptism"), first(person, "death", "burial")
        mine = [
            None if birth != (None, None) else _birth(family, person, first, dated),
            None if death != (None, None) else _death(family, person, birth, first, dated, widowed.get(person))]
        if mine[1] and maybe_living(db, person):
            mine[1] = None
        if any(mine):
            found[person] = [x for x in mine if x]
    return found


def _birth(family: Family, person: int, first, dated) -> Estimate | None:
    b = _Bounds()
    for k in family.children_of(person):
        low, high = born = first(k["child_id"], "birth", "baptism")
        if born != (None, None):
            youngest, oldest = PARENT[k["role"]]
            why = (f"{family.name(k['child_id'])}, their child, was born {_show(born)}, and a {k['role']} is usually "
                   f"{youngest} to {oldest}")
            b.after(_plus(low, -oldest), why)
            b.before(_plus(high, -youngest), why)
    for k in family.parents_of(person):
        name = family.name(k["parent_id"])
        low, high = born = first(k["parent_id"], "birth", "baptism")
        if born != (None, None):
            youngest, oldest = PARENT[k["role"]]
            why = (f"{name}, their {k['role']}, was born {_show(born)}, and a {k['role']} is usually {youngest} to "
                   f"{oldest}")
            b.after(_plus(low, youngest), why)
            b.before(_plus(high, oldest), why)
        if ended := first(k["parent_id"], "death", "burial")[1]:
            b.before(ended + (k["role"] == "father"), f"{name}, their {k['role']}, died {ended}")
    for other in family.siblings_of(person):
        low, high = born = first(other, "birth", "baptism")
        if born != (None, None):
            why = f"{family.name(other)}, their brother or sister, was born {_show(born)}"
            b.after(_plus(low, -SIBLINGS), why)
            b.before(_plus(high, SIBLINGS), why)
    for c in family.couples.get(person, []):
        low, high = wed = years(c["date"])
        if wed != (None, None):
            why = f"They married {_show(wed)}, usually at {MARRIED[0]} or older"
            b.after(_plus(low, -MARRIED[1]), why)
            b.before(_plus(high, -MARRIED[0]), why)
    low, high = ended = first(person, "death", "burial")
    if ended != (None, None):
        b.after(_plus(low, -LIFE), f"They died {_show(ended)}")
        b.before(high, f"They died {_show(ended)}")
    for kind, spans in dated.get(person, {}).items():
        if kind not in ("death", "burial", "probate", "other"):
            for span in spans:
                b.before(span[1], f"There is a {kind} of theirs from {_show(span)}")
    found = b.estimate("birth")
    return found if found and found.low and found.high else None


def _death(family: Family, person: int, birth: Span, first, dated,
           left: tuple[int, marital.Status] | None) -> Estimate | None:
    b = _Bounds()
    if left:
        b.before(left[1].last, f"{family.name(left[0])}, whom they married, is widowed in {left[1].title}")
    for k in family.children_of(person):
        low, _ = born = first(k["child_id"], "birth", "baptism")
        b.after(_plus(low, -1 if k["role"] == "father" else 0),
                f"{family.name(k['child_id'])}, their child, was born {_show(born)}")
    for c in family.couples.get(person, []):
        b.after(years(c["date"])[0], f"They married {_show(years(c['date']))}")
    for kind, spans in dated.get(person, {}).items():
        for low, high in spans:
            if kind in ("residence", "immigration", "naturalization", "military"):
                b.after(low, f"There is a {kind} of theirs from {_show((low, high))}")
            elif kind == "probate":
                b.before(high, f"Their probate is from {_show((low, high))}")
    if b.low is None:
        return None  # a birth alone says only that nobody lives for ever
    if birth[1] and birth[1] + LIFE - b.low[0] <= WIDEST:
        b.before(birth[1] + LIFE, f"They were born {_show(birth)}")
    return b.estimate("death")

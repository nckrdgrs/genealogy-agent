"""Sorting everyone of one name in the records into separate people.

Weighing one record at a time asks "could this be him?", and for a common name the answer is often yes. Laid side by
side, the same records may show two men of that name, and each record then belongs to one of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import households, stated
from .dates import years
from .db import Database
from .matching import agrees, birth_years, place_words
from .names import full, same_given, same_name
from .places import states
from .reading import on_page
from .tree import Known

ENOUGH = 3  # points for taking a record to be about someone
MOST = 5  # candidates shown
WHILE_ALIVE = {"census", "marriage", "baptism", "birth", "military", "immigration"}
Name = tuple[str, str]


@dataclass
class Mention:
    """One person of the name on one page."""

    record_person_id: int
    reading_id: int
    artifact_id: int
    title: str
    record_type: str
    open: bool  # whether a model may be told of it
    made: tuple[int | None, int | None]
    birth: tuple[int | None, int | None]
    exact: bool
    death: tuple[int | None, int | None]
    places: list[str]
    father: Name = ("", "")
    mother: Name = ("", "")
    spouses: list[Name] = field(default_factory=list)
    children: list[Name] = field(default_factory=list)
    stated: frozenset[str] = frozenset()  # what the user knows of their life, from stated.KINDS
    household: households.Household | None = None  # those listed with them, in a census

    @property
    def words(self) -> set[str]:
        return set().union(*(place_words(p) for p in self.places)) if self.places else set()

    @property
    def details(self) -> int:
        return (sum(bool(x) for x in (self.birth[0], self.death[0], self.places, self.father[0], self.mother[0]))
                + len(self.spouses) + len(self.children))


@dataclass
class Candidate:
    """A person the records seem to describe. ``ours`` is the one being researched."""

    mentions: list[Mention]
    ours: bool = False
    seed: Mention | None = None  # what the tree knows, for the one being researched

    @property
    def all(self) -> list[Mention]:
        return [self.seed, *self.mentions] if self.seed else self.mentions

    @property
    def summary(self) -> str:
        """Who this is, from the records alone."""
        born = [m.birth for m in sorted(self.mentions, key=lambda m: not m.exact) if m.birth[0]]
        died = [m.death[0] for m in self.mentions if m.death[0]]
        parts = [f"born about {born[0][1]}" if born else "", f"died {died[0]}" if died else ""]
        where = next((p for m in self.mentions for p in m.places), "")
        parts.append(where and f"of {where}")
        for one, label in (("father", "child of"), ("mother", "mother"), ("spouses", "married to"),
                           ("children", "parent of")):
            found = [n for m in self.mentions for n in (
                getattr(m, one) if isinstance(getattr(m, one), list) else [getattr(m, one)]) if n[0]]
            names = list(dict.fromkeys(full(*n) for n in found))[:3]
            parts.append(f"{label} {', '.join(names)}" if names else "")
        return "; ".join(p for p in parts if p) or "nothing more is known"


def _mentions(db: Database, person: Known) -> list[Mention]:
    names = [r for r in db.all("SELECT DISTINCT given, surname FROM record_person")
             if any(same_given(r["given"], g) for g, _ in person.names)
             and any(same_name((r["given"], r["surname"]), n) for n in person.names)]
    found = []
    for n in names:
        for r in db.all(
            "SELECT rp.*, r.record_date, r.record_place, r.record_type, a.id AS artifact_id, a.title, a.ai_allowed, "
            "a.mentions_living FROM record_person rp JOIN reading r ON r.id = rp.reading_id JOIN artifact a "
            "ON a.id = r.artifact_id WHERE rp.given = ? AND rp.surname = ? AND a.kind != 'clue' "
            "AND r.record_type != 'family tree' AND rp.role = ''", n["given"], n["surname"]
        ):
            if r["sex"] and person.sex and r["sex"] != person.sex:
                continue
            low, high, exact = birth_years(r, r["record_date"])
            m = Mention(r["id"], r["reading_id"], r["artifact_id"], r["title"], r["record_type"],
                        bool(r["ai_allowed"]) and not r["mentions_living"], years(r["record_date"]), (low, high),
                        exact and low == high, years(on_page(r, "death_date")),
                        [p for p in (r["residence"], r["birth_place"], r["death_place"], r["record_place"]) if p])
            for x in db.all(
                "SELECT x.type, x.a_id, o.given, o.surname, o.sex FROM record_relation x JOIN record_person o "
                "ON o.id = CASE WHEN x.a_id = ?1 THEN x.b_id ELSE x.a_id END WHERE x.type IN ('parent_of', "
                "'spouse_of') AND x.quote_ok = 1 AND (x.a_id = ?1 OR x.b_id = ?1)", r["id"]
            ):
                name = (x["given"], x["surname"])
                if x["type"] == "spouse_of":
                    m.spouses.append(name)
                elif x["a_id"] == r["id"]:
                    m.children.append(name)
                elif x["sex"] == "F":
                    m.mother = name
                elif x["sex"] == "M":
                    m.father = name
            m.household = households.of(db, r["id"])
            found.append(m)
    return found


def _apart(a: tuple[int | None, int | None], b: tuple[int | None, int | None]) -> int | None:
    if not (a[0] and a[1] and b[0] and b[1]):
        return None
    return max(a[0] - b[1], b[0] - a[1], 0)


def _shares(a: list[Name], b: list[Name]) -> bool:
    return any(x[0] and y[0] and same_name(x, y) for x in a for y in b)


def _likeness(a: Mention, b: Mention) -> int | None:
    """How many points speak for these being one person, or None when they cannot be."""
    if a.reading_id == b.reading_id:
        return None  # two of the name on one page are two people
    points = 0
    born, died = _apart(a.birth, b.birth), _apart(a.death, b.death)
    if born is not None:
        if born > (1 if a.exact and b.exact else 5):
            return None
        points += 2 if born <= 2 else 0
    if died is not None:
        if died > 1:
            return None
        points += 2
    for one, other in ((a, b), (b, a)):
        if one.death[1] and other.made[0] and other.record_type in WHILE_ALIVE and other.made[0] > one.death[1]:
            return None  # dead by then
        if stated.UNMARRIED & one.stated and other.spouses and not _shares(one.spouses, other.spouses):
            return None
        if "no children" in one.stated and other.children and not _shares(one.children, other.children):
            return None
    for role in ("father", "mother"):
        said = agrees(getattr(a, role), getattr(b, role))
        if said is False:
            return None
        points += 3 if said else 0
    points += 3 * (_shares(a.spouses, b.spouses) + _shares(a.children, b.children))
    points += 3 if households.fits(a.household, b.household) else 0
    here, there = a.words, b.words
    if a.record_type == b.record_type == "census" and a.made == b.made and a.made[0] and here and there:
        if not _local(here, a) & _local(there, b):
            return None  # counted in two places in one census
    if _local(here, a) & _local(there, b):
        points += 2
    elif here & there:
        points += 1
    return points


def _local(words: set[str], m: Mention) -> set[str]:
    """The words that name a town or county, not a whole state."""
    return words - {w for s in states(m.places) for w in place_words(s)}


def _fits(m: Mention, c: Candidate) -> int | None:
    scores = [_likeness(m, x) for x in c.all]
    return None if None in scores else max(s for s in scores if s is not None)


def find(db: Database, person: Known) -> list[Candidate]:
    """Everyone of this name in the records, the one being researched first. Parents in the tree are not used."""
    seed = Mention(0, 0, 0, "", "", True, (None, None), person.birth, person.birth_exact, person.death,
                   person.places, spouses=person.spouses, children=person.children, stated=person.stated)
    found = [Candidate([], True, seed)]
    for m in sorted(_mentions(db, person), key=lambda m: (-m.details, m.record_person_id)):
        scores = [(s, -n) for n, c in enumerate(found) if (s := _fits(m, c)) is not None and s >= ENOUGH]
        if scores:
            found[-max(scores)[1]].mentions.append(m)
        elif m.birth[0] or m.death[0] or m.father[0] or m.mother[0] or m.spouses or m.children:
            found.append(Candidate([m]))
    # A record placed later can show that two of them were one all along.
    for c in found[:0:-1]:
        for other in found[:found.index(c)]:
            fits = [_fits(m, other) for m in c.mentions]
            if None not in fits and max(s for s in fits if s is not None) >= ENOUGH:
                other.mentions += c.mentions
                found.remove(c)
                break
    return [found[0], *sorted(found[1:], key=lambda c: -len(c.mentions))][:MOST + 1]


def told(found: list[Candidate], rows: list[Any], child: str) -> str:
    """The sorting as the judge hears it. Empty when the records show only one person of the name."""
    place = {r["reading_id"]: f"T{n}" for n, r in enumerate(rows, 1) if not r["sibling"]}
    lines = []
    for c in found:
        shown = [m for m in c.mentions if m.open or m.reading_id in place]
        if shown:
            titles = ", ".join(place.get(m.reading_id) or m.title for m in shown[:6])
            who = f"The {child} in question" if c.ours else f"Someone else named {child}"
            lines.append(f"- {who}: {Candidate(shown).summary}. Records: {titles}")
    if not any(line.startswith("- Someone") for line in lines):
        return ""
    return ("Everyone of this name in the records read so far, sorted by plain rules into the people they seem to be:\n"
            + "\n".join(lines) + "\nThe sorting can be wrong, and two of these may be one person. Weigh whether the "
                                 "testimony is about the right one.\n\n")


def shown(found: list[Candidate]) -> list[dict[str, Any]]:
    """The sorting for the case page. Empty when there is only one person of the name."""
    if len(found) < 2:
        return []
    return [{"ours": c.ours, "summary": c.summary if c.mentions else "no record fits yet",
             "records": [{"artifact_id": m.artifact_id, "title": m.title} for m in c.mentions]} for c in found]

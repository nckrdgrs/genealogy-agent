"""Is the person on this page the person in the tree? Plain rules, with every reason written down."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from . import stated
from .dates import day, years
from .db import Database
from .names import fold, full, same_given, same_name, same_surname
from .places import explain, joined, town
from .reading import on_page
from .tree import Known

# Record types made close to the event by someone who should have known the parents.
NAMES_PARENTS = {"birth", "baptism", "marriage", "death", "bible", "probate"}
# Made only of someone living. Births were registered late, and pensions paid to a widow, so those are not here.
WHILE_ALIVE = {"census", "marriage", "baptism", "immigration", "naturalization"}
SLIP = timedelta(days=31)  # between two days that may be one, misread or counted by another calendar
_PLACE_NOISE = {"county", "co", "usa", "us", "united", "states", "city", "town", "township", "of", "the", "st"}


@dataclass
class Match:
    child: Any
    father: Any = None
    mother: Any = None
    stated: bool = True
    supports: list[str] = field(default_factory=list)
    against: list[str] = field(default_factory=list)
    # What few others of the name would share: a day of birth or death, a town, a husband, wife or child.
    telling: set[str] = field(default_factory=set)

    @property
    def level(self) -> str:
        """How surely this is the person. A birth year and a state fit many people of one name."""
        return "strong" if len(self.telling) > 1 else "moderate" if self.telling else "weak"


@dataclass
class Outcome:
    """``match`` when the page is about this person and names a parent; otherwise the reason it is not."""

    kind: str  # match, different, weak, unnamed, silent
    detail: str = ""
    match: Match | None = None
    person: Any = None  # who on the page was taken for this person
    weighed: Match | None = None  # what speaks for and against that, whether or not a parent is named


def birth_years(rp: Any, record_date: str) -> tuple[int | None, int | None, bool]:
    """Birth years a record allows, and whether it states the date outright."""
    span = years(on_page(rp, "birth_date"))
    if span != (None, None):
        return span[0], span[1], True
    made = years(record_date)[0]
    told = on_page(rp, "age")
    age = re.search(r"\d+", told)
    if made and age:
        whole = int(age.group())
        if re.search(r"mo|month|week|wk|day|\d+/12", told, re.I) and not re.search(r"y", told, re.I):
            whole = 0
        return made - whole - 1, made - whole, False
    return None, None, False


def place_words(place: str) -> set[str]:
    return {w for w in joined(fold(place)).split() if w not in _PLACE_NOISE and len(w) > 1}


def _town_words(place: str) -> set[str]:
    return place_words(town(place))


def compare(db: Database, reading: Any, person: Known) -> Outcome:
    people = {r["id"]: r for r in db.all("SELECT * FROM record_person WHERE reading_id = ?", reading["id"])}
    relations = db.all("SELECT * FROM record_relation WHERE reading_id = ?", reading["id"])
    best = Outcome("silent")
    rank = ["silent", "unnamed", "different", "weak", "match"]
    for rp in people.values():
        if not same_given(rp["given"], person.given) and not any(
            same_given(rp["given"], g) for g, _ in person.names
        ):
            continue
        if not any(same_name((rp["given"], rp["surname"]), n) for n in person.names):
            continue
        if rp["sex"] and person.sex and rp["sex"] != person.sex:
            continue
        outcome = _judge(reading, person, rp, people, relations)
        if outcome.match and outcome.match.child is rp and (early := _too_early(db, reading, person)):
            outcome.match.against.append(early)
        outcome.person = rp
        better = rank.index(outcome.kind) - rank.index(best.kind)
        if better > 0 or (better == 0 and outcome.match and best.match
                          and len(outcome.match.supports) > len(best.match.supports)):
            best = outcome
    return best


def _too_early(db: Database, reading: Any, person: Known) -> str:
    """Whether the record was made weeks before the day this person was born, though in about the same year."""
    made = day(reading["record_date"])
    born = [day(f["date"]) for f in db.all(
        "SELECT date FROM fact WHERE person_id = ? AND type = 'birth' AND set_aside = 0", person.id)]
    if not made or not born or any(b is None or made > b - timedelta(days=30) for b in born):
        return ""
    return f"The record was made on {reading['record_date']}, before the day this person was born."


def _judge(reading: Any, person: Known, rp: Any, people: dict[int, Any], relations: list[Any]) -> Outcome:
    m = Match(rp)
    who = full(rp["given"], rp["surname"])
    low, high, exact = birth_years(rp, reading["record_date"])
    if low and high and person.birth[0] and person.birth[1]:
        gap = max(person.birth[0] - high, low - person.birth[1], 0)
        allowed = 1 if exact and person.birth_exact else 5
        shown = str(high) if low == high or not exact else f"{low}–{high}"
        ours = str(person.birth[0]) if person.birth[0] == person.birth[1] else f"{person.birth[0]}–{person.birth[1]}"
        if gap > allowed:
            return Outcome("different", f"{who} in this record was born about {shown}, not {ours}.")
        if gap <= (0 if exact and person.birth_exact else 2):
            m.supports.append(f"Birth year fits: the record gives {shown}, the tree has {ours}.")
        else:
            m.against.append(f"Birth year is {gap} years off: the record gives {shown}, the tree has {ours}.")
    elif low and person.birth_guess and abs(low - person.birth_guess) > 25:
        return Outcome("different", f"{who} in this record was born about {low}, which does not fit the family.")
    for days, field_, what in ((person.birth_days, "birth_date", "birth"), (person.death_days, "death_date", "death")):
        given = day(on_page(rp, field_))
        if given in days:
            m.telling.add(f"day of {what}")
        elif given and days and min(abs(given - x) for x in days) > SLIP:
            m.against.append(f"The day of {what} differs: the record gives {rp[field_]}, the tree has another.")
    died = years(on_page(rp, "death_date"))
    if died[0] and died[1] and person.death[0] and person.death[1]:
        gap = max(person.death[0] - died[1], died[0] - person.death[1], 0)
        if gap > 1:
            return Outcome("different", f"{who} in this record died in {died[0]}, not {person.death[0]}.")
        m.supports.append(f"Year of death fits: {died[0]}.")
    made = years(reading["record_date"])[1]
    if made and person.birth[0] and made < person.birth[0] - 1:
        return Outcome("different", f"The record was made in {made}, before this person was born.")
    began, ends = years(reading["record_date"])[0], [d[1] or 9999 for d in person.deaths or [person.death]]
    a_parent = any(r["type"] == "parent_of" and r["a_id"] == rp["id"] for r in relations)
    if began and began > max(ends, default=9999) + 1 and reading["record_type"] in WHILE_ALIVE and not (
            a_parent and reading["record_type"] != "census"):  # the parents a record names may have died before
        return Outcome("different", f"The record was made in {began}, but this person died in {max(ends)}.")

    ours_places = set().union(*(place_words(p) for p in person.places)) if person.places else set()
    theirs = place_words(" ".join((reading["record_place"], rp["birth_place"], rp["death_place"], rp["residence"])))
    when = [y for y in (made, years(on_page(rp, "birth_date"))[1]) if y]
    renamed = explain(person.places, ", ".join((reading["record_place"], rp["birth_place"], rp["death_place"],
                                                rp["residence"])), min(when, default=None))
    shared = ours_places & theirs
    if any(_town_words(a) & _town_words(b) for a in person.places for b in (
            reading["record_place"], rp["birth_place"], rp["death_place"], rp["residence"])):
        m.telling.add("town")
    if shared:
        m.supports.append(f"The place fits: {', '.join(sorted(w.replace("_", " ").title() for w in shared))}.")
    elif renamed:
        m.supports.append(f"The place fits: {renamed}.")
    elif ours_places and theirs:
        m.against.append(f"No place in common: the record has {reading['record_place'] or rp['birth_place']}, "
                         f"the tree has {person.places[0]}.")

    related: dict[str, list[Any]] = {"spouse": [], "parent": [], "child": []}
    for r in relations:
        if r["type"] == "spouse_of" and rp["id"] in (r["a_id"], r["b_id"]):
            related["spouse"].append(people[r["b_id"] if r["a_id"] == rp["id"] else r["a_id"]])
        elif r["type"] == "parent_of" and r["b_id"] == rp["id"] and r["quote_ok"]:
            related["parent"].append((people[r["a_id"]], r))
        elif r["type"] == "parent_of" and r["a_id"] == rp["id"]:
            related["child"].append(people[r["b_id"]])
    for label, listed in (("spouse", person.spouses), ("child", person.children)):
        for other in related[label]:
            if any(o[0] and other["given"] and same_name((other["given"], other["surname"]), o) for o in listed):
                m.supports.append(f"It also names a {label} in the tree, {full(other['given'], other['surname'])}.")
                m.telling.add(label)
                break

    if stated.UNMARRIED & person.stated and any(x["given"] for x in related["spouse"]) and not _known(
            related["spouse"], person.spouses):
        m.against.append(f"It gives {who} a husband or wife, but you entered that they never married.")
    if "no children" in person.stated and any(x["given"] for x in related["child"]) and not _known(
            related["child"], person.children):
        m.against.append(f"It gives {who} a child, but you entered that they had none.")
    if stated.COMPLETE["children"] in person.stated and (more := _others(related["child"], person.children)):
        m.against.append(f"It gives {who} a child, {more}, but you entered that all their children are in the tree.")
    theirs_too = {r["a_id"] for r in relations if r["type"] == "parent_of" and r["b_id"] == rp["id"]}
    if "no brothers or sisters" in person.stated and any(
            (r["type"] == "parent_of" and r["a_id"] in theirs_too and r["b_id"] != rp["id"])
            or (r["type"] == "sibling_of" and rp["id"] in (r["a_id"], r["b_id"])) for r in relations):
        m.against.append(f"It gives {who} a brother or sister, but you entered that they had none.")
    if stated.COMPLETE["siblings"] in person.stated:
        beside = {x for r in relations for x in (r["a_id"], r["b_id"]) if x != rp["id"] and (
            (r["type"] == "parent_of" and r["a_id"] in theirs_too and x == r["b_id"])
            or (r["type"] == "sibling_of" and rp["id"] in (r["a_id"], r["b_id"])))}
        if more := _others([people[x] for x in beside], person.siblings):
            m.against.append(f"It gives {who} a brother or sister, {more}, but you entered that all of them are in "
                             "the tree.")

    outright = []
    for parent, relation in related["parent"]:
        if not parent["given"]:
            continue
        quote = fold(relation["quote"])
        sex = parent["sex"] or ("F" if re.search(r"\b(mother|wife|dau)\b", quote) and "father" not in quote
                                else "M" if "father" in quote and "mother" not in quote else "")
        if sex == "M" and m.father is None:
            m.father = parent
        elif sex == "F" and m.mother is None:
            m.mother = parent
        else:
            continue
        outright.append(bool(relation["stated"]))
    if m.father and m.mother and fold(m.father["given"]) == fold(m.mother["given"]):
        m.mother = None  # "Mrs. John Smith" is not a mother's name
    if not (m.father or m.mother):
        return Outcome("unnamed", f"{who} appears here, but no parent is named.", weighed=m) if m.supports \
            else Outcome("silent")
    m.stated = all(outright)

    child_born = person.birth_year or (high if low else None)
    for parent, label, oldest in ((m.father, "father", 85), (m.mother, "mother", 56)):
        if parent is None or not child_born:
            continue
        p_low, p_high, _ = birth_years(parent, reading["record_date"])
        if p_low and p_high and (child_born - p_low < 13 or child_born - p_high > oldest):
            return Outcome("different", f"The {label} named here was born about {p_high}, which is impossible "
                                        f"for a child born about {child_born}.")
    if not m.supports:
        kind = "different" if m.against else "weak"
        return Outcome(kind, " ".join(m.against) or f"Only the name {who} matches. A date or place is needed.",
                       weighed=m)
    return Outcome("match", match=m, weighed=m)


def _known(named: list[Any], ours: list[tuple[str, str]]) -> bool:
    """Whether someone a record names is already in the tree in that place."""
    return any(o[0] and x["given"] and same_name((x["given"], x["surname"]), o) for x in named for o in ours)


def _others(named: list[Any], ours: list[tuple[str, str]]) -> str:
    """Someone a record names who is not in the tree in that place, by first name."""
    # By first name alone, because a daughter may appear under her husband's surname.
    return next((x["given"] for x in named if x["given"] and not any(
        o[0] and same_given(x["given"], o[0]) for o in ours)), "")


def parent_name(father_surname: str, given: str, surname: str) -> tuple[str, str]:
    """A mother's name with a married surname removed, since it says nothing about her birth family."""
    return given, "" if father_surname and surname and same_surname(father_surname, surname) else surname


def agrees(ours: tuple[str, str], theirs: tuple[str, str]) -> bool | None:
    """Whether two names for a parent agree. ``None`` when one side gives no first name."""
    if not ours[0] or not theirs[0]:
        return None
    return same_name(ours, theirs)


def independent(a: str, b: str) -> bool:
    """False when one text looks like a copy of the other, such as a reprinted notice."""
    x, y = fold(a)[:4000], fold(b)[:4000]
    if not x or not y:
        return True
    return SequenceMatcher(None, x, y, autojunk=False).quick_ratio() < 0.9 or \
        SequenceMatcher(None, x.split(), y.split(), autojunk=False).ratio() < 0.8

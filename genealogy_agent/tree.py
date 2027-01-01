"""Trees and the people in them.

People live in one registry shared by every tree. A tree is only a name and a starting person, so someone who belongs
to two trees is one person, and whatever was learned about them for one tree already serves the other.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any

from . import stated
from .dates import day, years
from .db import Change, Database, insert, now
from .names import fold, full, same_name, same_surname

LIVING_SPAN = 110
GENERATION = 27
BIRTH_TYPES = ("birth", "baptism")


@dataclass
class Known:
    """What the tree knows about one person, for searching and matching."""

    id: int
    given: str
    surname: str
    sex: str
    names: list[tuple[str, str]]
    birth: tuple[int | None, int | None]
    birth_exact: bool
    death: tuple[int | None, int | None]
    places: list[str]
    spouses: list[tuple[str, str]] = field(default_factory=list)
    children: list[tuple[str, str]] = field(default_factory=list)
    birth_guess: int | None = None
    # Possible parents from clues: given name, surname, year of death. Used to aim searches only.
    hints: list[tuple[str, str, int | None]] = field(default_factory=list)
    married: list[str] = field(default_factory=list)  # a woman's surnames by marriage, latest first
    living: str = "unknown"  # what the user said: yes, no or unknown
    # Every date of birth and death on file, also where they disagree, for ruling records out.
    births: list[tuple[int | None, int | None]] = field(default_factory=list)
    deaths: list[tuple[int | None, int | None]] = field(default_factory=list)
    death_place: str = ""
    birth_days: list[date] = field(default_factory=list)  # where the day itself is known
    death_days: list[date] = field(default_factory=list)
    stated: frozenset[str] = frozenset()  # what the user knows of their life in general, from stated.KINDS
    siblings: list[tuple[str, str]] = field(default_factory=list)  # only filled in once all of them are known
    seeking: bool = True  # whether a search is to find their parents, rather than more about them

    @property
    def ruled_out(self) -> set[str]:
        """Kinds of record that cannot exist or are not needed, by what the user knows."""
        return stated.ruled_out(self.stated)

    def by_surname(self) -> list[Known]:
        """This person once for each surname to search under. A woman's married names come before her maiden name."""
        names = {fold(s): s for s in [*self.married, self.surname]}
        return [replace(self, surname=s) for s in names.values()]

    @property
    def name(self) -> str:
        return full(self.given, self.surname)

    @property
    def birth_year(self) -> int | None:
        low, high = self.birth
        if low and high and high - low <= 10:
            return (low + high) // 2
        return None

    @property
    def death_year(self) -> int | None:
        low, high = self.death
        return low if low and low == high else None


def active(db: Database) -> Any:
    """The tree the agent is working on, or None before the first one is made."""
    return db.one("SELECT * FROM tree WHERE active = 1")


def root_id(db: Database) -> int | None:
    tree = active(db)
    return tree["root_id"] if tree else None


def create(c: Change, name: str, root: int | None, *, activate: bool = True) -> int:
    first = c.conn.execute("SELECT 1 FROM tree").fetchone() is None
    tree_id = insert(c.conn, "tree", name=name.strip()[:120] or "Untitled tree", root_id=root, created_at=now())
    if activate or first:
        set_active(c, tree_id)
    return tree_id


def set_active(c: Change, tree_id: int) -> None:
    c.conn.execute("UPDATE tree SET active = 0 WHERE active = 1")
    c.conn.execute("UPDATE tree SET active = 1 WHERE id = ?", (tree_id,))


def members(db: Database, root: int | None) -> set[int]:
    """Everyone in the tree grown from this person: ancestors, all their descendants, relatives you recorded, and those
    they had families with."""
    if root is None:
        return set()
    return {r[0] for r in db.all(
        "WITH RECURSIVE "
        "up(id) AS (SELECT ? UNION SELECT l.parent_id FROM parent_link l JOIN up ON l.child_id = up.id), "
        "family(id) AS (SELECT id FROM up "
        "UNION SELECT l.child_id FROM parent_link l JOIN family f ON l.parent_id = f.id "
        "UNION SELECT k.b_id FROM kin k JOIN family f ON k.a_id = f.id "
        "UNION SELECT k.a_id FROM kin k JOIN family f ON k.b_id = f.id "
        "UNION SELECT o.child_id FROM other_parent o JOIN family f ON o.parent_id = f.id "
        "UNION SELECT o.parent_id FROM other_parent o JOIN family f ON o.child_id = f.id) "
        "SELECT id FROM family UNION SELECT c.b_id FROM couple c JOIN family f ON f.id = c.a_id "
        "UNION SELECT c.a_id FROM couple c JOIN family f ON f.id = c.b_id", root)}


def parents(db: Database, person_id: int) -> dict[str, Any]:
    return {r["role"]: r for r in db.all("SELECT * FROM parent_link WHERE child_id = ?", person_id)}


def known_beside(db: Database, child_id: int, role: str) -> list[tuple[str, str]]:
    """The names of the further parents of this role. A record that names one of them contradicts nothing."""
    return [(r["given"], r["surname"]) for r in db.all(
        "SELECT p.given, p.surname FROM other_parent o JOIN person p ON p.id = o.parent_id WHERE o.child_id = ? AND "
        "o.role = ?", child_id, role)]


def is_settled(link: Any, check: bool = False) -> bool:
    """Whether a parent is known, so that nothing is searched for or asked to find or prove them.

    What the user entered, imported or approved is known. Only a parent the agent suggested is still open. With
    ``check``, from the setting of that name, records must also have proven the parent.
    """
    if link is None or link["status"] == "provisional":
        return False
    return not check or (link["status"] == "confirmed" and link["strength"] == "proven")


def sought(db: Database, person_id: int, check: bool = False) -> list[str]:
    """The parents still to be found or proven. Empty once both are settled."""
    links = parents(db, person_id)
    return [role for role in ("father", "mother") if not is_settled(links.get(role), check)]


def origin(db: Database, link: Any) -> str:
    """Where a parent in the tree comes from: the agent, a file, or the user, by approval or by hand."""
    if link["status"] != "confirmed":
        return "file" if link["status"] == "imported" else "agent"
    return "approved" if link["proposal_id"] and db.one(
        "SELECT 1 FROM proposal WHERE id = ? AND status = 'approved'", link["proposal_id"]) else "you"


def known(db: Database, person_id: int, *, apart: bool = False, without: int = 0) -> Known:
    """What the tree knows of someone. ``apart`` leaves out what open claims about their own parents added, so that
    such a claim does not vouch for the records it rests on. ``without`` leaves out one claim, even an approved one."""
    p = db.one("SELECT * FROM person WHERE id = ?", person_id)
    if p is None:
        raise KeyError(person_id)
    birth: tuple[int | None, int | None] = (None, None)
    death: tuple[int | None, int | None] = (None, None)
    exact = False
    places: list[str] = []
    births: list[tuple[int | None, int | None]] = []
    deaths: list[tuple[int | None, int | None]] = []
    birth_days: list[date] = []
    death_days: list[date] = []
    death_place = ""
    facts = db.all(
        "SELECT * FROM fact WHERE person_id = ?1 AND set_aside = 0 AND NOT (?2 AND status = 'provisional' AND "
        "coalesce(proposal_id, 0) IN (SELECT id FROM proposal WHERE child_id = ?1)) "
        "AND (?3 = 0 OR proposal_id IS NOT ?3) "
        "ORDER BY CASE status WHEN 'confirmed' THEN 0 WHEN 'imported' THEN 1 ELSE 2 END, id", person_id, apart, without)
    told = frozenset(f["type"] for f in facts if f["type"] in stated.KINDS)
    for f in facts:
        if f["type"] in stated.KINDS or f["type"] == "baptism" and "baptized when older" in told:
            if f["place"] and f["place"] not in places:
                places.append(f["place"])
            continue
        span = years(f["date"])
        if f["type"] in BIRTH_TYPES and birth == (None, None):
            birth, exact = span, span[0] is not None and span[0] == span[1]
        if f["type"] in ("death", "burial") and death == (None, None):
            death = span
        if span != (None, None) and f["type"] in (*BIRTH_TYPES, "death", "burial"):
            (births if f["type"] in BIRTH_TYPES else deaths).append(span)
        if f["type"] in ("birth", "death") and (exactly := day(f["date"])):
            (birth_days if f["type"] == "birth" else death_days).append(exactly)
        if f["type"] in ("death", "burial"):
            death_place = death_place or f["place"]
        if f["place"] and f["place"] not in places:
            places.append(f["place"])
    names = [(p["given"], p["surname"])]
    names += [(n["given"], n["surname"]) for n in
              db.all("SELECT * FROM person_name WHERE person_id = ?", person_id)]
    spouses = [(r["given"], r["surname"]) for r in db.all(
        "SELECT p.given, p.surname FROM couple c JOIN person p ON p.id = "
        "CASE WHEN c.a_id = ?1 THEN c.b_id ELSE c.a_id END WHERE c.a_id = ?1 OR c.b_id = ?1", person_id)]
    if p["sex"] == "F" and not stated.UNMARRIED & told:  # married women appear under a husband's surname
        names += [(p["given"], s) for _, s in spouses if s and (p["given"], s) not in names]
    children = [(r["given"], r["surname"]) for r in db.all(
        "SELECT p.given, p.surname FROM parent_link l JOIN person p ON p.id = l.child_id "
        "WHERE l.parent_id = ?", person_id)]
    result = Known(person_id, p["given"], p["surname"], p["sex"], names, birth, exact, death, places,
                   spouses, children, stated=told,
                   married=married_names(db, p) if p["sex"] == "F" and not stated.UNMARRIED & told else [],
                   living=p["living"], births=births, deaths=deaths, death_place=death_place,
                   birth_days=birth_days, death_days=death_days)
    if stated.COMPLETE["siblings"] in told:
        result.siblings = [(r["given"], r["surname"]) for r in db.all(
            "SELECT DISTINCT p.given, p.surname FROM person p WHERE p.id != ?1 AND (p.id IN (SELECT o.child_id FROM "
            "parent_link l JOIN parent_link o ON o.parent_id = l.parent_id WHERE l.child_id = ?1) OR p.id IN "
            "(SELECT CASE a_id WHEN ?1 THEN b_id ELSE a_id END FROM kin WHERE type IN ('sibling_of', "
            "'half_sibling_of') AND (a_id = ?1 OR b_id = ?1)))", person_id)]
    if not result.surname and result.married:
        # Maiden name unknown, so records have to be searched under the married name.
        result.surname = result.married[0]
    result.birth_guess = result.birth_year or _guess_birth(db, person_id)
    return result


def married_names(db: Database, woman: Any) -> list[str]:
    """Surnames a woman took by marriage, latest marriage first. Empty when only her surname at birth is known."""
    husbands = db.all(
        "SELECT p.surname, c.date FROM couple c JOIN person p ON p.id = "
        "CASE WHEN c.a_id = ?1 THEN c.b_id ELSE c.a_id END "
        "WHERE (c.a_id = ?1 OR c.b_id = ?1) AND p.sex != 'F' ORDER BY c.id DESC", woman["id"])
    found = [r["surname"] for r in sorted(husbands, key=lambda r: -(years(r["date"])[0] or 0))]
    other = db.all("SELECT surname, kind FROM person_name WHERE person_id = ? ORDER BY id DESC", woman["id"])
    found += [n["surname"] for n in other if n["kind"] == "married"]
    if not any(found) and woman["surname"]:
        # A record that used another surname most likely used her married one. A near spelling is only a variant.
        found = [n["surname"] for n in other if n["kind"] == "as recorded"
                 and not same_surname(n["surname"], woman["surname"])]
    names = {fold(s): s for s in found if fold(s) and fold(s) != fold(woman["surname"])}
    return list(names.values())


def _guess_birth(db: Database, person_id: int, depth: int = 0) -> int | None:
    """A rough birth year from children, for deciding who may be living and where to search."""
    if depth > 6:
        return None
    guesses = []
    for row in db.all("SELECT child_id FROM parent_link WHERE parent_id = ?1 UNION SELECT child_id FROM other_parent "
                      "WHERE parent_id = ?1", person_id):
        for f in db.all("SELECT date FROM fact WHERE person_id = ? AND type IN ('birth','baptism') AND set_aside = 0",
                        row["child_id"]):
            if years(f["date"])[0]:
                guesses.append(years(f["date"])[0] - GENERATION)  # type: ignore[operator]
                break
        else:
            deeper = _guess_birth(db, row["child_id"], depth + 1)
            if deeper:
                guesses.append(deeper - GENERATION)
    return min(guesses) if guesses else None


def maybe_living(db: Database, person_id: int) -> bool:
    """True unless there is reason to believe the person has died."""
    p = db.one("SELECT living FROM person WHERE id = ?", person_id)
    if p is None or p["living"] == "yes":
        return True
    if p["living"] == "no":
        return False
    if db.one("SELECT 1 FROM fact WHERE person_id = ? AND set_aside = 0 AND type IN "
              "('death','burial','probate')", person_id):
        return False
    info = known(db, person_id)
    latest = info.birth[1] or info.birth_guess
    return latest is None or latest > datetime.now(UTC).year - LIVING_SPAN


def told_kin(db: Database, person: Known, living: bool) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The husbands or wives and the children a model may be told of. Unless ``living``, without those who may be."""
    if living or not (person.spouses or person.children):
        return person.spouses, person.children
    near = db.all("SELECT p.id, p.given, p.surname FROM person p WHERE p.id IN (SELECT CASE WHEN a_id = ?1 THEN b_id "
                  "ELSE a_id END FROM couple WHERE a_id = ?1 OR b_id = ?1 UNION SELECT child_id FROM parent_link "
                  "WHERE parent_id = ?1)", person.id)
    hidden = {(r["given"], r["surname"]) for r in near if maybe_living(db, r["id"])}
    return [n for n in person.spouses if n not in hidden], [n for n in person.children if n not in hidden]


def off_limits(db: Database, person_id: int) -> bool:
    """Whether searches must leave this person out: they may be living, and the user has not said to go ahead.

    This is only about searching. What hosted models may be sent still goes by ``maybe_living``.
    """
    return maybe_living(db, person_id) and not db.value("SELECT research_living FROM person WHERE id = ?", person_id)


@dataclass
class Slot:
    number: int  # 1 is the starting person, 2n the father of n, 2n+1 the mother
    person_id: int | None
    state: str  # settled, open, missing
    unconfirmed: int  # links between here and the starting person nobody has approved
    link_id: int | None = None
    child_id: int | None = None

    @property
    def generation(self) -> int:
        return self.number.bit_length() - 1


def slots(db: Database, generations: int, root: int | None = None, check: bool = False) -> list[Slot]:
    """A person and every ancestor place above them. Starts from the active tree unless told otherwise."""
    root = root or root_id(db)
    if root is None:
        return []
    result = {1: Slot(1, root, "settled", 0)}
    for number in range(2, 2 ** (generations + 1)):
        child = result[number // 2]
        role = "mother" if number % 2 else "father"
        link = parents(db, child.person_id).get(role) if child.person_id else None
        if link is None:
            result[number] = Slot(number, None, "missing", child.unconfirmed, None, child.person_id)
            continue
        # A link resting on nothing better than a clue counts as unconfirmed even when placed.
        waiting = child.unconfirmed + (link["status"] == "provisional")
        result[number] = Slot(number, link["parent_id"], "settled" if is_settled(link, check) else "open",
                              waiting, link["id"], child.person_id)
    return [result[n] for n in sorted(result)]


def is_ancestor(db: Database, ancestor: int, person: int) -> bool:
    """True if ``ancestor`` is ``person`` or above them. Prevents a loop in the tree."""
    return bool(db.value(
        "WITH RECURSIVE up(id) AS (SELECT ? UNION SELECT l.parent_id FROM parent_link l JOIN up "
        "ON l.child_id = up.id) SELECT 1 FROM up WHERE id = ?", person, ancestor))


def link_parent(db: Database, c: Change, child_id: int, parent_id: int, role: str, *, status: str,
                strength: str = "", proposal_id: int | None = None) -> int:
    if is_ancestor(db, child_id, parent_id):
        raise ValueError("That would make someone their own ancestor.")
    link = c.insert("parent_link", child_id=child_id, parent_id=parent_id, role=role, status=status,
                    strength=strength, proposal_id=proposal_id)
    pair = parents(db, child_id)
    if len(pair) == 2:
        add_couple(db, c, pair["father"]["parent_id"], pair["mother"]["parent_id"])
    return link


def add_couple(db: Database, c: Change, a: int, b: int, date: str = "", place: str = "") -> None:
    if not db.one("SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", a, b):
        c.insert("couple", a_id=a, b_id=b, date=date, place=place)


def find_partner(db: Database, person_id: int, name: tuple[str, str]) -> int | None:
    """A partner of this person already in the tree under a compatible name."""
    for row in db.all(
        "SELECT p.* FROM couple c JOIN person p ON p.id = CASE WHEN c.a_id = ?1 THEN c.b_id ELSE c.a_id END "
        "WHERE c.a_id = ?1 OR c.b_id = ?1", person_id
    ):
        if name[0] and row["given"] and same_name(name, (row["given"], row["surname"])):
            return int(row["id"])
    return None


def find_couple(db: Database, child: Known, father: tuple[str, str], mother: tuple[str, str]) -> tuple[int, int] | None:
    """The one couple already in the registry who could be these parents, so a second tree joins the first.

    Asks for both full names, including the mother's maiden name, and for the child to fit among their other children.
    """
    if not (all(father) and all(mother) and child.birth_year):
        return None
    found = []
    for r in db.all("SELECT f.id AS f, f.given AS fg, f.surname AS fs, m.id AS m, m.given AS mg, m.surname AS ms "
                    "FROM couple c JOIN person f ON f.id IN (c.a_id, c.b_id) AND f.sex = 'M' "
                    "JOIN person m ON m.id IN (c.a_id, c.b_id) AND m.sex = 'F'"):
        if not (r["fg"] and r["mg"] and r["ms"] and same_name(father, (r["fg"], r["fs"]))
                and same_name(mother, (r["mg"], r["ms"]))):
            continue
        siblings = [known(db, x["child_id"]) for x in db.all(
            "SELECT a.child_id FROM parent_link a JOIN parent_link b ON b.child_id = a.child_id "
            "WHERE a.parent_id = ? AND b.parent_id = ? AND a.child_id != ?", r["f"], r["m"], child.id)]
        born = [s.birth_year for s in siblings if s.birth_year]
        places = {p for s in siblings for p in _localities(s)} & _localities(child)
        if born and max(abs(b - child.birth_year) for b in born) <= 25 and places:
            found.append((int(r["f"]), int(r["m"])))
    return found[0] if len(found) == 1 else None


def _localities(person: Known) -> set[str]:
    """The first part of each place, such as a town, which is where same-name couples usually differ."""
    return {fold(p.split(",")[0]) for p in person.places if p.strip()} - {""}

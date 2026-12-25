"""Reading the tree: ancestor slots, what is known about a person, and who may be living."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .dates import years
from .db import Change, Database
from .names import full, same_name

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


def root_id(db: Database) -> int | None:
    value = db.get("root")
    return value if value and db.one("SELECT 1 FROM person WHERE id = ?", value) else None


def parents(db: Database, person_id: int) -> dict[str, Any]:
    return {r["role"]: r for r in db.all("SELECT * FROM parent_link WHERE child_id = ?", person_id)}


def known(db: Database, person_id: int) -> Known:
    p = db.one("SELECT * FROM person WHERE id = ?", person_id)
    if p is None:
        raise KeyError(person_id)
    birth: tuple[int | None, int | None] = (None, None)
    death: tuple[int | None, int | None] = (None, None)
    exact = False
    places: list[str] = []
    for f in db.all(
        "SELECT * FROM fact WHERE person_id = ? "
        "ORDER BY CASE status WHEN 'confirmed' THEN 0 WHEN 'imported' THEN 1 ELSE 2 END, id", person_id
    ):
        span = years(f["date"])
        if f["type"] in BIRTH_TYPES and birth == (None, None):
            birth, exact = span, span[0] is not None and span[0] == span[1]
        if f["type"] in ("death", "burial") and death == (None, None):
            death = span
        if f["place"] and f["place"] not in places:
            places.append(f["place"])
    names = [(p["given"], p["surname"])]
    names += [(n["given"], n["surname"]) for n in
              db.all("SELECT * FROM person_name WHERE person_id = ?", person_id)]
    spouses = [(r["given"], r["surname"]) for r in db.all(
        "SELECT p.given, p.surname FROM couple c JOIN person p ON p.id = "
        "CASE WHEN c.a_id = ?1 THEN c.b_id ELSE c.a_id END WHERE c.a_id = ?1 OR c.b_id = ?1", person_id)]
    if p["sex"] == "F":  # married women appear under a husband's surname
        names += [(p["given"], s) for _, s in spouses if s and (p["given"], s) not in names]
    children = [(r["given"], r["surname"]) for r in db.all(
        "SELECT p.given, p.surname FROM parent_link l JOIN person p ON p.id = l.child_id "
        "WHERE l.parent_id = ?", person_id)]
    result = Known(person_id, p["given"], p["surname"], p["sex"], names, birth, exact, death, places,
                   spouses, children)
    if not result.surname and p["sex"] == "F":
        # Maiden name unknown, so records have to be searched under the married name.
        result.surname = next((s for _, s in spouses if s), "")
    result.birth_guess = result.birth_year or _guess_birth(db, person_id)
    return result


def _guess_birth(db: Database, person_id: int, depth: int = 0) -> int | None:
    """A rough birth year from children, for deciding who may be living and where to search."""
    if depth > 6:
        return None
    guesses = []
    for row in db.all("SELECT child_id FROM parent_link WHERE parent_id = ?", person_id):
        for f in db.all("SELECT date FROM fact WHERE person_id = ? AND type IN ('birth','baptism')",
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
    if db.one("SELECT 1 FROM fact WHERE person_id = ? AND type IN ('death','burial','probate')", person_id):
        return False
    info = known(db, person_id)
    latest = info.birth[1] or info.birth_guess
    return latest is None or latest > datetime.now(UTC).year - LIVING_SPAN


@dataclass
class Slot:
    number: int  # 1 is the starting person, 2n the father of n, 2n+1 the mother
    person_id: int | None
    state: str  # proven, unproven, missing
    unconfirmed: int  # links between here and the starting person nobody has approved
    link_id: int | None = None
    child_id: int | None = None

    @property
    def generation(self) -> int:
        return self.number.bit_length() - 1


def slots(db: Database, generations: int) -> list[Slot]:
    """The starting person and every ancestor place above them."""
    root = root_id(db)
    if root is None:
        return []
    result = {1: Slot(1, root, "proven", 0)}
    for number in range(2, 2 ** (generations + 1)):
        child = result[number // 2]
        role = "mother" if number % 2 else "father"
        link = parents(db, child.person_id).get(role) if child.person_id else None
        if link is None:
            result[number] = Slot(number, None, "missing", child.unconfirmed, None, child.person_id)
            continue
        proven = link["status"] == "confirmed" and link["strength"] == "proven"
        # A link resting on nothing better than a clue counts as unconfirmed even when placed.
        waiting = child.unconfirmed + (link["status"] == "provisional")
        result[number] = Slot(number, link["parent_id"], "proven" if proven else "unproven",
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


def replace_tree(db: Database, c: Change) -> None:
    """Empty the tree and its research. Uploaded records stay."""
    for table in ("comparison", "evidence", "lead", "search", "request", "research"):
        c.conn.execute(f"DELETE FROM {table}")
    for table in ("fact", "person_name", "couple", "parent_link", "proposal", "person"):
        c.conn.execute(f"DELETE FROM {table}")
    c.conn.execute("DELETE FROM change")
    c.conn.execute("DELETE FROM kv WHERE key = 'root'")

"""The people a record names: which of them are in the tree, and adding the others by the relationships it gives."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from .db import Change, Database
from .households import look_again
from .matching import birth_years
from .names import fold, full, same_given, same_surname, words
from .proposals import DecisionError, record_facts, refresh
from .reading import INVERSE, SYMMETRIC
from .tree import add_couple, is_ancestor, known, link_parent, parents

BACK = {v: k for k, v in INVERSE.items()}
KIN = (SYMMETRIC | set(BACK)) - {"parent_of", "spouse_of"}  # kept as they are; the other two shape the tree


def flip(kind: str) -> str:
    """The same relationship told from the other side."""
    return INVERSE.get(kind) or BACK.get(kind) or kind


def _forward(a: int, kind: str, b: int) -> tuple[int, str, int]:
    return (b, INVERSE[kind], a) if kind in INVERSE else (a, kind, b)


def _name(db: Database, person_id: int) -> str:
    p = db.one("SELECT given, surname FROM person WHERE id = ?", person_id)
    return full(p["given"], p["surname"]) if p else "Unknown"


# Who is who --------------------------------------------------------------------------------


def identified(db: Database, artifact_id: int | None = None) -> dict[int, int]:
    """Names in a record, or in all of them, that are settled as people in the tree. Your own word comes last, so it
    wins."""
    return {r["rp"]: r["person_id"] for r in db.all(
        "SELECT rp, person_id FROM ("
        "SELECT 1 AS n, f.record_person_id AS rp, f.person_id FROM fact f "
        "UNION SELECT 2, CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END, l.parent_id FROM evidence e "
        "  JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved') "
        "  JOIN parent_link l ON l.proposal_id = p.id AND l.child_id = p.child_id "
        "UNION SELECT 3, e.child_rp, p.child_id FROM evidence e "
        "  JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved') WHERE e.sibling = '' "
        "UNION SELECT 4, record_person_id, person_id FROM record_link) x "
        "JOIN record_person q ON q.id = x.rp JOIN reading r ON r.id = q.reading_id "
        "WHERE ?1 IS NULL OR r.artifact_id = ?1 ORDER BY n", artifact_id)}


class Names:
    """Everyone here under each name they are known by, for finding the one a record may mean."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.by_surname: dict[str, list[tuple[int, str, str, str]]] = {}
        self.spelled: dict[str, list[tuple[int, str, str, str]]] = {}  # everyone whose surname fits a spelling
        for r in db.all(
            "SELECT id, given, surname, sex FROM person UNION "
            "SELECT p.id, n.given, n.surname, p.sex FROM person_name n JOIN person p ON p.id = n.person_id UNION "
            "SELECT w.id, w.given, h.surname, w.sex FROM couple c JOIN person w ON w.id IN (c.a_id, c.b_id) "
            "AND w.sex = 'F' JOIN person h ON h.id IN (c.a_id, c.b_id) AND h.id != w.id"
        ):
            if words(r["given"]) and fold(r["surname"]):
                self.by_surname.setdefault(r["surname"], []).append((r["id"], r["given"], r["surname"], r["sex"]))

    def alike(self, rp: Any, record_date: str) -> list[int]:
        low, high, _ = birth_years(rp, record_date)
        found: dict[int, None] = {}
        spelling = rp["surname"]
        if spelling not in self.spelled:
            self.spelled[spelling] = [x for surname, people in self.by_surname.items()
                                      if same_surname(surname, spelling) for x in people]
        for person_id, given, _, sex in self.spelled[spelling]:
            if person_id in found or (sex and rp["sex"] and sex != rp["sex"]) or not same_given(given, rp["given"]):
                continue
            born = known(self.db, person_id).birth
            if low and high and born[0] and born[1] and max(born[0] - high, low - born[1]) > 3:
                continue
            found[person_id] = None
        return list(found)


def named(db: Database, artifact_id: int) -> list[dict[str, Any]]:
    """Everyone a record names, whether they are in the tree, and how the record ties them to people who are."""
    settled = identified(db, artifact_id)
    registry = Names(db)
    result = []
    for reading in db.all("SELECT * FROM reading WHERE artifact_id = ? ORDER BY page_from, id", artifact_id):
        people = db.all("SELECT * FROM record_person WHERE reading_id = ? ORDER BY id", reading["id"])
        taken = set(settled.values())
        alike = {p["id"]: [x for x in registry.alike(p, reading["record_date"]) if x not in taken]
                 for p in people if p["id"] not in settled}
        # One person of the same name is probably the one meant, but the screen says it is only by name.
        meant = settled | {rp: found[0] for rp, found in alike.items() if len(found) == 1}
        tied = ties(db.all("SELECT * FROM record_relation WHERE reading_id = ? ORDER BY id", reading["id"]), people,
                    meant)
        for p in people:
            here = settled.get(p["id"])
            proposed = []
            for tie in tied.get(p["id"], []):
                other = meant[tie["rp"]]
                if other == here or (here and (tie["inferred"] or held(db, here, tie["type"], other))):
                    continue
                proposed.append({"type": tie["type"], "person_id": other, "name": _name(db, other),
                                 "sure": tie["rp"] in settled, "stated": tie["stated"], "quote": tie["quote"],
                                 "because": tie["inferred"]})
            birth = next((date for kind, date, *_ in record_facts(p, reading) if kind == "birth"), "")
            result.append({**dict(p), "flags": json.loads(p["flags"]), "birth_date": birth, "person_id": here,
                           "alike": alike.get(p["id"], []), "proposed": proposed})
    return result


def ties(relations: list[Any], people: list[Any], meant: dict[int, int]) -> dict[int, list[dict[str, Any]]]:
    """For each name, its relationships to names known to be people in the tree, told from its own side."""
    found: dict[int, list[dict[str, Any]]] = {}

    def tie(rp: int, kind: str, other: int, stated: bool, quote: str = "", inferred: str = "") -> None:
        mine = found.setdefault(rp, [])
        if other in meant and not any(meant[x["rp"]] == meant[other] and (inferred or x["type"] == kind) for x in mine):
            mine.append({"type": kind, "rp": other, "stated": stated, "quote": quote, "inferred": inferred})

    for r in relations:
        tie(r["a_id"], r["type"], r["b_id"], bool(r["stated"]), r["quote"])
        tie(r["b_id"], flip(r["type"]), r["a_id"], bool(r["stated"]), r["quote"])
    # Children listed under someone who is not in the tree are at least tied to each other.
    names = {p["id"]: full(p["given"], p["surname"]) for p in people}
    children: dict[int, list[int]] = {}
    for r in relations:
        if r["type"] == "parent_of" and r["a_id"] not in meant:
            children.setdefault(r["a_id"], []).append(r["b_id"])
    for parent, listed in children.items():
        for a in listed:
            for b in listed:
                if a != b:
                    tie(a, "sibling_of", b, False, inferred=f"Both are listed as children of {names[parent]}.")
    return found


def held(db: Database, a: int, kind: str, b: int) -> bool:
    """Whether the tree already has this relationship, approved or claimed."""
    a, kind, b = _forward(a, kind, b)
    if kind == "parent_of":
        return any(k["parent_id"] == a for k in parents(db, b).values())
    if kind == "spouse_of":
        return bool(db.one("SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", a, b))
    if kind == "sibling_of" and {k["parent_id"] for k in parents(db, a).values()} & {
            k["parent_id"] for k in parents(db, b).values()}:
        return True
    return _kin(db, a, kind, b)


def _kin(db: Database, a: int, kind: str, b: int) -> bool:
    return bool(db.one("SELECT 1 FROM kin WHERE type = ?2 AND ((a_id = ?1 AND b_id = ?3) OR "
                       "(?4 AND a_id = ?3 AND b_id = ?1))", a, kind, b, kind in SYMMETRIC))


def alike(db: Database, rp_ids: Iterable[int]) -> dict[int, list[int]]:
    """People already here who may be the ones named, for each name in a record."""
    registry = Names(db)
    return {i: registry.alike(rp, rp["record_date"]) for i in rp_ids if (rp := db.one(
        "SELECT rp.*, r.record_date FROM record_person rp JOIN reading r ON r.id = rp.reading_id WHERE rp.id = ?", i))}


# Adding them -------------------------------------------------------------------------------


def identify(db: Database, c: Change, rp_id: int, person_id: int) -> None:
    """Remember that a name in a record is this person."""
    for old in db.all("SELECT id FROM record_link WHERE record_person_id = ?", rp_id):
        c.delete("record_link", old["id"])
    c.insert("record_link", record_person_id=rp_id, person_id=person_id)
    look_again(c.conn, person_id)


def relate(db: Database, c: Change, person_id: int, relations: Iterable[tuple[str, int]]) -> None:
    """Tie a person to others, each relationship told from this person's side. You chose them, so they are confirmed."""
    # Parents and children first, so brothers and sisters then share what is known of the parents.
    for kind, other in sorted(relations, key=lambda r: r[0] not in ("parent_of", "child_of")):
        if other == person_id:
            continue
        if not db.one("SELECT 1 FROM person WHERE id = ?", other):
            raise DecisionError("Someone chosen here no longer exists. Open this page again.")
        a, kind, b = _forward(person_id, kind, other)
        if kind == "parent_of":
            _parent(db, c, a, b)
        elif kind == "spouse_of":
            add_couple(db, c, a, b)
        else:
            if kind == "sibling_of":
                _share_parents(db, c, person_id, other)
            if not _kin(db, a, kind, b):
                c.insert("kin", a_id=a, type=kind, b_id=b)
        for x in (a, b):  # someone claimed is now here on your word as well
            if db.value("SELECT status FROM person WHERE id = ?", x) == "provisional":
                c.update("person", x, status="confirmed")


def _parent(db: Database, c: Change, parent: int, child: int) -> None:
    sex = db.value("SELECT sex FROM person WHERE id = ?", parent)
    if not sex:
        raise DecisionError(f"Say whether {_name(db, parent)} is male or female first, so they can be placed as a "
                            "father or a mother.")
    role = "father" if sex == "M" else "mother"
    link = parents(db, child).get(role)
    if link and link["parent_id"] == parent:
        return
    if link:
        raise DecisionError(f"{_name(db, child)} already has {_name(db, link['parent_id'])} as the {role}. Untick "
                            "that relationship, or remove the other link first.")
    if is_ancestor(db, child, parent):
        raise DecisionError(f"{_name(db, parent)} cannot be a parent of {_name(db, child)}, who is their ancestor.")
    link_parent(db, c, child, parent, role, status="confirmed")
    for p in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", child):
        refresh(db, c, p["id"])


def _share_parents(db: Database, c: Change, person_id: int, sibling: int) -> None:
    """Give a person the parents their full brother or sister has. Parents who are only claimed are left alone."""
    ours = parents(db, person_id)
    for role, link in parents(db, sibling).items():
        if link["status"] == "provisional":
            continue
        if role not in ours:
            share_parent(db, c, person_id, link)
        elif ours[role]["parent_id"] != link["parent_id"]:
            raise DecisionError(f"{_name(db, person_id)} and {_name(db, sibling)} have a different {role} in the "
                                "tree. Choose half-brother or half-sister instead.")


def share_parent(db: Database, c: Change, child: int, link: Any) -> None:
    """Give someone a parent their full brother or sister has."""
    if is_ancestor(db, child, link["parent_id"]):
        raise DecisionError(f"{_name(db, link['parent_id'])} cannot be a parent of {_name(db, child)}, who is their "
                            "ancestor.")
    link_parent(db, c, child, link["parent_id"], link["role"], status="confirmed")
    for p in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", child):
        refresh(db, c, p["id"])


def keep_name(c: Change, person_id: int, given: str, surname: str, rp: Any) -> None:
    """Keep the surname the record used, often a married one, when you corrected it."""
    if rp["surname"] and fold(rp["surname"]) != fold(surname):
        c.insert("person_name", person_id=person_id, given=rp["given"] or given, surname=rp["surname"],
                 kind="as recorded")


def relatives(db: Database, person_id: int) -> list[dict[str, Any]]:
    """Brothers and sisters by shared parents, then every other relationship you recorded, told from the other side:
    each says what that person is to this one."""
    found = [{"person_id": r["child_id"], "kin_id": None, "type": "sibling_of" if r["shared"] > 1 else "shares_parent"}
             for r in db.all(
        "SELECT o.child_id, count(*) AS shared FROM parent_link l JOIN parent_link o ON o.parent_id = l.parent_id "
        "AND o.child_id != l.child_id WHERE l.child_id = ? AND l.status != 'provisional' AND "
        "o.status != 'provisional' GROUP BY o.child_id ORDER BY o.child_id", person_id)]
    seen = {x["person_id"]: x for x in found}
    for k in db.all("SELECT * FROM kin WHERE a_id = ?1 OR b_id = ?1 ORDER BY id", person_id):
        other, kind = (k["a_id"], k["type"]) if k["b_id"] == person_id else (k["b_id"], flip(k["type"]))
        if kind in ("sibling_of", "half_sibling_of") and other in seen:
            seen[other] |= {"type": kind, "kin_id": k["id"]}
        else:
            found.append({"person_id": other, "kin_id": k["id"], "type": kind})
    return found


__all__ = ["Names", "alike", "flip", "held", "identified", "identify", "keep_name", "named", "relate", "relatives",
           "share_parent", "ties"]

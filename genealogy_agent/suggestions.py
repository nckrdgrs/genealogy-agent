"""People found in records who are not in the tree yet, offered on the tree page.

Someone is suggested when a record ties them to a person in the tree, as a child, a wife, a brother and so on. Nobody
is added without the user, and a suggestion turned down stays away, whichever record names that person next.
"""

from __future__ import annotations

import json
from typing import Any

from .db import Change, Database
from .matching import birth_years
from .names import fold, full, same_given, same_surname
from .proposals import record_facts
from .relatives import Names, held, identified, relatives, ties
from .tree import known, members, parents

NOBODY = {"unknown", "living", "private", "unnamed", "infant", "baby", "child", "son", "daughter", "wife", "mrs", "mr"}
APART = 3  # years between two births that make them two people


def _usable(rp: Any) -> bool:
    given = fold(rp["given"])
    return bool(given) and given.split()[0] not in NOBODY


def _candidates(db: Database, people: set[int], settled: dict[int, int]) -> dict[int, set[int]]:
    """The readings worth looking at, each with the people the user linked its record to.

    A record the agent fetched may be about a namesake, so it counts only once someone in it is settled or linked. One
    the user brought in is taken to be about the family.
    """
    linked: dict[int, set[int]] = {}
    for r in db.all("SELECT artifact_id, person_id FROM artifact_link"):
        if r["person_id"] in people:
            linked.setdefault(r["artifact_id"], set()).add(r["person_id"])
    sure = {r["reading_id"] for r in db.all("SELECT id, reading_id FROM record_person")
            if settled.get(r["id"]) in people}
    return {r["id"]: linked.get(r["artifact_id"], set()) for r in db.all(
        "SELECT r.id, r.artifact_id, EXISTS (SELECT 1 FROM lead l WHERE l.artifact_id = r.artifact_id) AS fetched "
        "FROM reading r WHERE EXISTS (SELECT 1 FROM record_relation x WHERE x.reading_id = r.id) ORDER BY r.id")
        if r["id"] in sure or r["artifact_id"] in linked or not r["fetched"]}


def _turned_down(db: Database) -> tuple[set[tuple[int, int]], set[int]]:
    """Matches and parents the user has denied: who a name is not, and names not wanted as parents."""
    rows = db.all("SELECT e.child_rp, e.father_rp, e.mother_rp, p.child_id FROM evidence e "
                  "JOIN proposal p ON p.id = e.proposal_id WHERE p.status = 'denied' AND e.sibling = ''")
    return {(r["child_rp"], r["child_id"]) for r in rows}, {
        x for r in rows for x in (r["father_rp"], r["mother_rp"]) if x}


class _Family:
    """What the tree already says about each person's relatives."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.found: dict[tuple[int, str], list[int]] = {}

    def of(self, person_id: int, kind: str) -> list[int]:
        """Those who are already ``kind`` to this person: with parent_of, their parents."""
        if (person_id, kind) not in self.found:
            self.found[person_id, kind] = self._look(person_id, kind)
        return self.found[person_id, kind]

    def _look(self, person_id: int, kind: str) -> list[int]:
        db = self.db
        if kind == "parent_of":
            return [k["parent_id"] for k in parents(db, person_id).values()]
        if kind == "child_of":
            return [r["child_id"] for r in db.all("SELECT child_id FROM parent_link WHERE parent_id = ?", person_id)]
        if kind == "spouse_of":
            return [r["a_id"] if r["b_id"] == person_id else r["b_id"]
                    for r in db.all("SELECT a_id, b_id FROM couple WHERE a_id = ?1 OR b_id = ?1", person_id)]
        same = {"sibling_of", "half_sibling_of", "shares_parent"} if kind in (
            "sibling_of", "half_sibling_of") else {kind}
        return [r["person_id"] for r in relatives(db, person_id) if r["type"] in same]


def _same_person(db: Database, rp: Any, date: str, person_id: int) -> bool:
    """Whether a relative already in the tree is the one named. The surname may differ, as after a marriage."""
    p = db.one("SELECT given, sex FROM person WHERE id = ?", person_id)
    if p is None or not same_given(p["given"], rp["given"]) or (p["sex"] and rp["sex"] and p["sex"] != rp["sex"]):
        return False
    low, high, _ = birth_years(rp, date)
    born = known(db, person_id).birth
    return not (low and high and born[0] and born[1] and max(born[0] - high, low - born[1]) > APART)


def _no_room(db: Database, rp: Any, child: int) -> bool:
    """Whether a child already has the parent this name would be. A disagreement is for Conflicts, not for here."""
    have = parents(db, child)
    return {"M": "father", "F": "mother"}[rp["sex"]] in have if rp["sex"] else len(have) == 2


def _known(db: Database, family: _Family, rp: Any, date: str, alike: list[int], tie: dict[str, Any]) -> bool:
    """Whether the tree already has someone in the place this relationship gives."""
    other, kind = tie["person_id"], tie["type"]
    return (any(held(db, x, kind, other) for x in alike)
            or any(_same_person(db, rp, date, x) for x in family.of(other, kind))
            or (kind == "parent_of" and _no_room(db, rp, other)))


def find(db: Database, base: int | None) -> list[dict[str, Any]]:
    """Who the records name beside the people around ``base``, each with the relationships the records give."""
    people = members(db, base)
    if not people:
        return []
    settled = identified(db)
    not_them, not_parents = _turned_down(db)
    names, family = Names(db), _Family(db)
    passed = {(r["person_id"], r["name"]) for r in db.all("SELECT person_id, name FROM passed_over")}
    found: dict[int, dict[str, Any]] = {}
    placed: dict[tuple[str, int], list[int]] = {}  # the suggestions in each place beside someone
    for reading_id, linked in _candidates(db, people, settled).items():
        reading = db.need("SELECT r.*, a.title, a.kind FROM reading r JOIN artifact a ON a.id = r.artifact_id "
                          "WHERE r.id = ?", reading_id)
        relations = db.all("SELECT * FROM record_relation WHERE reading_id = ? ORDER BY id", reading_id)
        tied = {x for r in relations for x in (r["a_id"], r["b_id"])}
        listed = {p["id"]: p for p in db.all("SELECT * FROM record_person WHERE reading_id = ? ORDER BY id", reading_id)
                  if p["id"] in tied}
        sure = {rp: settled[rp] for rp in listed if rp in settled}
        taken = set(sure.values())
        alike = {i: [x for x in names.alike(p, reading["record_date"]) if x not in taken and (i, x) not in not_them]
                 for i, p in listed.items() if i not in sure}
        # By name alone, someone is only taken for a person here if neither could be anyone else.
        meant = dict(sure)
        for i, those in alike.items():
            those = [x for x in those if x in linked] or those
            if len(those) == 1 and sum(those[0] in others for others in alike.values()) == 1:
                meant[i] = those[0]
        # Someone the record was saved for may be in it under a surname the tree does not know, such as a married one.
        for x in linked - set(meant.values()):
            fits = [i for i, p in listed.items() if i not in meant and (i, x) not in not_them
                    and _same_person(db, p, reading["record_date"], x)]
            if len(fits) == 1:
                meant[fits[0]] = x
        anchors = {rp: x for rp, x in meant.items() if x in people}
        if not anchors:
            continue
        told = ties(relations, list(listed.values()), anchors)
        here: dict[int, dict[str, Any]] = {}
        for i, rp in listed.items():
            if i in sure or i in not_parents or not _usable(rp):
                continue
            mine = [t | {"person_id": anchors[t["rp"]]} for t in told.get(i, []) if anchors[t["rp"]] != meant.get(i)]
            if not mine or any(_known(db, family, rp, reading["record_date"], alike[i], t) for t in mine):
                continue
            # Brothers and sisters follow from the parents, so they are not listed beside them.
            above = {t["person_id"] for t in mine if t["type"] == "child_of"}
            mine = [t for t in mine if t["type"] != "sibling_of"
                    or not above & set(family.of(t["person_id"], "parent_of"))]
            birth = next((date for kind, date, *_ in record_facts(rp, reading) if kind == "birth"), "")
            here[i] = {**dict(rp), "flags": json.loads(rp["flags"]), "birth_date": birth, "person_id": None,
                       "born": birth_years(rp, reading["record_date"])[:2], "alike": alike[i],
                       "names": {fold(full(rp["given"], rp["surname"]))}, "readings": {reading_id},
                       "proposed": [{"type": t["type"], "person_id": t["person_id"], "sure": t["rp"] in sure
                                     or t["person_id"] in linked, "stated": t["stated"], "quote": t["quote"],
                                     "because": t["inferred"]} for t in mine],
                       "records": [{"artifact_id": reading["artifact_id"], "title": reading["title"],
                                    "hearsay": reading["kind"] == "clue"}], "next": []}
        # Those tied only to someone suggested come within reach once that person is added.
        for r in relations:
            for a, b in ((r["a_id"], r["b_id"]), (r["b_id"], r["a_id"])):
                if a in here and b not in here and b not in meant and not told.get(b) and _usable(listed[b]):
                    name = full(listed[b]["given"], listed[b]["surname"])
                    if name not in here[a]["next"]:
                        here[a]["next"].append(name)
        for one in here.values():
            _join(found, placed, one)
    return [{k: v for k, v in x.items() if k not in ("born", "names", "readings", "reading_id")} for x in found.values()
            if not any((t["person_id"], n) in passed for t in x["proposed"] for n in x["names"])]


def _join(found: dict[int, dict[str, Any]], placed: dict[tuple[str, int], list[int]], one: dict[str, Any]) -> None:
    """Add a suggestion, or fold it into the one for the same person from another record."""
    places = [(t["type"], t["person_id"]) for t in one["proposed"]]
    number = next((n for place in places for n in placed.get(place, []) if _same_one(found[n], one)), len(found))
    if number in found:
        x = found[number]
        # The record that says most fills in the form. What the others add to the relationships is kept.
        best, rest = (one, x) if _details(one) > _details(x) else (x, one)
        have = {t["person_id"] for t in best["proposed"]}
        one = best | {"names": x["names"] | one["names"], "readings": x["readings"] | one["readings"],
                      "records": best["records"] + [r for r in rest["records"] if r not in best["records"]],
                      "proposed": best["proposed"] + [t for t in rest["proposed"] if t["person_id"] not in have],
                      "next": list(dict.fromkeys(best["next"] + rest["next"]))}
    found[number] = one
    for place in places:
        if number not in placed.setdefault(place, []):
            placed[place].append(number)


def _same_one(x: dict[str, Any], one: dict[str, Any]) -> bool:
    """Whether two suggestions in the same place are one person. Two names in one record are two people."""
    if one["readings"] & x["readings"] or not same_given(x["given"], one["given"]):
        return False
    if x["sex"] and one["sex"] and x["sex"] != one["sex"]:
        return False
    # A woman may be under her maiden name in one record and her married name in another.
    if "F" not in (x["sex"], one["sex"]) and x["surname"] and one["surname"] and not same_surname(
            x["surname"], one["surname"]):
        return False
    a, b = x["born"], one["born"]
    return not (a[0] and b[0] and max(a[0] - b[1], b[0] - a[1]) > APART)


def _details(x: dict[str, Any]) -> int:
    return sum(bool(x[k]) for k in ("surname", "sex", "birth_date", "birth_place", "death_date", "death_place",
                                    "residence", "occupation"))


def pass_over(c: Change, one: dict[str, Any]) -> None:
    """Remember that the user does not want someone suggested beside these people again."""
    for person_id in {t["person_id"] for t in one["proposed"]}:
        c.insert("passed_over", person_id=person_id, name=fold(full(one["given"], one["surname"])))


__all__ = ["find", "pass_over"]

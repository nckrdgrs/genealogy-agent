"""What must be true if the relationships in the tree are, put to you to accept or reject.

Plain logic, never a model's opinion. Only approved, imported and recorded relationships count as premises, so nothing
is deduced from a claim you have not decided. A conclusion lasts only as long as its premises do.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .db import Change, Database, now
from .names import full
from .proposals import DecisionError
from .reading import SYMMETRIC
from .relatives import flip, share_parent

Key = tuple[int, str, int]
# Accepting one of these fills a gap in the tree. The others say what the tree already implies, so nothing is copied.
FILLS = {"parent_of", "sibling_of"}
NOUNS = {"parent_of": ("father", "mother", "parent"), "sibling_of": ("brother", "sister", "brother or sister"),
         "grandparent_of": ("grandfather", "grandmother", "grandparent"),
         "grandchild_of": ("grandson", "granddaughter", "grandchild"),
         "aunt_uncle_of": ("uncle", "aunt", "aunt or uncle"), "niece_nephew_of": ("nephew", "niece", "niece or nephew"),
         "cousin_of": ("cousin",) * 3, "spouse_of": ("husband", "wife", "husband or wife"),
         "child_of": ("son", "daughter", "child"),
         "parent_in_law": ("father-in-law", "mother-in-law", "parent-in-law"),
         "child_in_law": ("son-in-law", "daughter-in-law", "son-in-law or daughter-in-law"),
         "sibling_in_law": ("brother-in-law", "sister-in-law", "brother-in-law or sister-in-law")}


@dataclass
class Premise:
    text: str
    sides: list[dict[str, Any]] = field(default_factory=list)  # the entries in the tree it rests on


@dataclass
class Conclusion:
    a: int
    type: str
    b: int
    text: str
    premises: list[Premise]

    @property
    def key(self) -> Key:
        return key(self.a, self.type, self.b)

    @property
    def sides(self) -> list[dict[str, Any]]:
        return list({(s["kind"], s["id"]): s for p in self.premises for s in p.sides}.values())


def key(a: int, kind: str, b: int) -> Key:
    """One relationship has one key, whichever side it is told from."""
    return (min(a, b), kind, max(a, b)) if kind in SYMMETRIC else (a, kind, b)


class Family:
    """Everyone and what ties them together, read once so that thousands of relationships can be followed quickly."""

    def __init__(self, db: Database) -> None:
        self.people = {p["id"]: p for p in db.all("SELECT * FROM person")}
        self.parents: dict[int, dict[str, Any]] = defaultdict(dict)
        self.children: dict[int, list[Any]] = defaultdict(list)
        self.kin: dict[int, list[Any]] = defaultdict(list)
        self.couples: dict[int, list[Any]] = defaultdict(list)
        for k in db.all("SELECT * FROM parent_link ORDER BY id"):
            self.parents[k["child_id"]][k["role"]] = k
            self.children[k["parent_id"]].append(k)
        for table, found in (("kin", self.kin), ("couple", self.couples)):
            for r in db.all(f"SELECT * FROM {table} ORDER BY id"):
                found[r["a_id"]].append(r)
                found[r["b_id"]].append(r)

    def name(self, person: int) -> str:
        return full(self.people[person]["given"], self.people[person]["surname"])

    def noun(self, person: int, kind: str) -> str:
        return NOUNS[kind][{"M": 0, "F": 1}.get(self.people[person]["sex"], 2)]

    def says(self, a: int, kind: str, b: int) -> str:
        noun = self.noun(a, kind)
        article = "a" if kind in ("cousin_of", "child_of") else "the"
        return f"{self.name(a)} is {article} {noun} of {self.name(b)}"

    # Ties that are settled --------------------------------------------------------------

    def parents_of(self, person: int) -> list[Any]:
        return [k for k in self.parents.get(person, {}).values() if k["status"] != "provisional"]

    def children_of(self, person: int) -> list[Any]:
        return [k for k in self.children.get(person, []) if k["status"] != "provisional"]

    def children_together(self, a: int, b: int) -> bool:
        return bool({k["child_id"] for k in self.children_of(a)} & {k["child_id"] for k in self.children_of(b)})

    def spouses_of(self, person: int) -> dict[int, Premise]:
        found = {}
        for c in self.couples.get(person, []):
            other = c["b_id"] if c["a_id"] == person else c["a_id"]
            if self.people[other]["status"] != "provisional":
                text = f"{self.name(other)} and {self.name(person)} are a couple"
                found[other] = Premise(text, [{"kind": "couple", "id": c["id"], "text": text}])
        return found

    def link(self, k: Any) -> Premise:
        text = f"{self.name(k['parent_id'])} is the {k['role']} of {self.name(k['child_id'])}"
        return Premise(text, [link_side(self, k)])

    def shared(self, a: int, b: int) -> dict[str, tuple[Any, Any]]:
        """The settled parents two people have in common, by role."""
        ours, theirs = self.parents.get(a, {}), self.parents.get(b, {})
        return {role: (k, theirs[role]) for role, k in ours.items()
                if role in theirs and k["parent_id"] == theirs[role]["parent_id"]
                and "provisional" not in (k["status"], theirs[role]["status"])}

    def siblings_of(self, person: int) -> dict[int, Premise]:
        """Brothers and sisters, half ones included, by shared parents or because they were recorded."""
        found: dict[int, Premise] = {}
        for k in self.parents_of(person):
            for other in (x["child_id"] for x in self.children_of(k["parent_id"])):
                if other != person and other not in found:
                    both = self.shared(person, other)
                    names = " and ".join(self.name(x["parent_id"]) for x, _ in both.values())
                    found[other] = Premise(f"{self.name(other)} and {self.name(person)} are both children of {names}",
                                           [link_side(self, x) for pair in both.values() for x in pair])
        for r in self.kin.get(person, []):
            other = r["b_id"] if r["a_id"] == person else r["a_id"]
            if r["type"] in ("sibling_of", "half_sibling_of") and other not in found:
                found[other] = self.recorded(r)
        return found

    def recorded(self, r: Any) -> Premise:
        words = {"half_sibling_of": "half-brother or half-sister", "step_parent_of": "step-parent",
                 "in_law_of": "in-law", "relative_of": "relative"}
        noun = words.get(r["type"]) or self.noun(r["a_id"], r["type"])
        text = f"{self.name(r['a_id'])} is recorded as {noun} of {self.name(r['b_id'])}"
        return Premise(text, [{"kind": "kin", "id": r["id"], "text": text, "sibling": r["type"] == "sibling_of"}])

    def is_ancestor(self, ancestor: int, person: int) -> bool:
        seen, todo = set(), [person]
        while todo:
            at = todo.pop()
            if at == ancestor:
                return True
            if at not in seen:
                seen.add(at)
                todo += [k["parent_id"] for k in self.parents.get(at, {}).values()]
        return False

    def steps(self, root: int) -> dict[int, int]:
        """How many ties lie between one person and everyone they are connected to."""
        found, todo = {root: 0}, deque([root])
        while todo:
            at = todo.popleft()
            near = [k["parent_id"] for k in self.parents.get(at, {}).values()]
            near += [k["child_id"] for k in self.children.get(at, [])]
            near += [r["b_id"] if r["a_id"] == at else r["a_id"]
                     for r in (*self.kin.get(at, []), *self.couples.get(at, []))]
            for x in near:
                if x not in found:
                    found[x] = found[at] + 1
                    todo.append(x)
        return found

    # Conclusions ------------------------------------------------------------------------

    def about(self, me: int) -> dict[Key, Conclusion]:
        """What the tree implies this person is to others. The closest relationship to each of them is the one given."""
        found: dict[int, Conclusion] = {}
        siblings, spouses = self.siblings_of(me), self.spouses_of(me)
        close = {me, *siblings, *spouses, *(k["parent_id"] for k in self.parents.get(me, {}).values()),
                 *(k["child_id"] for k in self.children.get(me, []))}

        def add(other: int, kind: str, *premises: Premise, noun: str = "") -> None:
            if other in close or other in found:
                return
            a, forward, b = (me, flip(kind), other) if kind in ("grandchild_of", "niece_nephew_of") \
                else (other, kind, me)
            text = self.says(a, noun or forward, b)
            found[other] = Conclusion(a, forward, b, text, list(premises))

        up = self.parents_of(me)
        for k in up:
            for g in self.parents_of(k["parent_id"]):
                add(g["parent_id"], "grandparent_of", self.link(g), self.link(k))
        for k in self.children_of(me):
            for g in self.children_of(k["child_id"]):
                add(g["child_id"], "grandchild_of", self.link(k), self.link(g))
        around = [(k, other, why) for k in up for other, why in self.siblings_of(k["parent_id"]).items()]
        for k, other, why in around:
            add(other, "aunt_uncle_of", why, self.link(k))
        for other, why in siblings.items():
            for k in self.children_of(other):
                add(k["child_id"], "niece_nephew_of", why, self.link(k))
        for k, other, why in around:
            for c in self.children_of(other):
                add(c["child_id"], "cousin_of", why, self.link(k), self.link(c))
        for other, why in siblings.items():
            for spouse, wed in self.spouses_of(other).items():
                add(spouse, "in_law_of", wed, why, noun="sibling_in_law")
        for k in self.children_of(me):
            for spouse, wed in self.spouses_of(k["child_id"]).items():
                add(spouse, "in_law_of", wed, self.link(k), noun="child_in_law")
        for spouse, wed in spouses.items():
            for k in self.parents_of(spouse):
                add(k["parent_id"], "in_law_of", self.link(k), wed, noun="parent_in_law")
            for other, why in self.siblings_of(spouse).items():
                add(other, "in_law_of", why, wed, noun="sibling_in_law")
        return {c.key: c for c in found.values()}

    def gaps(self, me: int) -> dict[Key, Conclusion]:
        """What a recorded full brother or sister adds: their parents, and their own brothers and sisters."""
        found: dict[Key, Conclusion] = {}

        def full_siblings(person: int) -> list[tuple[int, Any]]:
            return [(r["b_id"] if r["a_id"] == person else r["a_id"], r) for r in self.kin.get(person, [])
                    if r["type"] == "sibling_of"]

        near = self.siblings_of(me)
        for other, r in full_siblings(me):
            for k in self.parents_of(other):
                parent = k["parent_id"]
                if k["role"] not in self.parents.get(me, {}) and not self.is_ancestor(me, parent):
                    text = f"{self.name(parent)} is the {k['role']} of {self.name(me)}"
                    c = Conclusion(parent, "parent_of", me, text, [self.recorded(r), self.link(k)])
                    found.setdefault(c.key, c)
            for third, r2 in full_siblings(other):
                if third != me and third not in near:
                    a, b = sorted((me, third))
                    c = Conclusion(a, "sibling_of", b, self.says(a, "sibling_of", b),
                                   [self.recorded(r), self.recorded(r2)])
                    found.setdefault(c.key, c)
        return found

    def concluded(self, a: int, kind: str, b: int) -> Conclusion | None:
        """This conclusion, if the tree still leads to it."""
        if a not in self.people or b not in self.people:
            return None
        wanted = key(a, kind, b)
        return (self.gaps(a) | self.gaps(b)).get(wanted) if kind in FILLS else self.about(a).get(wanted)

    def already_recorded(self, c: Conclusion) -> bool:
        return any(key(r["a_id"], r["type"], r["b_id"]) == c.key for r in self.kin.get(c.a, []))


def link_side(family: Family, k: Any) -> dict[str, Any]:
    claimed = k["status"] == "provisional"
    return {"kind": "link", "id": k["id"], "claimed": claimed, "case": k["child_id"] if claimed else None,
            "text": f"{family.name(k['parent_id'])} is the {k['role']} of {family.name(k['child_id'])}"}


def decisions(db: Database) -> dict[Key, Any]:
    return {(r["a_id"], r["type"], r["b_id"]): r for r in db.all("SELECT * FROM deduction ORDER BY id")}


def waiting(db: Database, family: Family, focus: Iterable[int], everyone: Iterable[int]) -> list[Conclusion]:
    """Conclusions nobody has decided: gaps anywhere in the tree first, then what the people in focus are to others."""
    decided = decisions(db)
    found: dict[Key, Conclusion] = {}
    for person in sorted(everyone):
        for k, c in family.gaps(person).items():
            # An accepted one that is a gap again was removed from the tree since, so it is asked again.
            if k not in decided or decided[k]["status"] == "accepted":
                found.setdefault(k, c)
    for person in focus:
        for k, c in family.about(person).items():
            if k not in decided and k not in found and not family.already_recorded(c):
                found[k] = c
    return list(found.values())


def decide(db: Database, a: int, kind: str, b: int, accept: bool) -> Conclusion:
    """Accept or reject a conclusion. A rejected one means a premise is wrong, so it becomes a conflict."""
    with db.tx():
        c = Family(db).concluded(a, kind, b)
        if c is None:
            raise DecisionError("The tree no longer leads to this conclusion. Open this page again.")
        message = f"{'Accepted' if accept else 'Rejected'} that {c.text}"
        with db.change("you", "deduction", message, person_id=c.b) as change:
            enter(db, change, c, accept)
    return c


def enter(db: Database, c: Change, x: Conclusion, accept: bool) -> None:
    """Write a decision down, and fill the gap in the tree if an accepted conclusion was one."""
    a, kind, b = x.key
    values = {"text": x.text, "premises": json.dumps([p.text for p in x.premises]),
              "status": "accepted" if accept else "rejected", "decided_at": now()}
    old = db.one("SELECT id FROM deduction WHERE a_id = ? AND type = ? AND b_id = ?", a, kind, b)
    if old:
        c.update("deduction", old["id"], **values)
    else:
        c.insert("deduction", a_id=a, type=kind, b_id=b, **values)
    if accept and kind == "parent_of":
        side = next(s for s in x.sides if s["kind"] == "link")
        share_parent(db, c, b, db.one("SELECT * FROM parent_link WHERE id = ?", side["id"]))
    elif accept and kind == "sibling_of":
        c.insert("kin", a_id=a, type=kind, b_id=b)


def take_back(db: Database, deduction_id: int) -> None:
    """Forget a decision, so the conclusion is asked again."""
    with db.tx():
        d = db.one("SELECT * FROM deduction WHERE id = ?", deduction_id)
        if d is None:
            raise DecisionError("This decision no longer exists.")
        if d["status"] == "accepted" and d["type"] in FILLS:
            raise DecisionError("Accepting this changed the tree. Undo it in History instead.")
        with db.change("you", "deduction", f"Took back the decision on: {d['text']}", person_id=d["b_id"]) as c:
            c.delete("deduction", deduction_id)


def accepted(db: Database, person: int) -> list[dict[str, Any]]:
    """Relatives you accepted by deduction, while the tree still leads to them. Each says what they are to this one."""
    rows = db.all("SELECT * FROM deduction WHERE status = 'accepted' AND type NOT IN ('parent_of', 'sibling_of') "
                  "AND (a_id = ?1 OR b_id = ?1) ORDER BY id", person)
    if not rows:
        return []
    holds = Family(db).about(person)
    return [{"person_id": r["a_id"] if r["b_id"] == person else r["b_id"], "kin_id": None, "deduced": True,
             "type": r["type"] if r["b_id"] == person else flip(r["type"])}
            for r in rows if (r["a_id"], r["type"], r["b_id"]) in holds]

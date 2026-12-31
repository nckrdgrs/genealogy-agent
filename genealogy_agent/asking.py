"""The one question worth asking the family now: whose answer would do most for the cases that are open."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .db import Database
from .tree import Slot, known, maybe_living, off_limits, parents, sought

DIED, BIRTH, MAIDEN = "died", "birth", "maiden"


@dataclass(frozen=True)
class Asking:
    person_id: int
    kind: str
    text: str
    why: str
    score: float

    @property
    def key(self) -> str:
        return f"{self.person_id}:{self.kind}"


def _of(db: Database, slot: Slot, check: bool) -> Iterable[Asking]:
    """What the family may know about someone whose parents are sought. The closer the person, the likelier it is."""
    pid: int = slot.person_id  # type: ignore[assignment]
    links = parents(db, pid)
    if not sought(db, pid, check) or len(links) == 2 and all(k["strength"] == "proven" for k in links.values()):
        return
    person, row = known(db, pid), db.need("SELECT * FROM person WHERE id = ?", pid)
    name, near = person.name or "this person", 1 / (1 + slot.generation)
    if off_limits(db, pid) and row["living"] == "unknown":
        # Nothing at all is searched for until this is known.
        yield Asking(pid, DIED, f"Has {name} died?", f"Nobody who may be living is searched for, so the parents of "
                     f"{name} wait for this.", 4 + near)
        return
    if row["living"] == "yes":
        return
    if maybe_living(db, pid):
        yield Asking(pid, DIED, f"Has {name} died?", "You allowed research on them. Until this is known, that includes "
                     "graves, obituaries and death records, which nobody living has.", 3.5 + near)
    missing = [what for what, known_ in (("when", person.birth != (None, None)), ("where", bool(person.places)))
               if not known_]
    if missing:
        yield Asking(pid, BIRTH, f"Do you know {' or '.join(missing)} {name} was born?",
                     "Even a rough answer narrows the searches and tells people of the same name apart.",
                     len(missing) + near)
    from_father = "father" in links and db.value(
        "SELECT surname FROM person WHERE id = ?", links["father"]["parent_id"])
    if person.sex == "F" and not row["surname"] and not from_father:
        yield Asking(pid, MAIDEN, f"What was the maiden name of {name}?",
                     "Her parents had this name, so it is the best way to find them.", 2.5 + near)


def choose(db: Database, slots: Iterable[Slot], check: bool = False) -> Asking | None:
    """The best question not yet asked, or nothing."""
    skipped = set(db.get("asked", []))
    found = [x for slot in slots if slot.person_id for x in _of(db, slot, check) if x.key not in skipped]
    return max(found, key=lambda x: x.score, default=None)


def skip(db: Database, key: str) -> None:
    """Do not ask this again: the user does not know."""
    db.set("asked", sorted({*db.get("asked", []), key}))


def shown(asking: Asking | None) -> dict[str, Any] | None:
    return {"person_id": asking.person_id, "kind": asking.kind, "key": asking.key, "text": asking.text,
            "why": asking.why} if asking else None

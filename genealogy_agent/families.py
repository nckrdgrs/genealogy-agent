"""Adoptive, foster, step and other further parents, and which of someone's parents the research follows.

Everyone has at most one father and one mother whose line is researched, in ``parent_link``. Any others stand beside
them in ``other_parent``: they are part of the tree and of a family file, but nothing is searched for through them.
"""

from __future__ import annotations

from typing import Any

from .db import Change, Database
from .proposals import DecisionError
from .tree import is_ancestor, link_parent, parents

KINDS = {"": "parent", "adoptive": "adoptive parent", "foster": "foster parent", "step": "step-parent",
         "other": "other parent"}


def word(kind: str, role: str) -> str:
    """What someone is called, such as adoptive mother or stepfather."""
    return {"": role, "step": f"step{role}", "other": f"other {role}"}.get(kind, f"{kind} {role}")


def others(db: Database, child_id: int) -> list[Any]:
    return db.all("SELECT * FROM other_parent WHERE child_id = ? ORDER BY kind, role, id", child_id)


def add(db: Database, c: Change, child_id: int, parent_id: int, role: str, kind: str,
        status: str = "confirmed") -> int:
    if child_id == parent_id:
        raise DecisionError("Nobody can be their own parent.")
    if any(k["parent_id"] == parent_id for k in (*parents(db, child_id).values(), *others(db, child_id))):
        raise DecisionError("They are already a parent here.")
    if is_ancestor(db, child_id, parent_id):
        raise DecisionError("That would make someone their own ancestor.")
    return c.insert("other_parent", child_id=child_id, parent_id=parent_id, role=role, kind=kind, status=status)


def _together(db: Database, chosen: Any) -> list[Any]:
    """The parent chosen, with the one of the other role who belongs beside them, if that is clear."""
    beside = [k for k in others(db, chosen["child_id"]) if k["kind"] == chosen["kind"] and k["role"] != chosen["role"]]
    pairs = [k for k in beside if db.one(
        "SELECT 1 FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", k["parent_id"],
        chosen["parent_id"])]
    found = pairs or beside
    return [chosen, *found[:1]] if len(found) == 1 else [chosen]


def follow(db: Database, c: Change, other_id: int) -> list[Any]:
    """Research the line of these parents instead. The ones followed until now take their place beside them."""
    chosen = db.one("SELECT * FROM other_parent WHERE id = ?", other_id)
    if chosen is None:
        raise DecisionError("This has changed. Open the page again.")
    child, coming, going = chosen["child_id"], _together(db, chosen), parents(db, chosen["child_id"])
    if any(k["status"] == "provisional" for k in going.values()):
        raise DecisionError("The agent suggests a parent here. Approve or reject that first.")
    for k in coming:
        if is_ancestor(db, child, k["parent_id"]):
            raise DecisionError("That would make someone their own ancestor.")
        c.delete("other_parent", k["id"])
    for k in going.values():
        c.delete("parent_link", k["id"])
        c.insert("other_parent", **{x: k[x] for x in ("child_id", "parent_id", "role", "kind", "status", "strength",
                                                      "proposal_id")})
    for k in coming:
        link = link_parent(db, c, child, k["parent_id"], k["role"], status=k["status"], strength=k["strength"],
                           proposal_id=k["proposal_id"])
        c.update("parent_link", link, kind=k["kind"])
    return coming

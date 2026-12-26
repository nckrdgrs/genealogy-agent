"""How the judge's rulings compare with what you decided, so that a judge often overruled gets less trust."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .db import Database

LAST = 10  # justified claims looked at to tell whether a judge is shaky
WRONG = 3  # of those, denied by you

AGREED, TOO_EASY, TOO_STRICT, OPEN = "agreed", "too easy", "too strict", "left to you"


@dataclass
class Decision:
    """One claim you decided, and the ruling that stood at the time."""

    judge: str
    verdict: str
    approved: bool
    record_types: list[str] = field(default_factory=list)

    @property
    def outcome(self) -> str:
        if self.verdict == "insufficient":
            return OPEN  # the judge took no side
        if self.approved == (self.verdict == "justified"):
            return AGREED
        return TOO_STRICT if self.approved else TOO_EASY


def decisions(db: Database) -> list[Decision]:
    """Every claim you decided after a ruling, latest first."""
    types: dict[int, list[str]] = {}
    for r in db.all("SELECT DISTINCT e.proposal_id, r.record_type FROM evidence e JOIN reading r ON r.id = "
                    "e.reading_id JOIN artifact a ON a.id = r.artifact_id WHERE a.kind != 'clue' "
                    "ORDER BY r.record_type"):
        types.setdefault(r["proposal_id"], []).append(r["record_type"])
    return [Decision(r["judge"], r["verdict"], r["status"] == "approved", types.get(r["id"], [])) for r in db.all(
        "SELECT p.id, p.status, r.judge, r.verdict FROM proposal p JOIN ruling r ON r.id = (SELECT max(id) FROM ruling "
        "WHERE proposal_id = p.id AND created_at <= p.decided_at) WHERE p.status IN ('approved', 'denied') "
        "ORDER BY p.decided_at DESC, p.id DESC")]


def _count(found: Iterable[Decision]) -> dict[str, int]:
    outcomes = [d.outcome for d in found]
    return {"decided": len(outcomes), "agreed": outcomes.count(AGREED), "too_easy": outcomes.count(TOO_EASY),
            "too_strict": outcomes.count(TOO_STRICT), "open": outcomes.count(OPEN)}


def summary(db: Database) -> dict[str, Any]:
    found = decisions(db)
    judges = dict.fromkeys(d.judge for d in found)
    kinds = sorted({t for d in found for t in d.record_types})
    return {"judges": [{"name": j, "shaky": shaky(db, j, found=found), **_count(d for d in found if d.judge == j)}
                       for j in judges],
            "records": [{"name": t, **_count(d for d in found if t in d.record_types)} for t in kinds]}


def shaky(db: Database, judge: str, record_types: Iterable[str] = (), *, found: list[Decision] | None = None) -> bool:
    """Whether you denied several of the claims this judge last justified, on such records if any are given."""
    wanted = set(record_types)
    justified = [d for d in (decisions(db) if found is None else found) if d.judge == judge
                 and d.verdict == "justified" and (not wanted or wanted & set(d.record_types))][:LAST]
    return sum(not d.approved for d in justified) >= WRONG

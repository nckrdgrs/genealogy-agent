"""The weekly summary: what was proven, what is stuck, what it cost and what waits for you. Plain code writes it."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import proposals, tree
from .db import Database, now
from .names import full

log = logging.getLogger(__name__)

MOST = 8  # names listed under each heading


def _week(clock: datetime, timezone: str) -> tuple[datetime, datetime]:
    """The last full week, Monday to Monday, where the user is."""
    local = clock.astimezone(ZoneInfo(timezone))
    end = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return end - timedelta(days=7), end


def make(db: Database, clock: datetime, timezone: str, check: bool = False) -> bool:
    """Write the summary of last week, once. A week in which nothing happened gets none."""
    start, end = _week(clock, timezone)
    week = f"{start:%Y-%m-%d}"
    if db.get("digest_week") == week:
        return False
    span = tuple(x.astimezone(UTC).isoformat(timespec="seconds") for x in (start, end))
    done = {r["kind"]: r["n"] for r in db.all(
        "SELECT kind, count(*) AS n FROM event WHERE undone = 0 AND at >= ? AND at < ? GROUP BY kind", *span)}
    if done:
        with db.tx() as conn:
            conn.execute("INSERT OR REPLACE INTO digest VALUES (?,?,?)",
                         (week, json.dumps(_facts(db, span, done, check), ensure_ascii=False), now()))
    log.info("Summed up the week of %s%s", week, "" if done else ", in which nothing was done")
    db.set("digest_week", week)
    return bool(done)


def _facts(db: Database, span: tuple[str, ...], done: dict[str, int], check: bool) -> dict[str, Any]:
    here = tree.members(db, tree.root_id(db))
    claims = db.all(
        "SELECT p.*, c.given, c.surname FROM proposal p JOIN person c ON c.id = p.child_id WHERE p.status IN "
        "('pending', 'approved') AND EXISTS (SELECT 1 FROM ruling r WHERE r.proposal_id = p.id AND r.verdict = "
        "'justified' AND r.created_at >= ? AND r.created_at < ?) ORDER BY p.id", *span)
    proven = [{"person_id": p["child_id"], "claim": p["id"], "name": full(p["given"], p["surname"]),
               "parents": " and ".join(x for x in (full(p["father_given"], p["father_surname"]),
                                                   full(p["mother_given"], p["mother_surname"])) if x)}
              for p in claims]
    stuck = [{"person_id": r["person_id"], "name": full(r["given"], r["surname"]), "why": r["reason"]} for r in db.all(
        "SELECT r.*, p.given, p.surname FROM research r JOIN person p ON p.id = r.person_id "
        "WHERE r.state = 'unresolved' ORDER BY r.worked_at DESC") if r["person_id"] in here]
    spent = db.need("SELECT count(*) AS n, coalesce(sum(cost), 0) AS cost FROM usage WHERE at >= ? AND at < ?", *span)
    waiting = {
        "claims": len(proposals.undecided(db, here, check)),
        "searches": sum(r["person_id"] in here for r in db.all(
            "SELECT person_id FROM request WHERE status = 'open'"))}
    return {"proven": proven[:MOST], "proven_count": len(proven), "stuck": stuck[:MOST], "stuck_count": len(stuck),
            "requests": spent["n"], "dollars": round(spent["cost"], 2), "waiting": waiting,
            "done": {x: done.get(k, 0) for x, k in (("searches", "search"), ("records", "artifact"),
                                                    ("readings", "reading"), ("rulings", "ruling"),
                                                    ("ruled_out", "different"), ("approved", "approve"))}}


def recent(db: Database, most: int = 12) -> list[dict[str, Any]]:
    """The summaries, latest first."""
    return [{"week": r["week"], **json.loads(r["data"])} for r in db.all(
        "SELECT * FROM digest ORDER BY week DESC LIMIT ?", most)]

"""Doubts about parents you approved, when later evidence speaks against them.

Your approval is never changed by the app. It tells you what has come to light and asks whether to keep the conclusion
or open the case again.
"""

from __future__ import annotations

import json
from typing import Any

from . import court
from .db import Change, Database, now
from .names import full
from .proposals import (
    DecisionError,
    claim_rows,
    claim_strength,
    named,
    other_claims,
    own_record,
    refresh,
    standing_ruling,
)


def _before(db: Database, table: str, row_id: int, key: str, value: str) -> dict[str, Any] | None:
    """A row as it was before it last got this value, or None when that was not written down."""
    for r in db.all("SELECT event_id, before, after FROM change WHERE tbl = ? AND row_id = ? AND before NOT NULL "
                    "AND after NOT NULL ORDER BY id DESC", table, row_id):
        before, after = json.loads(r["before"]), json.loads(r["after"])
        if after.get(key) == value != before.get(key):
            return {"event": r["event_id"], "before": before, "after": after}
    return None


def reasons(db: Database, p: Any) -> tuple[list[str], str]:
    """What speaks against an approved claim since it was approved, and a mark of what that rests on."""
    found, mark = [], []
    rows = claim_rows(db, p["id"])
    for rival in other_claims(db, p, rows):
        theirs = claim_rows(db, rival["id"])
        ruling = standing_ruling(db, rival, theirs) if rival["status"] == "pending" else None
        # The tree itself counts against a rival, so its strength is taken from its records and the judge alone.
        if ruling and own_record(theirs) and court.capped(claim_strength(theirs), ruling["verdict"]) != "possible":
            titles = " and ".join(dict.fromkeys(r["title"] for r in theirs if not r["sibling"]))
            found.append(f"{titles} names {named(rival)} as the parents. The agent’s answer on them is "
                         f"“{court.PLAIN[ruling['verdict']]}”.")
            mark.append(["rival", rival["id"], [r["id"] for r in theirs]])
    approved = _before(db, "proposal", p["id"], "status", "approved")
    if approved and approved["after"]["strength"] != "possible" and claim_strength(rows) == "possible":
        found.append(court.lacking(rows) if any(r["level"] == "weak" for r in rows) else
                     "The records you approved this on no longer prove it, because they were corrected or withdrawn."
                     if rows else "No record speaks for this any more. Those it rested on were corrected or withdrawn.")
        mark.append(["weak", [r["id"] for r in rows]])
    ruling = db.one("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1", p["id"])
    made = db.value("SELECT event_id FROM change WHERE tbl = 'ruling' AND row_id = ? AND before IS NULL",
                    ruling["id"]) if ruling else None
    if ruling and approved and made and ruling["verdict"] == "not justified" and made > approved["event"]:
        found.append(f"On a second look the agent found it not supported: {ruling['justification'][:400]}")
        mark.append(["ruling", ruling["id"]])
    return found, json.dumps(mark)


def look(db: Database) -> bool:
    """Raise a doubt wherever something new speaks against an approved claim, and drop those that no longer hold."""
    changed = False
    for p in db.all("SELECT * FROM proposal WHERE status = 'approved' ORDER BY id"):
        found, mark = reasons(db, p)
        last = db.one("SELECT * FROM doubt WHERE proposal_id = ? ORDER BY id DESC LIMIT 1", p["id"])
        if last and last["status"] == "open" and last["mark"] != mark:
            with db.tx() as conn:
                conn.execute("DELETE FROM doubt WHERE id = ?", (last["id"],))
            changed, last = True, None  # raised again below if anything is left of it
        if found and not (last and last["mark"] == mark and last["status"] != "reopened"):
            child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
            with db.change("agent", "doubt", f"New evidence speaks against {named(p)} as the parents of "
                           f"{full(child['given'], child['surname'])}, which you approved", person_id=p["child_id"],
                           proposal_id=p["id"]) as c:
                c.conn.execute("INSERT INTO doubt (proposal_id, mark, reasons, status, created_at) VALUES "
                               "(?, ?, ?, 'open', ?)", (p["id"], mark, json.dumps(found, ensure_ascii=False), now()))
            changed = True
    return changed


def standing(db: Database, proposal_id: int) -> dict[str, Any] | None:
    """The doubt waiting for an answer, if any."""
    row = db.one("SELECT d.* FROM doubt d JOIN proposal p ON p.id = d.proposal_id WHERE d.proposal_id = ? "
                 "AND d.status = 'open' AND p.status = 'approved'", proposal_id)
    return {**dict(row), "reasons": json.loads(row["reasons"])} if row else None


def waiting(db: Database) -> list[int]:
    """The people whose approved parents are in doubt."""
    return [r[0] for r in db.all("SELECT p.child_id FROM doubt d JOIN proposal p ON p.id = d.proposal_id "
                                 "WHERE d.status = 'open' AND p.status = 'approved' ORDER BY d.id")]


def _asked(db: Database, proposal_id: int) -> tuple[Any, str]:
    if standing(db, proposal_id) is None:
        raise DecisionError("Nothing new speaks against this any more. Open this page again.")
    p = db.need("SELECT * FROM proposal WHERE id = ?", proposal_id)
    child = db.need("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
    return p, f"{named(p)} as the parents of {full(child['given'], child['surname'])}"


def _close(c: Change, proposal_id: int, status: str) -> None:
    c.conn.execute("UPDATE doubt SET status = ?, closed_at = ? WHERE proposal_id = ? AND status = 'open'",
                   (status, now(), proposal_id))


def keep(db: Database, proposal_id: int) -> None:
    """Stand by an approval. The same evidence is not brought up again."""
    with db.tx():
        p, what = _asked(db, proposal_id)
        with db.change("you", "keep", f"Kept {what}, knowing what speaks against it", person_id=p["child_id"],
                       proposal_id=proposal_id) as c:
            _close(c, proposal_id, "kept")


def reopen(db: Database, proposal_id: int) -> None:
    """Take back an approval, so that the judge hears the claim again and you decide anew. Nobody is removed."""
    with db.tx():
        p, what = _asked(db, proposal_id)
        with db.change("you", "reopen", f"Opened the question again on {what}", person_id=p["child_id"],
                       proposal_id=proposal_id) as c:
            for link in db.all("SELECT * FROM parent_link WHERE proposal_id = ? AND status = 'confirmed'", proposal_id):
                was = _before(db, "parent_link", link["id"], "status", "confirmed")
                c.update("parent_link", link["id"], status=was["before"]["status"] if was else "provisional")
                parent = _before(db, "person", link["parent_id"], "status", "confirmed")
                # Someone other parts of the tree rest on stays confirmed, so that they cannot be taken out with this.
                if parent and not db.one(
                    "SELECT 1 FROM parent_link WHERE (child_id = ?1 AND status != 'provisional') "
                    "OR (parent_id = ?1 AND id != ?2 AND status != 'provisional')", link["parent_id"], link["id"]
                ):
                    c.update("person", link["parent_id"], status=parent["before"]["status"])
            for fact in db.all("SELECT id FROM fact WHERE proposal_id = ? AND status = 'confirmed'", proposal_id):
                if _before(db, "fact", fact["id"], "status", "confirmed"):
                    c.update("fact", fact["id"], status="provisional")
            c.update("proposal", proposal_id, status="pending", decided_at=None)
            _close(c, proposal_id, "reopened")
            for claim in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending' ORDER BY id",
                                p["child_id"]):
                refresh(db, c, claim["id"])

"""Home, the agent's work, its results, and the history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import asking, corrections, costs, digest, proposals, reopen, scorecard, track, tree
from ..addresses import PersonQuery
from ..db import UNDOABLE
from ..forms import Paused, SkipIn
from ..names import full
from . import Context


def network_share(path: Path) -> bool:
    """Whether a folder is on a network share, where SQLite is unreliable."""
    try:
        mounts = [line.split() for line in Path("/proc/mounts").read_text().splitlines()]
    except OSError:
        return False
    target = str(path.resolve())
    best = max((m for m in mounts if target == m[1] or target.startswith(m[1].rstrip("/") + "/")),
               key=lambda m: len(m[1]), default=None)
    return best is not None and best[2] in {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "fuse.sshfs"}


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, review, s = ctx.db, ctx.review, ctx.s
    person_name, public_id, shown_tree = ctx.person_name, ctx.public_id, ctx.shown_tree

    # Home -------------------------------------------------------------------------------

    def pedigree(generations: int) -> list[dict[str, Any]]:
        """Every place in the starting person's ancestry, for the chart on the home page."""
        known = {p["id"]: p for p in db.all("SELECT id, uid, given, surname FROM person")}
        found = tree.slots(db, generations, check=s.settings.get().check_known)
        return [{"number": x.number, "state": x.state, "claimed": x.person_id is not None and x.unconfirmed > 0,
                 "name": full(p["given"], p["surname"]) if (p := known.get(x.person_id)) else "",
                 "personId": p["uid"] if p else "", "child_id": x.child_id} for x in found]

    def waiting_counts(here: set[int]) -> dict[str, int]:
        """How much waits for the user, by kind. The menu shows these numbers."""
        return {
            "claims": len(claims := proposals.undecided(db, here, s.settings.get().check_known)),
            # With a claim open, the case is counted above already.
            "doubts": len({x for x in reopen.waiting(db) if x in here} - {p["child_id"] for p in claims}),
            "answers": sum(len(q.answers) for asked in s.agent.questions().values() for q in asked
                           if q.status == "decide"),
            "readings": db.value("SELECT count(*) FROM reading r JOIN artifact d ON d.id = r.artifact_id "
                                 "WHERE r.checked = 0 AND d.kind = 'record'"),
            "requests": sum(r["person_id"] in here for r in db.all(
                "SELECT person_id FROM request WHERE status = 'open'")),
            "leads": sum(r["person_id"] in here for r in db.all(
                "SELECT person_id FROM lead WHERE status = 'open'")),
            "conflicts": len(found := review.conflicts()), "deductions": len(review.deductions()),
            # Parents in question are also a question, so together they are one thing to do.
            "twice": sum(bool(x.case and not x.pick) for x in found),
            "failed": db.value("SELECT count(*) FROM artifact WHERE status = 'failed'")}

    @router.get("/api/home")
    def home() -> dict[str, Any]:
        config = s.settings.get()
        found = [x for x in tree.slots(db, config.generations, check=config.check_known) if x.number > 1]
        week = (datetime.now(UTC) - timedelta(days=7)).isoformat(timespec="seconds")
        counts = {r["kind"]: r["n"] for r in db.all(
            "SELECT kind, count(*) AS n FROM event WHERE at > ? GROUP BY kind", week)}
        here = tree.members(db, tree.root_id(db))
        warnings = list(s.registry.errors) + s.settings.env.errors
        warnings += [f"{s.settings.env.fixed['source:' + x]} in .env names a source that does not exist: {x}."
                     for x in s.settings.env.sources if x not in s.registry.connectors]
        for x in sorted(s.settings.env.overrides):
            if x not in s.registry.connectors:
                warnings.append(f"SOURCES_OVERRIDE in .env names a source that does not exist: {x}.")
            elif not s.registry.connectors[x].bars:
                warnings.append(f"SOURCES_OVERRIDE in .env names a source with no usage rules to override: {x}.")
        if s.settings.error:
            warnings.append(s.settings.error)
        if network_share(s.data):
            warnings.append("Your data folder is on a network share. The database is unreliable there, so move it "
                            "to a local disk.")
        if problem := db.get("backup_problem", ""):
            warnings.append(problem)
        if stuck := sum(x.state in ("problem", "stuck") for x in s.inbox.files):
            warnings.append(f"{stuck} {'item' if stuck == 1 else 'items'} in the inbox could not be moved into the "
                            "app. The Records page says why.")
        if not config.reading_endpoint:
            warnings.append("No model is set to read records, so new ones wait. Choose one in Settings.")
        if untested := scorecard.warning(db, config, s.judge_test):
            warnings.append(untested)
        return {
            "tree": shown_tree(tree.active(db)),
            "activity": {**s.agent.activity, "person": person_name(s.agent.activity["person_id"])},
            "paused": db.get("paused", False), "blockers": list(s.agent.blockers.values()), "warnings": warnings,
            "alarms": s.agent.alarms(), "digest": next(iter(digest.recent(db, 1)), None),
            "slots": {k: sum(x.state == k for x in found) for k in ("settled", "open", "missing")},
            "total": len(found), "chart": pedigree(config.generations),
            "waiting": waiting_counts(here),
            "queue": db.value("SELECT count(*) FROM artifact WHERE status = 'new'"),
            "week": {"searches": counts.get("search", 0), "records": counts.get("artifact", 0),
                     "readings": counts.get("reading", 0), "claims": counts.get("proposal", 0),
                     "rulings": counts.get("ruling", 0),
                     "ruled_out": counts.get("different", 0), "approved": counts.get("approve", 0)},
            "lines": [{"person_id": r["person_id"], "name": full(r["given"], r["surname"]), "state": r["state"],
                       "reason": r["reason"]} for r in db.all(
                "SELECT r.*, p.given, p.surname FROM research r JOIN person p ON p.id = r.person_id "
                "ORDER BY r.worked_at DESC") if r["person_id"] in here],
            "recent": trail_rows("SELECT * FROM event ORDER BY id DESC LIMIT 8"),
            "spent": s.model.spent(), "limit": config.monthly_limit}

    @router.get("/api/counts")
    def counts() -> dict[str, Any]:
        """Only what the menu shows, which every open page asks for again and again."""
        return {"waiting": waiting_counts(tree.members(db, tree.root_id(db)))}

    @router.post("/api/agent")
    def pause(body: Paused) -> dict[str, bool]:
        db.set("paused", body.paused)
        db.log("you", "agent", "Paused the research" if body.paused else "Resumed the research")
        s.agent.wake()
        return {"paused": body.paused}

    @router.post("/api/agent/retry")
    def retry_everything() -> dict[str, bool]:
        """Try all the work that was set aside after failing."""
        s.agent.retry_model()
        db.log("you", "settings", "Asked for failed work to be tried again now")
        return {"ok": True}

    @router.get("/api/actions")
    def actions(status: Literal["", "running", "failed", "success"] = "", phase: str = "",
                person_id: PersonQuery = None, q: str = Query("", max_length=200), before: int = 0,
                limit: int = Query(60, ge=1, le=200)) -> dict[str, Any]:
        page = s.actions.page(status=status, phase=phase, person_id=person_id or 0, text=q, before=before, limit=limit)
        return {**page, "activity": s.agent.activity["text"], "paused": db.get("paused", False),
                "blockers": list(s.agent.blockers.values())}

    @router.get("/api/actions/choices")
    def action_choices() -> dict[str, Any]:
        return s.actions.choices()

    @router.get("/api/action/{aid}/exchange")
    def exchange(aid: int) -> dict[str, Any]:
        """What one request sent to a model, and the answer, word for word."""
        found = s.actions.exchange(aid)
        if found is None:
            raise HTTPException(404, "The text of this request is no longer kept.")
        return found

    @router.get("/api/queue")
    def queue(person_id: PersonQuery = None, q: str = Query("", max_length=200),
              limit: int = Query(5, ge=1, le=1000)) -> dict[str, Any]:
        """The searches and leads the agent has yet to run, soonest first."""
        words = q.strip().casefold()
        jobs = [x for x in s.agent.queue() if (not person_id or x["person_id"] == person_id)
                and words in x["label"].casefold()]
        return {"jobs": jobs[:limit], "total": len(jobs), "held": s.agent.held_back() if jobs else ""}

    @router.get("/api/underway")
    def underway() -> dict[str, Any]:
        """What the agent has in hand in the active tree: what it does now, what comes next, and what holds it up."""
        here, jobs = tree.members(db, tree.root_id(db)), s.agent.queue()
        return {"activity": s.agent.activity["text"], "paused": db.get("paused", False),
                "blockers": list(s.agent.blockers.values()), "held": s.agent.held_back() if jobs else "",
                "jobs": [{**x, "personId": public_id(x["person_id"])} for x in jobs[:8]], "searches": len(jobs),
                "unread": db.value("SELECT count(*) FROM artifact WHERE status = 'new'"),
                "pages": sum(r["person_id"] in here for r in db.all(
                    "SELECT person_id FROM lead WHERE status = 'new'"))}

    # Trail ------------------------------------------------------------------------------

    def trail_rows(sql: str, *args: Any) -> list[dict[str, Any]]:
        result = []
        for e in db.all(sql, *args):
            can_undo = not e["undone"] and e["kind"] in UNDOABLE and db.one(
                "SELECT 1 FROM change WHERE event_id = ?", e["id"]) is not None
            result.append({**dict(e), "person": person_name(e["person_id"]),
                           "personId": public_id(e["person_id"]), "can_undo": can_undo})
        return result

    @router.get("/api/trail")
    def trail(person_id: PersonQuery = None, source: str = "", kind: str = "", before: int = 0) -> dict[str, Any]:
        where, args = ["1"], []
        for column, value in (("person_id", person_id), ("source", source), ("kind", kind)):
            if value:
                where.append(f"{column} = ?")
                args.append(value)
        if before:
            where.append("id < ?")
            args.append(before)
        rows = trail_rows(f"SELECT * FROM event WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 100", *args)
        return {"events": rows, "more": len(rows) == 100,
                "sources": [r["source"] for r in db.all("SELECT DISTINCT source FROM event WHERE source != '' "
                                                        "ORDER BY source")],
                "people": [{"personId": public_id(r["person_id"]), "name": person_name(r["person_id"])}
                           for r in db.all("SELECT DISTINCT e.person_id FROM event e JOIN person p "
                                           "ON p.id = e.person_id ORDER BY p.surname, p.given")]}

    @router.post("/api/undo/{eid}")
    def undo(eid: int) -> dict[str, bool]:
        db.undo(eid)
        s.agent.wake()
        return {"ok": True}

    # Results ----------------------------------------------------------------------------

    @router.get("/api/ask")
    def ask() -> dict[str, Any]:
        """The question for the family that would help the research most."""
        return {"question": asking.shown(asking.choose(db, s.agent.targets(), s.settings.get().check_known))}

    @router.post("/api/ask/skip")
    def skip_question(body: SkipIn) -> dict[str, Any]:
        asking.skip(db, body.key)
        return ask()

    @router.get("/api/results")
    def results() -> dict[str, Any]:
        """How well the agent does its work."""
        return {"digests": digest.recent(db), "benchmark": s.benchmark.status(), "track": track.summary(db),
                "scorecard": scorecard.summary(db, s.settings.get(), s.judge_test),
                "reader": corrections.count(db),
                "costs": costs.summary(db, {c.id: c.name for c in s.registry.connectors.values()})}

    return router

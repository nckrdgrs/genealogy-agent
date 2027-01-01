"""Prepared searches and the pages the agent found."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException

from .. import sourcebook, tree, waiting
from ..addresses import PersonPath, RequestPath
from ..connectors.base import Lead
from ..forms import Closed, LinkIn
from ..names import full
from . import Context

SAVABLE = {"new", "open", "failed", "dismissed"}  # leads whose page is not here yet


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, review, s = ctx.db, ctx.review, ctx.s
    copy_item, life, link_artifact, person_name = ctx.copy_item, ctx.life, ctx.link_artifact, ctx.person_name
    row, stored, tree_people = ctx.row, ctx.stored, ctx.tree_people

    @router.get("/api/leads")
    def leads(trees: Literal["active", "all"] = "active") -> list[dict[str, Any]]:
        """Everyone with leads, and how many of each kind. Those with something for the user to do come first."""
        here = tree_people(trees)
        result: dict[int, dict[str, Any]] = {}

        def add(rows: list[Any], kinds: dict[str, str]) -> None:
            for r in rows:
                if here is None or r["person_id"] in here:
                    counts = result.setdefault(r["person_id"], {"prepared": 0, "finished": 0, "open": 0, "waiting": 0,
                                                                "followed": 0, "failed": 0, "dismissed": 0})
                    counts[kinds[r["status"]]] += r["n"]

        add(db.all("SELECT person_id, status, count(*) AS n FROM request GROUP BY person_id, status"),
            {"open": "prepared", "done": "finished", "nothing": "finished"})
        add(db.all("SELECT person_id, status, count(*) AS n FROM lead GROUP BY person_id, status"),
            {"new": "waiting", "fetched": "followed", "open": "open", "dismissed": "dismissed", "failed": "failed"})
        steps = review.steps()
        people = [{"person_id": i, "name": person_name(i), "life": life(i), "distance": steps.get(i, waiting.FAR), **n}
                  for i, n in result.items()]
        return sorted(people, key=lambda x: (not x["prepared"], not x["open"], not x["waiting"], x["name"]))

    @router.get("/api/person/{pid}/elsewhere")
    def elsewhere(pid: PersonPath) -> list[dict[str, Any]]:
        """Sites to search by hand, with the name filled in where that is possible. None for who may be living."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if tree.off_limits(db, pid):
            return []
        return sourcebook.elsewhere(s.registry, s.settings.get(), tree.known(db, pid))

    @router.get("/api/leads/{pid}")
    def person_leads(pid: PersonPath) -> dict[str, Any]:
        """Every lead and prepared search for one person."""
        p = row("SELECT * FROM person WHERE id = ?", pid)
        requests = []
        for r in db.all("SELECT * FROM request WHERE person_id = ? ORDER BY id DESC", pid):
            c = s.registry.connectors.get(r["source"])
            requests.append({**dict(r), "requestId": r["uid"], "source_name": c.name if c else r["source"],
                             "limits": c.limits if c else "",
                             "ai_allowed": s.registry.ai_allowed(c) if c else True})
        found = []
        for x in db.all("SELECT l.id, l.source, l.title, l.url, l.detail, l.status, l.artifact_id, "
                        "q.description AS search FROM lead l LEFT JOIN search q ON q.id = l.search_id "
                        "WHERE l.person_id = ? ORDER BY l.id DESC", pid):
            c = s.registry.connectors.get(x["source"])
            found.append({**dict(x), "source_name": c.name if c else x["source"], "can_save": bool(
                c and c.can_save() and x["status"] in SAVABLE and not s.registry.missing(c))})
        return {"person_id": pid, "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
                "requests": requests, "leads": found}

    @router.get("/api/request/{rid}")
    def one_request(rid: RequestPath) -> dict[str, Any]:
        return ctx.one_request(rid)

    @router.post("/api/request/{rid}")
    def close_request(rid: RequestPath, body: Closed) -> dict[str, bool]:
        return ctx.close_request(rid, body)

    def set_lead(lid: int, was: str, status: str) -> dict[str, bool]:
        row("SELECT 1 FROM lead WHERE id = ?", lid)
        with db.tx() as conn:
            conn.execute("UPDATE lead SET status = ? WHERE id = ? AND status = ?", (status, lid, was))
        return {"ok": True}

    @router.post("/api/lead/{lid}/save")
    def save_lead(lid: int) -> dict[str, Any]:
        """Copy a page the agent found, whether or not it names the person."""
        x = row("SELECT * FROM lead WHERE id = ?", lid)
        c = s.registry.connectors.get(x["source"])
        if c is None or not c.can_save() or x["status"] not in SAVABLE:
            raise HTTPException(422, "The app cannot save a copy of this page.")
        if s.registry.missing(c):
            raise HTTPException(422, f"Fill in {', '.join(s.registry.missing(c))} for {c.name} first.")
        doc = copy_item(c, Lead(x["external_id"], x["title"], x["url"], x["detail"], json.loads(x["data"])),
                        x["person_id"], lid)
        link_artifact(doc, LinkIn(person_id=x["person_id"]))
        return stored(doc)

    @router.post("/api/lead/{lid}/dismiss")
    def dismiss_lead(lid: int) -> dict[str, bool]:
        return set_lead(lid, "open", "dismissed")

    @router.delete("/api/lead/{lid}/dismiss")
    def bring_back_lead(lid: int) -> dict[str, bool]:
        return set_lead(lid, "dismissed", "open")

    return router

"""The sources that are searched."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from .. import court, sourcebook, tree
from ..connectors import unlocks
from ..connectors.own import BLANKS
from ..forms import OrderIn, OwnSourceIn, SourceIn, SwitchIn
from ..names import fold
from . import Context


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, s = ctx.db, ctx.s
    apply_settings, choosing = ctx.apply_settings, ctx.choosing

    @router.get("/api/sources")
    def sources() -> list[dict[str, Any]]:
        month = datetime.now(UTC).strftime("%Y-%m")
        config = s.settings.get()
        own = {x.id: x for x in config.own_sources}
        result = []
        for more in sourcebook.shown(db, s.registry, config, s.agent.clock()):
            c = more.pop("connector")
            used = db.one("SELECT * FROM source_state WHERE source = ?", c.id)
            result.append({"id": c.id, "name": c.name, "mode": c.mode, "about": c.about, "limits_note": c.limits,
                           "website": c.website, "kind": c.kind, "ai_allowed": s.registry.ai_allowed(c), "cost": c.cost,
                           "rules": c.rules, "unlocks": unlocks(c), "set_aside": s.registry.set_aside(c),
                           "override_fixed": s.settings.env.fixed.get(f"override:{c.id}", ""),
                           "enabled": s.registry.enabled(c), "fixed": s.settings.env.fixed.get(f"source:{c.id}", ""),
                           "missing": s.registry.missing(c),
                           "credentials": [{"name": x.name, "label": x.label, "help_url": x.help_url,
                                            "saved": s.secrets.has(f"source:{c.id}:{x.name}"),
                                            "fixed": s.secrets.variable(f"source:{c.id}:{x.name}")}
                                           for x in c.credentials],
                           "calls": used["calls"] if used and used["month"] == month else 0,
                           "error": used["error"] if used else "", **more,
                           "entered": own[c.id].model_dump() if c.id in own else None})
        return result

    @router.get("/api/sources/setup")
    def source_setup() -> dict[str, Any]:
        config = s.settings.get()
        return {"access": sourcebook.ACCESS, "how": sourcebook.HOW, "good_for": sourcebook.GOOD_FOR,
                "order": config.source_order,
                "profiles": sourcebook.profiles(s.registry, config), "records": court.RECORDS,
                "timezone": config.timezone}

    measured: dict[str, Any] = {}  # the last answer of the next one, which takes a while in a large tree

    @router.get("/api/sources/tree")
    def sources_and_tree() -> dict[str, Any]:
        """Whom in the active tree each source fits, and the records none of them covers."""
        root, config = tree.root_id(db), s.settings.get()
        key = (root, db.value("SELECT max(id) FROM event"), config.model_dump_json(), datetime.now(UTC).date())
        if measured.get("key") != key:
            found = sourcebook.against(db, s.registry, config, sorted(tree.members(db, root)))
            measured.update(key=key, found=found)
        return measured["found"]

    def change_sources(changes: dict[str, dict[str, Any]], **more: Any) -> None:
        with choosing:
            chosen = {k: v.model_dump() for k, v in s.settings.saved().sources.items()}
            for cid, values in changes.items():
                chosen[cid] = chosen.get(cid, {}) | values
            apply_settings({"sources": chosen, **more})

    @router.post("/api/sources/switch")
    def switch_sources(body: SwitchIn) -> dict[str, Any]:
        """Turn several sources on or off at once. Those that .env decides stay as they are."""
        wanted = dict.fromkeys(body.off, False) | dict.fromkeys(body.on, True)
        for cid in wanted:
            connector(cid)
        kept = [cid for cid in wanted if f"source:{cid}" in s.settings.env.fixed]
        changes = {cid: on for cid, on in wanted.items()
                   if cid not in kept and s.registry.enabled(connector(cid)) != on}
        if changes:
            change_sources({cid: {"enabled": on} for cid, on in changes.items()})
            for on in (True, False):
                names = [connector(cid).name for cid, x in changes.items() if x == on]
                if names:
                    db.log("you", "source", f"Turned {'on' if on else 'off'} {', '.join(names)}"
                                            + (f" ({body.why})" if body.why else ""))
            s.agent.wake()
        return {"changed": len(changes), "kept": [connector(cid).name for cid in kept]}

    @router.post("/api/sources/order")
    def order_sources(body: OrderIn) -> dict[str, bool]:
        for cid in body.ids:
            connector(cid)
        change_sources({cid: {"order": n} for n, cid in enumerate(body.ids)}, source_order=body.by)
        db.log("you", "source", "Set the order sources are tried in" if body.by == "mine"
               else "Let the track record decide the order of sources")
        s.agent.wake()
        return {"ok": True}

    @router.post("/api/sources/own")
    def add_own_source(body: OwnSourceIn) -> dict[str, str]:
        """Add a site, or change one that was added."""
        given = body.model_dump(exclude={"id"})
        if unknown := set(body.records) - set(court.RECORDS):
            raise HTTPException(422, f"There is no kind of record called {', '.join(sorted(unknown))}.")
        if odd := set(re.findall(r"\{([^{}]*)\}", body.search)) - set(BLANKS):
            raise HTTPException(422, f"The search address has {{{sorted(odd)[0]}}}, which the app cannot fill in. Use "
                                     f"{', '.join('{' + x + '}' for x in BLANKS)}.")
        with choosing:
            here = s.settings.saved().own_sources
            if body.id and body.id not in {x.id for x in here}:
                raise HTTPException(404, "There is no such source.")
            twin = s.registry.named(body.name)
            if twin and twin.id != body.id:
                raise HTTPException(422, f"There is already a source called {twin.name}.")
            taken, cid, n = set(s.registry.connectors), body.id, 1
            slug = "-".join(re.findall(r"[a-z0-9]+", fold(body.name)))[:50].strip("-") or "site"
            while not cid:
                candidate = f"own-site-{slug}{'' if n == 1 else f'-{n}'}"
                cid, n = ("" if candidate in taken else candidate), n + 1
            entry = {**given, "id": cid}
            apply_settings({"own_sources": [entry if x.id == cid else x.model_dump() for x in here]
                            + ([] if body.id else [entry])})
            s.registry.load_own()
        db.log("you", "source", f"{'Changed' if body.id else 'Added'} the source {body.name}", source=body.name)
        s.agent.wake()
        return {"id": cid}

    @router.delete("/api/sources/own/{cid}")
    def remove_own_source(cid: str) -> dict[str, bool]:
        """Remove a site the user added, with the searches prepared there. Records from it stay."""
        with choosing:
            saved = s.settings.saved()
            if cid not in {x.id for x in saved.own_sources}:
                raise HTTPException(404, "There is no such source.")
            name = connector(cid).name
            apply_settings({"own_sources": [x.model_dump() for x in saved.own_sources if x.id != cid],
                            "sources": {k: v.model_dump() for k, v in saved.sources.items() if k != cid}})
            s.registry.load_own()
        with db.change("you", "source", f"Removed the source {name}", source=name) as c:
            for r in db.all("SELECT id FROM request WHERE source = ? AND status = 'open'", cid):
                c.delete("request", r["id"])
        s.agent.wake()
        return {"ok": True}

    def connector(cid: str) -> Any:
        if cid not in s.registry.connectors:
            raise HTTPException(404, "There is no such source.")
        return s.registry.connectors[cid]

    @router.post("/api/source/{cid}")
    def set_source(cid: str, body: SourceIn) -> dict[str, bool]:
        c = connector(cid)
        known_names = {x.name for x in c.credentials}
        for name, value in body.credentials.items():
            if name in known_names:
                s.secrets.set(f"source:{cid}:{name}", value.strip())
        if body.enabled is not None and (var := s.settings.env.fixed.get(f"source:{cid}")):
            raise HTTPException(422, f"{var} in .env decides this. Change it there and restart the app.")
        uses = {x: on for x in ("ai", "programs") if (on := getattr(body, f"override_{x}")) is not None}
        if uses and (var := s.settings.env.fixed.get(f"override:{cid}")):
            raise HTTPException(422, f"{var} in .env decides this. Change it there and restart the app.")
        if any(on and x not in c.bars for x, on in uses.items()):
            raise HTTPException(422, "This source has no such rule to override.")
        changes = body.model_dump(include={"enabled", "override_ai", "override_programs", "account"}, exclude_none=True)
        if body.limits:
            if (body.limits.work_from is None) != (body.limits.work_to is None):
                raise HTTPException(422, "Give both the hour to start and the hour to stop, or neither.")
            if body.limits.work_from is not None and body.limits.work_from == body.limits.work_to:
                raise HTTPException(422, "The hours to start and stop are the same.")
            if body.limits.who != "everyone" and not db.one("SELECT 1 FROM person WHERE id = ?", body.limits.who_id):
                raise HTTPException(422, "Choose the person this source is for.")
            changes |= body.limits.model_dump()
        if changes:
            change_sources({cid: changes})
        if body.limits:
            db.log("you", "source", f"Changed the limits of {c.name}", source=c.name)
        if body.enabled is not None:
            db.log("you", "source", f"Turned {c.name} {'on' if body.enabled else 'off'}", source=c.name)
        for use, on in uses.items():
            db.log("you", "source", f"{'Overrode' if on else 'Went back to'} the rule of {c.name} on "
                                    f"{'AI' if use == 'ai' else 'programs'}", source=c.name)
        s.registry.refresh(c)
        with db.tx() as conn:  # a new key or a fresh start deserves an immediate try
            if body.override_programs and c.can_open():  # links left for the user are now the agent's to follow
                conn.execute("UPDATE lead SET status = 'new', attempts = 0 WHERE source = ? AND status = 'open'",
                             (cid,))
            conn.execute("UPDATE source_state SET next_at = '', failures = 0, error = '', code = 0 WHERE source = ?",
                         (cid,))
        s.agent.wake()
        return {"ok": True}

    @router.post("/api/source/{cid}/test")
    def test_source(cid: str) -> dict[str, str]:
        c = connector(cid)
        if c.mode != "automatic":
            raise HTTPException(422, "You search this source yourself, so there is no connection to test.")
        if s.registry.missing(c):
            raise HTTPException(422, f"Fill in {', '.join(s.registry.missing(c))} first.")
        return {"message": s.agent.call_source(c, c.test)}

    return router

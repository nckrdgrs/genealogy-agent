"""Settings, models, OCR, the password, export, backups and the log."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from .. import gedcom, modeltest, scorecard, scripts, tree
from ..addresses import TreeQuery
from ..connectors.base import USER_AGENT, SourceError
from ..connectors.browser import BrowserDown
from ..db import now
from ..forms import ModelIn, NewPassword, OcrIn, SettingsIn
from ..llm import list_models
from ..ocrmodels import MODELS as OCR_MODELS
from ..settings import JOBS, ROLES, looks_local
from ..sign_in import hash_password
from . import Context

OF_SOURCES = {"sources", "own_sources", "source_order"}  # settings that only the Sources page changes


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, s = ctx.db, ctx.s
    apply_settings, choosing, row = ctx.apply_settings, ctx.choosing, ctx.row

    @router.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        config = s.settings.get()
        month = datetime.now(UTC).strftime("%Y-%m")
        return {"settings": config.model_dump(exclude=OF_SOURCES), "fixed": s.settings.env.fixed,
                "keys": {e.id: s.secrets.has(f"endpoint:{e.id}") for e in config.endpoints},
                "judging": {c.id: s.judge_test.status(c) for e in config.endpoints
                            for c in map(e.choose, e.models)},
                "web": {"enabled": s.registry.enabled(s.registry.connectors["web-search"]),
                        "fixed": s.settings.env.fixed.get("source:web-search", ""),
                        "key": s.secrets.has("source:web-search:brave_key"),
                        "key_fixed": s.secrets.variable("source:web-search:brave_key"),
                        "searxng_key": s.secrets.has("source:web-search:searxng_key"),
                        "searxng_key_fixed": s.secrets.variable("source:web-search:searxng_key")},
                "scripts": scripts.summary(db),
                "spent": s.model.spent(),
                "usage": [dict(r) for r in db.all(
                    "SELECT endpoint, model, count(*) AS calls, sum(tokens_in) AS tokens_in, sum(tokens_out) AS "
                    "tokens_out, sum(cost) AS cost FROM usage WHERE at LIKE ? GROUP BY endpoint, model", month + "%")],
                "backups": [{"name": p.name, "size": p.stat().st_size}
                            for p in sorted(db.backup_dir.glob("*.sqlite3"), reverse=True)[:20]],
                "records": s.backups.status()}

    @router.put("/api/settings")
    def put_settings(body: SettingsIn) -> dict[str, bool]:
        with choosing:
            config = apply_settings({k: v for k, v in body.settings.items() if k not in OF_SOURCES})
        ids = {e.id for e in config.endpoints}
        for eid, key in body.keys.items():
            if eid in ids:
                s.secrets.set(f"endpoint:{eid}", key.strip())
        for r in db.all("SELECT key FROM secret WHERE key LIKE 'endpoint:%'"):
            if r["key"].split(":", 1)[1] not in ids:
                s.secrets.set(r["key"], "")
        s.agent.retry_model()
        s.ocr.changed()
        db.log("you", "settings", "Changed the settings")
        return {"ok": True}

    @router.post("/api/browser/test")
    def test_browser() -> dict[str, str]:
        """Let the browser container finish a small page, whether or not the agent may use it yet."""
        if not s.settings.get().browser_address:
            raise SourceError("Enter the browser's address first.")
        try:
            return {"message": s.registry.browser.test(USER_AGENT)}
        except BrowserDown as exc:
            raise SourceError(str(exc)) from exc

    @router.post("/api/browser/retry")
    def retry_pages() -> dict[str, int]:
        """Open again the pages of web searches that did not name the person and may only have needed their scripts."""
        if not s.registry.browser.on:
            raise HTTPException(422, "Turn on the browser container first.")
        if not s.registry.enabled(s.registry.connectors["web-search"]):
            raise HTTPException(422, "Turn on web search first.")
        found = scripts.retry(db)
        s.agent.wake()
        return {"pages": found}

    @router.get("/api/address-kind")
    def address_kind(url: str) -> dict[str, bool]:
        return {"local": looks_local(url)}

    @router.get("/api/endpoint/{eid}/models")
    def offered_models(eid: str) -> list[dict[str, Any]]:
        """What the endpoint itself says it offers, asked for afresh each time."""
        found = s.settings.get().endpoint(eid)
        if found is None:
            raise HTTPException(404, "There is no such endpoint.")
        return list_models(found, s.secrets.get(f"endpoint:{eid}"))

    @router.put("/api/endpoint/{eid}/model")
    def set_model(eid: str, body: ModelIn) -> dict[str, bool]:
        if eid == "env":
            raise HTTPException(422, "MODEL_NAME in .env decides this. Change it there and restart the app.")
        with choosing:
            config = s.settings.saved()
            found = config.endpoint(eid)
            if found is None:
                raise HTTPException(404, "There is no such endpoint.")
            name = body.name.strip()
            ref = f"{eid}/{name}"
            models = {m.name: m.model_dump() for m in found.models}
            changes: dict[str, Any] = {}
            if body.enabled:
                done = "Changed" if name in models else "Enabled"
                models[name] = models.get(name, {"name": name}) | body.model_dump(
                    include={"price_in", "price_out", "max_tokens"}, exclude_none=True)
                if done == "Enabled" and not any(getattr(config, job) for job in JOBS):
                    # The first model does every job until the user says otherwise.
                    changes = {"reading_endpoint": ref, "reasoning_endpoint": ref}
            elif ref in [config.ocr_model, *(getattr(config, job) for job in ROLES)]:
                raise HTTPException(422, f"{name} has a job. Give that job to another model first.")
            else:
                models.pop(name, None)
                done = "Turned off"
            changes["endpoints"] = [{**e.model_dump(), "models": list(models.values())} if e.id == eid
                                    else e.model_dump() for e in config.endpoints]
            apply_settings(changes)
        s.agent.retry_model()
        db.log("you", "settings", f"{done} the model {name} on {found.name}")
        return {"ok": True}

    def endpoint(eid: str, model: str) -> Any:
        found = s.settings.get().chosen(f"{eid}/{model}")
        if found is None:
            raise HTTPException(404, "There is no such model.")
        return found

    @router.post("/api/endpoint/{eid}/test")
    def test_endpoint(eid: str, model: str = "") -> dict[str, Any]:
        s.model.forget()
        chosen = endpoint(eid, model)
        found = modeltest.run(s.model, chosen.id)
        db.set(scorecard.reading_key(chosen), {**{k: found[k] for k in ("passed", "total", "good")}, "at": now()})
        return found

    @router.get("/api/sight")
    def sight() -> dict[str, bool | None]:
        """Which enabled models accept images. Asked for by itself, because an endpoint that is down answers slowly."""
        return {c.id: s.model.sees(c) for e in s.settings.get().endpoints for c in map(e.choose, e.models)}

    @router.post("/api/endpoint/{eid}/judge-test")
    def start_judge_test(eid: str, model: str = "") -> dict[str, Any]:
        s.judge_test.start(endpoint(eid, model))
        return s.judge_test.status(endpoint(eid, model))

    @router.get("/api/endpoint/{eid}/judge-test")
    def judge_test(eid: str, model: str = "") -> dict[str, Any]:
        return s.judge_test.status(endpoint(eid, model))

    @router.post("/api/benchmark/{family}")
    def start_benchmark(family: Literal["made-up", "searching", "own"]) -> dict[str, Any]:
        s.benchmark.start(family)
        return s.benchmark.status()

    @router.delete("/api/benchmark")
    def stop_benchmark() -> dict[str, Any]:
        s.benchmark.stop()
        return s.benchmark.status()

    @router.get("/api/ocr")
    def ocr_status() -> dict[str, Any]:
        return s.ocr.status()

    @router.post("/api/ocr")
    def set_ocr(body: OcrIn) -> dict[str, Any]:
        """Turn OCR on or off, or choose its model. The download starts once it is on and has a model."""
        wanted = OCR_MODELS.get(body.model or "")
        if wanted and wanted.terms and not body.accept:
            raise HTTPException(422, f"Accept the license of {wanted.name} first.")
        with choosing:
            apply_settings({k: v for k, v in (("ocr", body.on), ("ocr_model", body.model)) if v is not None})
        s.ocr.changed()
        db.log("you", "settings", "Changed the OCR settings")
        return s.ocr.status()

    @router.delete("/api/ocr/{mid}")
    def delete_ocr_model(mid: str) -> dict[str, Any]:
        if mid not in OCR_MODELS:
            raise HTTPException(404, "There is no such model.")
        s.ocr.delete(OCR_MODELS[mid])
        return s.ocr.status()

    @router.post("/api/password")
    def change_password(body: NewPassword, request: Request, response: Response) -> dict[str, bool]:
        # Not 401, which the pages take to mean that the user is signed out.
        ctx.sign_in.require_password(body.current, 422, "The current password is not right.")
        db.set("password", hash_password(body.password))
        with db.tx() as conn:
            conn.execute("DELETE FROM session")
        ctx.sign_in.new_session(response, request)
        return {"ok": True}

    @router.get("/api/export")
    def export(provisional: bool = False, living: bool = False, tree_id: TreeQuery = None) -> Response:
        only = tree.members(db, row("SELECT * FROM tree WHERE id = ?", tree_id)["root_id"]) if tree_id else None
        return Response(gedcom.export(db, provisional=provisional, living=living, only=only),
                        media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="family-tree.ged"'})

    @router.post("/api/backup")
    def backup() -> dict[str, str]:
        name = s.backups.run("manual").name
        return {"name": name, "problem": db.get("backup_problem", "")}

    @router.get("/api/logs")
    def log_entries(level: str = "", area: str = "", q: str = "", before: int = 0, after: int = 0,
                    limit: Annotated[int, Query(ge=1, le=500)] = 200) -> dict[str, Any]:
        """What the app reported, newest first. ``after`` asks only for what is new."""
        return s.logs.page(level=level, area=area, text=q, before=before, after=after, limit=limit)

    @router.get("/api/logs/file")
    def log_file(level: str = "", area: str = "", q: str = "") -> Response:
        """The same entries as a text file."""
        return Response(s.logs.as_text(level=level, area=area, text=q), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="genealogy-agent-log.txt"'})

    @router.get("/api/backup/{name}")
    def get_backup(name: str) -> FileResponse:
        found = next((p for p in db.backup_dir.glob("*.sqlite3") if p.name == name), None)
        if found is None:
            raise HTTPException(404, "There is no such backup.")
        return FileResponse(found, filename=name)

    return router

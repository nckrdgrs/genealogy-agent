"""The web app and its API. One process also runs the research agent."""

from __future__ import annotations

import fcntl
import hashlib
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as AnyHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, gedcom, logs, proposals, scripts, timing, tree
from .actions import ActionLog
from .addresses import answers
from .agent import Agent
from .artifacts import ArtifactError, Library
from .backup import Backups
from .benchmark import Benchmark
from .connectors import Registry
from .connectors.base import SourceError
from .db import Database, UndoError
from .downloads import download as download
from .forms import Password
from .inbox import Inbox
from .judgetest import JudgeTest
from .llm import ModelClient, ModelError
from .ocr import OcrError, SecondReader
from .pasted import PasteError
from .routes import Context, home, people, records, review, searches, sources, system, trees
from .settings import Secrets, SettingsFile
from .sign_in import SignIn, hash_password

HERE = Path(str(files("genealogy_agent")))
log = logging.getLogger(__name__)
# What open pages ask for every few seconds. Logged only when it fails or is slow, or it would crowd out the rest.
POLLED = {"/healthz", "/api/actions", "/api/counts", "/api/home", "/api/logs", "/api/queue"}
SLOW = 1.0  # seconds


class Services:
    def __init__(self, data: Path, inbox: Path | None, key_file: Path, models: Path) -> None:
        data.mkdir(parents=True, exist_ok=True)
        self._lock = open(data / ".lock", "w")  # noqa: SIM115 - held for the life of the process
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another copy of the app is already using this data folder.") from exc
        self.logs = logs.start(data / "logs")
        log.info("Starting version %s with the data in %s", __version__, data)
        self.data = data
        self.db = Database(data / "genealogy.sqlite3")
        timing.date_old_facts(self.db)
        self.settings = SettingsFile(data / "config.yaml")
        self.secrets = Secrets(self.db, key_file)
        self.library = Library(self.db, data / "library", old=data / "documents")
        self.backups = Backups(self.db, self.library)
        self.backups.restore_missing()
        self.actions = ActionLog(self.db)
        self.registry = Registry(self.settings, self.secrets, data / "connectors")
        self.registry.browser.note = partial(scripts.note, self.db)
        self.model = ModelClient(self.db, self.settings, self.secrets, self.actions)
        self.judge_test = JudgeTest(self.db, self.model, self.actions)
        self.benchmark = Benchmark(self.db, self.settings, self.model, self.actions, self.library.folder)
        self.agent = Agent(self.db, self.settings, self.library, self.registry, self.model, self.actions,
                           self.backups, self.judge_test)
        self.inbox = Inbox(self.db, self.library, self.registry, self.actions, inbox, self.agent.wake)
        self.ocr = SecondReader(self.db, self.settings, self.library, self.model, self.actions, models,
                                self.agent.resting)

    def close(self) -> None:
        log.info("Closing the app")
        self.benchmark.stop()
        self.ocr.stop()
        self.inbox.stop()
        self.agent.stop()
        log.info("The app is closed")
        self._lock.close()


def create_app(data: Path | None = None, inbox: Path | None = None, key_file: Path | None = None, *,
               run_agent: bool = True, hosts: list[str] | None = None) -> FastAPI:
    data = data or Path(os.environ.get("GENEALOGY_DATA", "/data"))
    inbox = inbox or Path(os.environ.get("GENEALOGY_INBOX", "/inbox"))
    key_file = key_file or Path(os.environ.get("GENEALOGY_KEY_FILE", "/secrets/key"))
    s = Services(data, inbox, key_file, Path(os.environ.get("GENEALOGY_MODELS") or data / "models"))
    db = s.db

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if run_agent:
            s.agent.start()
            s.ocr.start()
            s.inbox.start()
        log.info("The app is ready")
        yield
        s.close()

    app = FastAPI(title="Genealogy agent", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None, default_response_class=answers(db))
    app.state.services = s
    allowed = hosts or [h.strip() for h in os.environ.get("GENEALOGY_HOSTS", "").split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", *allowed])

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        # A page on another site cannot add this header without permission, which blocks forged requests.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-genealogy") != "1":
            log.warning("Refused %s %s, because it did not come from the app", request.method, request.url.path)
            return JSONResponse({"detail": "This request did not come from the app."}, 403)
        asked = f"{request.method} {request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
        began = time.monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:  # the server logs where it went wrong
            log.error("%s failed after %.2f s (%s)", asked, time.monotonic() - began, type(exc).__name__)
            raise
        took, status = time.monotonic() - began, response.status_code
        if status >= 400 or took >= SLOW or request.url.path not in POLLED:
            log.log(logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else
                    logging.DEBUG if request.method in ("GET", "HEAD") else logging.INFO,
                    "%s answered with %d in %.2f s", asked, status, took)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; "
                                    "object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    for kind in (ArtifactError, proposals.DecisionError, UndoError, gedcom.GedcomError, ModelError, SourceError,
                 OcrError, PasteError):
        @app.exception_handler(kind)
        async def explain(request: Request, exc: Exception) -> JSONResponse:
            log.warning("%s %s could not be done: %s", request.method, request.url.path, exc)
            return JSONResponse({"detail": str(exc)}, 422)

    @app.exception_handler(AnyHTTPException)
    async def refused(request: Request, exc: AnyHTTPException) -> Response:
        log.info("%s %s was refused: %s", request.method, request.url.path, exc.detail)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def unusable(request: Request, exc: RequestValidationError) -> Response:
        # Only which fields and why, never what was typed, which may be a password.
        log.info("%s %s was not usable: %s", request.method, request.url.path, "; ".join(
            f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in exc.errors()))
        return await request_validation_exception_handler(request, exc)

    sign_in = SignIn(db)
    ctx = Context(s, sign_in)
    shown_tree = ctx.shown_tree

    # Start-up and login -----------------------------------------------------------------

    @app.get("/healthz")
    def health() -> dict[str, str]:
        db.value("SELECT 1")
        return {"status": "ok"}

    @app.get("/api/state")
    def state(request: Request) -> dict[str, Any]:
        inside = sign_in.signed_in(request)
        result: dict[str, Any] = {"version": __version__, "has_login": bool(db.get("password")), "signed_in": inside}
        if inside:
            current = tree.active(db)
            result |= {"has_root": tree.root_id(db) is not None, "tree": shown_tree(current),
                       "people": db.value("SELECT count(*) FROM person"),
                       "has_model": bool(s.settings.get().reading_endpoint)}
        return result

    @app.post("/api/setup")
    def setup(body: Password, request: Request, response: Response) -> dict[str, bool]:
        with db.tx():
            if db.get("password"):
                raise HTTPException(409, "A login already exists.")
            db.set("password", hash_password(body.password))
        log.info("A password was chosen")
        sign_in.new_session(response, request)
        return {"ok": True}

    @app.post("/api/login")
    def log_in(body: Password, request: Request, response: Response) -> dict[str, bool]:
        sign_in.require_password(body.password, 401, "That password is not right.")
        sign_in.new_session(response, request)
        return {"ok": True}

    @app.post("/api/logout")
    def sign_out(request: Request, response: Response) -> dict[str, bool]:
        digest = hashlib.sha256(request.cookies.get("session", "").encode()).hexdigest()
        with db.tx() as conn:
            conn.execute("DELETE FROM session WHERE token_hash = ?", (digest,))
        log.info("Signed out")
        response.delete_cookie("session")
        return {"ok": True}

    for area in (home, trees, people, review, records, searches, sources, system):
        app.include_router(area.routes(ctx))
    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")
    return app

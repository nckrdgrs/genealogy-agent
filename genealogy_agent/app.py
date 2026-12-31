"""The web app and its API. One process also runs the research agent."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets as tokens
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    __version__,
    advice,
    asking,
    candidates,
    circle,
    conflicts,
    corrections,
    costs,
    court,
    deductions,
    digest,
    extraction,
    gedcom,
    modeltest,
    proposals,
    questions,
    relatives,
    reopen,
    sourcebook,
    stated,
    strategy,
    suggestions,
    track,
    tree,
    waiting,
)
from .actions import ActionLog
from .addresses import (
    ArtifactPath,
    ArtifactQuery,
    PersonPath,
    PersonQuery,
    RequestPath,
    RequestQuery,
    TreePath,
    TreeQuery,
    answers,
)
from .agent import Agent
from .artifacts import CHOSEN_PAGE, MAX_BYTES, ArtifactError, Library, passages
from .backup import Backups
from .benchmark import Benchmark
from .connectors import Registry
from .connectors.base import USER_AGENT, Connector, Lead, SourceError
from .connectors.census import page_1940
from .connectors.own import BLANKS
from .connectors.pages import open_page
from .connectors.web import WebSearch
from .dates import DateParseError, parse_date, years
from .db import UNDOABLE, Database, UndoError, now
from .inbox import Inbox
from .judgetest import JudgeTest
from .llm import ModelClient, ModelError, list_models
from .names import fold, full, same_name, split_full
from .ocr import OcrError, SecondReader
from .ocr import notes as ocr_notes
from .ocrmodels import MODELS as OCR_MODELS
from .pasted import MAX_PASTE, Draft, PasteError, read_page
from .printed import read_print
from .reading import RELATIONS, Reading, details_of, save
from .settings import JOBS, ROLES, OwnSource, Secrets, SettingsFile, looks_local

HERE = Path(str(files("genealogy_agent")))
SESSION_DAYS = 30
FACT_TYPES = ("birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization",
              "military", "divorce", "probate", "education", "religion", "other")
# Public record hosts the "add by address" box may download from. Anything else must be uploaded.
RECORD_HOSTS = ("archives.gov", "loc.gov", "archive.org", "jfklibrary.org", "wikimedia.org",
                "nara-1940-census.s3.us-east-2.amazonaws.com", "nara-1950-census.s3.us-east-2.amazonaws.com")


class Services:
    def __init__(self, data: Path, inbox: Path | None, key_file: Path, models: Path) -> None:
        data.mkdir(parents=True, exist_ok=True)
        self._lock = open(data / ".lock", "w")  # noqa: SIM115 - held for the life of the process
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another copy of the app is already using this data folder.") from exc
        self.data = data
        self.db = Database(data / "genealogy.sqlite3")
        self.settings = SettingsFile(data / "config.yaml")
        self.secrets = Secrets(self.db, key_file)
        self.library = Library(self.db, data / "library", old=data / "documents")
        self.backups = Backups(self.db, self.library)
        self.backups.restore_missing()
        self.actions = ActionLog(self.db)
        self.registry = Registry(self.settings, self.secrets, data / "connectors")
        self.model = ModelClient(self.db, self.settings, self.secrets, self.actions)
        self.judge_test = JudgeTest(self.db, self.model, self.actions)
        self.benchmark = Benchmark(self.db, self.settings, self.model, self.actions, self.library.folder)
        self.agent = Agent(self.db, self.settings, self.library, self.registry, self.model, self.actions,
                           self.backups)
        self.inbox = Inbox(self.db, self.library, self.registry, self.actions, inbox, self.agent.wake)
        self.ocr = SecondReader(self.db, self.settings, self.library, self.model, self.actions, models,
                                self.agent.resting)

    def close(self) -> None:
        self.benchmark.stop()
        self.ocr.stop()
        self.inbox.stop()
        self.agent.stop()
        self._lock.close()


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


# Passwords and sessions ---------------------------------------------------------------


def hash_password(password: str) -> str:
    salt = tokens.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26).hex()


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=2**26)
    return hmac.compare_digest(found.hex(), digest)


# Request bodies -----------------------------------------------------------------------


class Password(BaseModel):
    password: str = Field(min_length=8, max_length=200)


class NewPassword(Password):
    current: str = Field(max_length=200)


class PersonIn(BaseModel):
    given: str = Field("", max_length=120)
    surname: str = Field("", max_length=120)
    sex: Literal["", "M", "F"] = ""
    living: Literal["yes", "no", "unknown"] = "unknown"
    birth_date: str = Field("", max_length=80)
    birth_place: str = Field("", max_length=200)
    death_date: str = Field("", max_length=80)
    death_place: str = Field("", max_length=200)


class PersonEdit(BaseModel):
    given: str | None = Field(None, max_length=120)
    surname: str | None = Field(None, max_length=120)
    sex: Literal["", "M", "F"] | None = None
    living: Literal["yes", "no", "unknown"] | None = None
    research_living: bool | None = None  # research them although they may be living
    notes: str | None = Field(None, max_length=20000)
    birth_date: str | None = Field(None, max_length=80)
    birth_place: str | None = Field(None, max_length=200)
    death_date: str | None = Field(None, max_length=80)
    death_place: str | None = Field(None, max_length=200)
    stated: dict[str, bool] = {}  # what they know of the life in general, from stated.KINDS, and whether it holds


class SkipIn(BaseModel):
    key: str = Field(max_length=60)


class FactIn(BaseModel):
    type: str
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    value: str = Field("", max_length=200)
    source: str = Field("", max_length=400)


class ParentIn(PersonIn):
    role: Literal["father", "mother"]


class RelationIn(BaseModel):
    """What the person being added is to someone already here."""

    type: RELATIONS
    person_id: int


class NamedIn(BaseModel):
    """Someone a record names: a new person, or one already here."""

    person: PersonIn | None = None
    person_id: int | None = None
    relations: list[RelationIn] = Field([], max_length=50)


class RelativeIn(BaseModel):
    """Someone new, or already here, and what they are to people in the tree."""

    person: PersonIn | None = None
    person_id: int | None = None
    relations: list[RelationIn] = Field(min_length=1, max_length=50)


class TreeIn(BaseModel):
    name: str = Field("", max_length=120)
    person_id: int | None = None  # someone already here
    person: PersonIn | None = None  # or someone new
    activate: bool = True


class TreeEdit(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    root_id: int | None = None
    active: Literal[True] | None = None


class LinkIn(BaseModel):
    person_id: int


class Paused(BaseModel):
    paused: bool


class Approval(BaseModel):
    corrections: dict[str, str] = {}
    replace: bool = False


class Denial(BaseModel):
    reason: str = Field("", max_length=1000)


class Appeal(BaseModel):
    grounds: str = Field("", max_length=1000)


class SettleIn(BaseModel):
    """What you decided about a conflict: which side is right or wrong, the true value, or that all of it is fine."""

    action: Literal["right", "wrong", "enter", "half", "fine"]
    kind: str = Field("", max_length=20)  # with id, the side you chose
    id: int = 0
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    reason: str = Field("", max_length=1000)


class RecordUse(BaseModel):
    reading_id: int
    type: Literal["birth", "death"]


class DeductionIn(BaseModel):
    a: int
    type: str = Field(max_length=40)
    b: int
    accept: bool


class WaitingIn(BaseModel):
    """Decisions made from a list, or one at a time. Several at once can only be approved."""

    keys: list[str] = Field(min_length=1, max_length=1000)
    pages: list[Literal["cases", "conflicts", "deductions"]] = ["cases", "conflicts", "deductions"]  # where to look
    accept: bool = True
    reason: str = Field("", max_length=1000)


class CasesOpen(BaseModel):
    open: bool


class QuestionIn(BaseModel):
    action: Literal["accept", "reject", "close", "reopen"]
    answer: int = 0
    note: str = Field("", max_length=1000)


class FactEdit(BaseModel):
    """What to change about a fact. Leave out what stays."""

    set_aside: bool | None = None
    date: str | None = Field(None, max_length=80)
    place: str | None = Field(None, max_length=200)
    value: str | None = Field(None, max_length=200)
    source: str | None = Field(None, max_length=400)


class MarriageIn(BaseModel):
    """When and where someone married, and whom: someone here, or someone new."""

    person_id: int | None = None
    person: PersonIn | None = None
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)


class MarriageEdit(BaseModel):
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)


class NameIn(BaseModel):
    """Another name someone went by."""

    given: str = Field("", max_length=120)
    surname: str = Field("", max_length=120)
    kind: Literal["married", "nickname", "other"] = "other"


class Typed(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)
    reading: Reading
    request_id: int | None = None  # the prepared search this finishes
    person_id: int | None = None  # who it was found for


class Found(BaseModel):
    """What a stored artifact turned out to be. Without a reading, it only says who and what it was found for."""

    title: str = Field("", max_length=200)
    source: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)
    reading: Reading | None = None
    request_id: int | None = None
    person_id: int | None = None


class Pasted(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PASTE)
    url: str = Field("", max_length=2000)
    title: str = Field("", max_length=500)
    source: str = Field("", max_length=200)


class PageLink(BaseModel):
    url: str = Field(max_length=2000, pattern=r"^https?://\S+$")
    person_id: int | None = None
    request_id: int | None = None


class Address(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field("", max_length=200)


class CensusPage(BaseModel):
    state: str = Field(max_length=40)
    district: str = Field(max_length=20)
    sheet: str = Field(max_length=10)


class Closed(BaseModel):
    status: Literal["open", "done", "nothing"]


SAVABLE = {"new", "open", "failed", "dismissed"}  # leads whose page is not here yet
OF_SOURCES = {"sources", "own_sources", "source_order"}  # settings that only the Sources page changes


class LimitsIn(BaseModel):
    per_day: int = Field(0, ge=0, le=100_000)
    work_from: int | None = Field(None, ge=0, le=23)
    work_to: int | None = Field(None, ge=1, le=24)
    who: Literal["everyone", "branch", "person"] = "everyone"
    who_id: int = 0


class SourceIn(BaseModel):
    enabled: bool | None = None
    override: bool | None = None  # set the source's own usage rules aside
    account: bool | None = None
    limits: LimitsIn | None = None
    credentials: dict[str, str] = {}


class SwitchIn(BaseModel):
    on: list[str] = Field([], max_length=500)
    off: list[str] = Field([], max_length=500)
    why: str = Field("", max_length=80)


class OrderIn(BaseModel):
    ids: list[str] = Field([], max_length=500)
    by: Literal["track record", "mine"]


class OwnSourceIn(OwnSource):
    id: str = ""


class SettingsIn(BaseModel):
    settings: dict[str, Any]
    keys: dict[str, str] = {}


class ModelIn(BaseModel):
    """Enables a model on an endpoint, changes how it is used, or turns it off."""

    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    price_in: float | None = None
    price_out: float | None = None
    max_tokens: int | None = None


class OcrIn(BaseModel):
    on: bool | None = None
    model: str | None = Field(None, max_length=300)
    accept: bool = False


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
        yield
        s.close()

    app = FastAPI(title="Genealogy agent", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None, default_response_class=answers(db))
    app.state.services = s
    allowed = hosts or [h.strip() for h in os.environ.get("GENEALOGY_HOSTS", "").split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", *allowed])
    failures: deque[float] = deque(maxlen=10)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        # A page on another site cannot add this header without permission, which blocks forged requests.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-genealogy") != "1":
            return JSONResponse({"detail": "This request did not come from the app."}, 403)
        response = await call_next(request)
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
        async def explain(_: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, 422)

    def signed_in(request: Request) -> bool:
        token = request.cookies.get("session", "")
        if not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        return db.value("SELECT 1 FROM session WHERE token_hash = ? AND expires_at > ?", digest, now()) is not None

    def login(request: Request) -> None:
        if not signed_in(request):
            raise HTTPException(401, "Sign in first.")

    def new_session(response: Response, request: Request) -> None:
        token = tokens.token_urlsafe(32)
        expires = (datetime.now(UTC) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
        with db.tx() as conn:
            conn.execute("DELETE FROM session WHERE expires_at < ?", (now(),))
            conn.execute("INSERT INTO session VALUES (?, ?)", (hashlib.sha256(token.encode()).hexdigest(), expires))
        response.set_cookie("session", token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")

    private = [Depends(login)]

    def row(sql: str, *args: Any) -> Any:
        found = db.one(sql, *args)
        if found is None:
            raise HTTPException(404, "That no longer exists.")
        return found

    def tree_people(which: str = "active") -> set[int] | None:
        """The people of the active tree, or None for everyone."""
        return None if which == "all" else tree.members(db, tree.root_id(db))

    def person_name(person_id: int | None) -> str:
        p = db.one("SELECT given, surname FROM person WHERE id = ?", person_id) if person_id else None
        return full(p["given"], p["surname"]) if p else ""

    def public_id(person_id: int | None) -> str:
        return db.value("SELECT uid FROM person WHERE id = ?", person_id) or "" if person_id else ""

    def tree_uid(tree_id: int) -> str:
        return str(db.value("SELECT uid FROM tree WHERE id = ?", tree_id))

    def asset_id(artifact_id: int) -> str:
        return str(db.value("SELECT asset_id FROM artifact WHERE id = ?", artifact_id))

    def shown_tree(t: Any) -> dict[str, Any] | None:
        return {**dict(t), "treeId": t["uid"]} if t else None

    def stored(artifact_id: int) -> dict[str, Any]:
        """The answer once a record is saved, which leads to its page."""
        return {"id": artifact_id, "assetId": asset_id(artifact_id)}

    review = s.agent.review

    def latest() -> int:
        return db.value("SELECT max(id) FROM event") or 0

    def decided(before: int, **more: Any) -> dict[str, Any]:
        """The answer once you have decided something, with the entry in History that undoes it."""
        kinds = ",".join("?" for _ in UNDOABLE)
        made = db.value(f"SELECT max(id) FROM event WHERE id > ? AND actor = 'you' AND kind IN ({kinds})",
                        before, *UNDOABLE)
        return {"ok": True, "undo": made, **more}

    # Start-up and login -----------------------------------------------------------------

    @app.get("/healthz")
    def health() -> dict[str, str]:
        db.value("SELECT 1")
        return {"status": "ok"}

    @app.get("/api/state")
    def state(request: Request) -> dict[str, Any]:
        inside = signed_in(request)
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
        new_session(response, request)
        return {"ok": True}

    def require_password(password: str, status: int, wrong: str) -> None:
        """Refuse a wrong password, and everything for a while after too many of them."""
        if len(failures) == failures.maxlen and time.monotonic() - failures[0] < 300:
            raise HTTPException(429, "Too many attempts. Wait five minutes.")
        stored = db.get("password")
        if not stored or not check_password(password, stored):
            failures.append(time.monotonic())
            raise HTTPException(status, wrong)
        failures.clear()

    @app.post("/api/login")
    def sign_in(body: Password, request: Request, response: Response) -> dict[str, bool]:
        require_password(body.password, 401, "That password is not right.")
        new_session(response, request)
        return {"ok": True}

    @app.post("/api/logout")
    def sign_out(request: Request, response: Response) -> dict[str, bool]:
        digest = hashlib.sha256(request.cookies.get("session", "").encode()).hexdigest()
        with db.tx() as conn:
            conn.execute("DELETE FROM session WHERE token_hash = ?", (digest,))
        response.delete_cookie("session")
        return {"ok": True}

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
            "conflicts": len(review.conflicts()), "deductions": len(review.deductions()),
            "failed": db.value("SELECT count(*) FROM artifact WHERE status = 'failed'")}

    @app.get("/api/home", dependencies=private)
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
            elif not s.registry.connectors[x].rules:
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

    @app.get("/api/counts", dependencies=private)
    def counts() -> dict[str, Any]:
        """Only what the menu shows, which every open page asks for again and again."""
        return {"waiting": waiting_counts(tree.members(db, tree.root_id(db)))}

    @app.post("/api/agent", dependencies=private)
    def pause(body: Paused) -> dict[str, bool]:
        db.set("paused", body.paused)
        db.log("you", "agent", "Paused the research" if body.paused else "Resumed the research")
        s.agent.wake()
        return {"paused": body.paused}

    @app.post("/api/agent/retry", dependencies=private)
    def retry_everything() -> dict[str, bool]:
        """Try all the work that was set aside after failing."""
        s.agent.retry_model()
        db.log("you", "settings", "Asked for failed work to be tried again now")
        return {"ok": True}

    @app.get("/api/actions", dependencies=private)
    def actions(status: Literal["", "running", "failed", "success"] = "", phase: str = "",
                person_id: PersonQuery = None, q: str = Query("", max_length=200), before: int = 0,
                limit: int = Query(60, ge=1, le=200)) -> dict[str, Any]:
        page = s.actions.page(status=status, phase=phase, person_id=person_id or 0, text=q, before=before, limit=limit)
        return {**page, "activity": s.agent.activity["text"], "paused": db.get("paused", False),
                "blockers": list(s.agent.blockers.values())}

    @app.get("/api/actions/choices", dependencies=private)
    def action_choices() -> dict[str, Any]:
        return s.actions.choices()

    @app.get("/api/action/{aid}/exchange", dependencies=private)
    def exchange(aid: int) -> dict[str, Any]:
        """What one request sent to a model, and the answer, word for word."""
        found = s.actions.exchange(aid)
        if found is None:
            raise HTTPException(404, "The text of this request is no longer kept.")
        return found

    @app.get("/api/queue", dependencies=private)
    def queue(person_id: PersonQuery = None, q: str = Query("", max_length=200),
              limit: int = Query(5, ge=1, le=1000)) -> dict[str, Any]:
        """The searches and leads the agent has yet to run, soonest first."""
        words = q.strip().casefold()
        jobs = [x for x in s.agent.queue() if (not person_id or x["person_id"] == person_id)
                and words in x["label"].casefold()]
        return {"jobs": jobs[:limit], "total": len(jobs), "held": s.agent.held_back() if jobs else ""}

    # Trees ------------------------------------------------------------------------------

    def add_person(c: Any, body: PersonIn, source: str = "Entered by you", record_person: int | None = None) -> int:
        if not (body.given.strip() or body.surname.strip()):
            raise HTTPException(422, "Give at least one name.")
        living = "no" if body.death_date or body.death_place else body.living
        pid = c.insert("person", given=body.given.strip(), surname=body.surname.strip(), sex=body.sex, living=living,
                       status="confirmed", origin="you", created_at=now())
        for kind in ("birth", "death"):
            date, place = getattr(body, f"{kind}_date").strip(), getattr(body, f"{kind}_place").strip()
            if date or place:
                check_date(date)
                c.insert("fact", person_id=pid, type=kind, date=date, place=place, source=source,
                         status="confirmed", record_person_id=record_person)
        return pid

    def check_date(date: str) -> None:
        if date:
            try:
                parse_date(date)
            except DateParseError as exc:
                raise HTTPException(422, f"The date “{date}” was not understood. Try 12 Mar 1842, 1842 or "
                                         "abt 1842.") from exc

    def recheck(person_id: int) -> None:
        with db.tx() as conn:
            conn.execute("DELETE FROM comparison WHERE person_id = ?", (person_id,))
        s.agent.tidy()  # at once, also while the agent is paused
        s.agent.wake()

    @app.get("/api/trees", dependencies=private)
    def trees() -> list[dict[str, Any]]:
        result = []
        for t in db.all("SELECT * FROM tree ORDER BY active DESC, name"):
            config = s.settings.get()
            found = tree.slots(db, config.generations, t["root_id"], config.check_known)[1:] if t["root_id"] else []
            result.append({**dict(t), "treeId": t["uid"], "root": person_name(t["root_id"]),
                           "people": len(tree.members(db, t["root_id"])),
                           "slots": {k: sum(x.state == k for x in found) for k in ("settled", "open", "missing")}})
        return result

    @app.post("/api/trees", dependencies=private)
    def new_tree(body: TreeIn) -> dict[str, Any]:
        """Start a tree with someone new, or with someone already in the registry."""
        if (body.person_id is None) == (body.person is None):
            raise HTTPException(422, "Choose one starting person.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "tree", "") as c:
            pid = body.person_id or add_person(c, body.person)  # type: ignore[arg-type]
            name = body.name.strip() or f"{person_name(pid)}’s family"
            tid = tree.create(c, name, pid, activate=body.activate)
            c.conn.execute("UPDATE event SET message = ?, person_id = ? WHERE id = ?",
                           (f"Started the tree “{name}” with {person_name(pid)}", pid, c.event_id))
        s.agent.wake()
        return {"id": tid, "treeId": tree_uid(tid), "person_id": pid}

    def load_file(content: bytes, label: str, name: str) -> dict[str, Any]:
        with db.change("you", "tree", f"Imported {label}") as c:
            result = gedcom.import_file(db, c, content)
            result["id"] = tree.create(c, name, None)
            result["treeId"] = tree_uid(result["id"])
        ids = result.pop("ids")
        return result | {"first": [{"id": i, "name": person_name(i), "life": life(i)} for i in ids[:50]]}

    @app.post("/api/trees/import", dependencies=private)
    def import_file(file: Annotated[UploadFile, File()], name: Annotated[str, Form()] = "") -> dict[str, Any]:
        content = file.file.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, "That file is too large.")
        path = Path(file.filename or "a family file")
        return load_file(content, path.name, name or path.stem)

    @app.post("/api/trees/sample", dependencies=private)
    def sample() -> dict[str, Any]:
        data = (HERE / "samples" / "kennedy.ged").read_bytes()
        made = load_file(data, "the Kennedy sample family", "Kennedy sample")
        pid = next(p["id"] for p in made["first"] if p["name"] == "John Fitzgerald Kennedy")
        with db.tx() as conn:
            conn.execute("UPDATE tree SET root_id = ? WHERE id = ?", (pid, made["id"]))
        s.agent.wake()
        return {"id": made["id"], "treeId": made["treeId"], "person_id": pid}

    @app.patch("/api/tree/{tid}", dependencies=private)
    def edit_tree(tid: TreePath, body: TreeEdit) -> dict[str, bool]:
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        name = (body.name or t["name"]).strip()
        if body.root_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.root_id)
        done = [f"Renamed the tree “{t['name']}” to “{name}”"] if name != t["name"] else []
        if body.root_id is not None and body.root_id != t["root_id"]:
            done.append(f"Chose {person_name(body.root_id)} as the starting person of “{name}”")
        if body.active and not t["active"]:
            done.append(f"Made “{name}” the active tree")
        if done:
            with db.change("you", "tree", ". ".join(done), person_id=body.root_id) as c:
                c.conn.execute("UPDATE tree SET name = ?, root_id = coalesce(?, root_id) WHERE id = ?",
                               (name, body.root_id, tid))
                if body.active:
                    tree.set_active(c, tid)
            s.agent.wake()
        return {"ok": True}

    @app.delete("/api/tree/{tid}", dependencies=private)
    def delete_tree(tid: TreePath) -> dict[str, bool]:
        """Remove a tree. Its people and artifacts stay in the registry for other trees to use."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        with db.change("you", "tree", f"Deleted the tree “{t['name']}”. Its people and records were kept") as c:
            c.conn.execute("DELETE FROM tree WHERE id = ?", (tid,))
            rest = db.one("SELECT id FROM tree ORDER BY id DESC LIMIT 1")
            if t["active"] and rest:
                tree.set_active(c, rest["id"])
        s.agent.wake()
        return {"ok": True}

    def life(person_id: int) -> str:
        return years_lived(tree.known(db, person_id))

    def years_lived(info: tree.Known) -> str:
        def show(span: tuple[int | None, int | None]) -> str:
            low, high = span[0] or span[1], span[1] or span[0]
            return "" if low is None or high is None else str(low) if low == high else f"c. {(low + high) // 2}"
        born, died = show(info.birth), show(info.death)
        return f"{born}–{died}" if born and died else f"b. {born}" if born else f"d. {died}" if died else ""

    @app.get("/api/tree/{tid}", dependencies=private)
    def get_tree(tid: TreePath, person_id: PersonQuery = None) -> dict[str, Any]:
        """Everyone around a tree's starting person, or around anyone else the user is looking from: ancestors, the
        relatives beside and below them, and what ties them together. The screen decides how to draw them."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        base = person_id or t["root_id"]
        if base:
            row("SELECT 1 FROM person WHERE id = ?", base)
        everyone = tree.members(db, base)
        states = {r["person_id"]: r["state"] for r in db.all("SELECT person_id, state FROM research")}
        check = s.settings.get().check_known
        links = [{"a": k["parent_id"], "b": k["child_id"], "role": k["role"], "status": k["status"],
                  "strength": k["strength"], "settled": tree.is_settled(k, check), "origin": tree.origin(db, k)}
                 for k in db.all("SELECT * FROM parent_link")]
        beyond = {r["b"] for r in links if r["b"] in everyone and r["a"] not in everyone}

        def ties(rows: list[Any]) -> list[dict[str, Any]]:
            return [dict(r) for r in rows if r["a"] in everyone and r["b"] in everyone]

        found, guesses = [], review.estimates()
        for p in db.all("SELECT id, uid, given, surname, sex, status FROM person ORDER BY id"):
            if p["id"] in everyone:
                info = tree.known(db, p["id"])
                found.append((info.birth_year or 9999, p["id"], {
                    "id": p["id"], "personId": p["uid"], "name": full(p["given"], p["surname"]), "sex": p["sex"],
                    # Set only when both surnames are known, so a card can show one above the other.
                    "married": full(p["given"], info.married[0]) if p["surname"] and info.married else "",
                    "surname": p["surname"], "life": years_lived(info), "status": p["status"],
                    "estimate": next((x.text for x in guesses.get(p["id"], []) if x.type == "birth"), ""),
                    "research": states.get(p["id"], ""),
                    "beyond": p["id"] in beyond}))  # has parents who are drawn only when looking from them
        root = {"id": t["root_id"], "name": person_name(t["root_id"])} if t["root_id"] else None
        return {"tree": shown_tree(t), "root": root,
                "base": base, "generations": s.settings.get().generations,
                "people": [x[2] for x in sorted(found, key=lambda x: x[:2])],  # eldest first
                "links": ties(links), "couples": ties(db.all("SELECT a_id AS a, b_id AS b FROM couple ORDER BY id")),
                "kin": ties(db.all("SELECT a_id AS a, type, b_id AS b FROM kin ORDER BY id"))}

    @app.get("/api/tree/{tid}/suggestions", dependencies=private)
    def suggested(tid: TreePath, person_id: PersonQuery = None) -> list[dict[str, Any]]:
        """People found in records who belong beside those the tree page shows, but are not in the tree."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        return [{**x, "alike": [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)}
                                for i in x["alike"]],
                 "proposed": [{**k, "name": person_name(k["person_id"])} for k in x["proposed"]]}
                for x in suggestions.find(db, person_id or t["root_id"])]

    @app.post("/api/tree/{tid}/suggestions/{rid}/dismiss", dependencies=private)
    def dismiss_suggestion(tid: TreePath, rid: int, person_id: PersonQuery = None) -> dict[str, bool]:
        """Never suggest this person beside these relatives again."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        one = next((x for x in suggestions.find(db, person_id or t["root_id"]) if x["id"] == rid), None)
        if one is None:
            raise HTTPException(404, "That no longer exists.")
        with db.change("you", "edit", f"Turned down adding {full(one['given'], one['surname'])} to the tree",
                       person_id=one["proposed"][0]["person_id"], artifact_id=one["records"][0]["artifact_id"]) as c:
            suggestions.pass_over(c, one)
        return {"ok": True}

    @app.post("/api/people", dependencies=private)
    def add_relative(body: RelativeIn) -> dict[str, Any]:
        """Add someone from the tree itself, with what they are to people already in it."""
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "edit", "") as c:
            pid: int = add_person(c, body.person) if body.person else body.person_id  # type: ignore[assignment]
            relatives.relate(db, c, pid, [(r.type, r.person_id) for r in body.relations])
            to = person_name(body.relations[0].person_id)
            c.conn.execute("UPDATE event SET message = ?, person_id = ? WHERE id = ?",
                           (f"Added {person_name(pid)}, a relative of {to}" if body.person else
                            f"Tied {person_name(pid)} to {to}", pid, c.event_id))
        for x in {pid, *(r.person_id for r in body.relations)}:
            recheck(x)
        return {"person_id": pid, "personId": public_id(pid), "name": person_name(pid)}

    @app.get("/api/people", dependencies=private)
    def people(q: str = "", limit: int = Query(100, le=500)) -> dict[str, Any]:
        like = "%" + "%".join(q.split()) + "%"
        rows = db.all("SELECT * FROM person WHERE given || ' ' || surname LIKE ? OR surname || ' ' || given LIKE ? "
                      "ORDER BY surname, given LIMIT ?", like, like, limit)
        belongs: dict[int, list[str]] = {}
        for t in db.all("SELECT name, root_id FROM tree ORDER BY name"):
            for i in tree.members(db, t["root_id"]):
                belongs.setdefault(i, []).append(t["name"])
        return {"people": [{"id": p["id"], "personId": p["uid"], "name": full(p["given"], p["surname"]),
                            "status": p["status"], "life": life(p["id"]), "trees": belongs.get(p["id"], []),
                            "artifacts": db.value("SELECT count(DISTINCT artifact_id) FROM artifact_person "
                                                  "WHERE person_id = ?", p["id"])} for p in rows],
                "total": db.value("SELECT count(*) FROM person")}

    @app.get("/api/people/alike", dependencies=private)
    def alike(given: str = "", surname: str = "", birth_date: str = "") -> list[dict[str, Any]]:
        """People already here who may be the one being typed in."""
        born = years(birth_date)[0]
        result = []
        for p in db.all("SELECT id, given, surname FROM person WHERE given != '' AND surname != ''"):
            if given.strip() and surname.strip() and same_name((given, surname), (p["given"], p["surname"])):
                theirs = tree.known(db, p["id"]).birth_year
                if not born or not theirs or abs(born - theirs) <= 3:
                    result.append({"id": p["id"], "name": full(p["given"], p["surname"]), "life": life(p["id"])})
        return result[:10]

    def life_told(pid: int, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What can be said of someone's life in general: each subject with its choices, and what the tree has on it."""
        used = [f for f in facts if not f["set_aside"]]
        couples = db.all("SELECT CASE WHEN a_id = ?1 THEN b_id ELSE a_id END AS o, date, place FROM couple "
                         "WHERE a_id = ?1 OR b_id = ?1", pid)
        have = {
            "marriage": [person_name(k["o"]) for k in couples],
            "children": [person_name(r[0]) for r in db.all(
                "SELECT child_id FROM parent_link WHERE parent_id = ?", pid)],
            "siblings": [person_name(r["person_id"]) for r in relatives.relatives(db, pid)
                         if r["type"] in ("sibling_of", "half_sibling_of", "shares_parent")]}

        def told(kinds: set[str] | tuple[str, ...]) -> list[str]:
            return [", ".join(v for v in (f["date"], f["value"], f["place"]) if v) or f["type"] for f in used
                    if f["type"] in kinds]

        def short(found: list[str]) -> str:
            return "; ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")

        def against(c: stated.Choice, topic: str) -> str:
            """What the tree has that this would contradict."""
            found = told(c.denies)
            if c.type == "partner, never married":
                found += [person_name(k["o"]) for k in couples if k["date"] or k["place"]]
            elif c.type in stated.NONE.get(topic, ()):
                found += have[topic]
            return short(found)

        return [{"id": t.id, "label": t.label, "after_death": t.after_death,
                 "have": short(have[t.id] if t.id in have else told({"immigration", "naturalization"} if
                                                                    t.id == "immigration" else {t.id})),
                 "held": next((f["type"] for f in used if stated.TOPIC.get(f["type"]) is t), ""),
                 "choices": [{"type": c.type, "label": c.label, "text": c.text, "effect": c.effect,
                              "against": against(c, t.id)} for c in t.choices]} for t in stated.TOPICS]

    @app.get("/api/person/{pid}", dependencies=private)
    def person(pid: PersonPath) -> dict[str, Any]:
        p = row("SELECT * FROM person WHERE id = ?", pid)
        facts = [dict(f) for f in db.all(
            "SELECT f.*, r.artifact_id, rp.quote FROM fact f LEFT JOIN record_person rp ON rp.id = f.record_person_id "
            "LEFT JOIN reading r ON r.id = rp.reading_id WHERE f.person_id = ? ORDER BY f.id", pid)]
        check = s.settings.get().check_known
        links = [{**dict(k), "settled": tree.is_settled(k, check), "origin": tree.origin(db, k),
                  "name": person_name(k["parent_id"]), "personId": public_id(k["parent_id"]),
                  "life": life(k["parent_id"])}
                 for k in db.all("SELECT * FROM parent_link WHERE child_id = ? ORDER BY role", pid)]
        research = db.one("SELECT * FROM research WHERE person_id = ?", pid)
        return {**dict(p), "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
                "facts": facts, "estimates": told(review.estimates().get(pid, [])),
                "artifacts": [dict(a) for a in db.all(
                    "SELECT a.id, a.asset_id, a.title, a.source, a.mime, a.kind, group_concat(x.role) AS roles "
                    "FROM artifact_person x JOIN artifact a ON a.id = x.artifact_id WHERE x.person_id = ? "
                    "GROUP BY a.id ORDER BY a.id", pid)],
                "trees": [{"id": t["id"], "treeId": t["uid"], "name": t["name"], "active": t["active"]}
                          for t in db.all("SELECT * FROM tree ORDER BY name") if pid in tree.members(db, t["root_id"])],
                "names": [dict(n) for n in db.all("SELECT * FROM person_name WHERE person_id = ?", pid)],
                "parents": links, "is_root": db.one("SELECT 1 FROM tree WHERE root_id = ?", pid) is not None,
                "maybe_living": tree.maybe_living(db, pid),
                "off_limits": tree.off_limits(db, pid),
                "stated": life_told(pid, facts),
                "conflicts": [{"title": x.title, "key": x.key if x.pick else "", "case": x.case}
                              for x in review.conflicts("all") if pid in x.people],
                "relatives": [{**x, "name": person_name(x["person_id"]), "personId": public_id(x["person_id"]),
                               "life": life(x["person_id"])}
                              for x in [*relatives.relatives(db, pid), *deductions.accepted(db, pid)]],
                "children": [{"id": r["child_id"], "personId": public_id(r["child_id"]),
                              "name": person_name(r["child_id"]), "life": life(r["child_id"]),
                              "with": [k["parent_id"] for k in tree.parents(db, r["child_id"]).values()
                                       if k["parent_id"] != pid]} for r in db.all(
                    "SELECT child_id FROM parent_link WHERE parent_id = ?", pid)],
                "spouses": [{"id": r["o"], "personId": public_id(r["o"]), "name": person_name(r["o"]),
                             "life": life(r["o"]), "couple": r["id"], "date": r["date"], "place": r["place"]}
                            for r in db.all("SELECT id, date, place, CASE WHEN a_id = ?1 THEN b_id ELSE a_id END AS o "
                                            "FROM couple WHERE a_id = ?1 OR b_id = ?1", pid)],
                "research": dict(research) if research else None,
                "claims": len(proposals.open_claims(db, pid, check))}

    @app.delete("/api/person/{pid}", dependencies=private)
    def delete_person(pid: PersonPath) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if t := db.one("SELECT name FROM tree WHERE root_id = ?", pid):
            raise HTTPException(422, f"They are the starting person of “{t['name']}”. Change that first.")
        if db.one("SELECT 1 FROM parent_link WHERE parent_id = ? AND status = 'provisional'", pid):
            raise HTTPException(422, "They are here because a record suggests them as a parent. "
                                     "Reject that on their child’s question instead.")
        with db.change("you", "edit", f"Deleted {person_name(pid)}") as c:
            c.delete_person(pid)
        return {"ok": True}

    @app.patch("/api/person/{pid}", dependencies=private)
    def edit_person(pid: PersonPath, body: PersonEdit) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        changes = {k: v.strip() if isinstance(v, str) else int(v)
                   for k, v in body.model_dump(exclude_none=True, exclude={"stated"}).items()}
        chosen = [stated.TOPIC[k].id for k, on in body.stated.items() if on and k in stated.TOPIC]
        if set(body.stated) - set(stated.KINDS) or len(chosen) != len(set(chosen)):
            raise HTTPException(422, "Choose one from the list.")
        held = {f["type"]: f["id"] for f in db.all(
            "SELECT id, type FROM fact WHERE person_id = ? AND set_aside = 0", pid) if f["type"] in stated.KINDS}
        # A choice takes the place of the one before it on the same subject.
        say = {k: False for k in held if stated.TOPIC[k].id in chosen} | body.stated
        said = {kind: on for kind, on in say.items() if on != (kind in held)}
        vital: dict[str, dict[str, Any]] = {
            kind: {k: changes.pop(f"{kind}_{k}") for k in ("date", "place") if f"{kind}_{k}" in changes}
            for kind in ("birth", "death")}
        if changes or said or any(vital.values()):
            message = f"Edited {person_name(pid)}"
            if said and not changes and not any(vital.values()):
                message = f"{person_name(pid)}: " + "; ".join(
                    f"{'entered' if on else 'took back'} “{stated.spoken(kind)}”" for kind, on in said.items())
            if set(changes) == {"research_living"}:
                message = (f"Allowed research on {person_name(pid)}, who is not known to have died"
                           if body.research_living else f"Stopped research on {person_name(pid)}, who may be living")
            with db.change("you", "edit", message, person_id=pid) as c:
                for kind, given in vital.items():
                    if given:
                        set_vital(c, pid, kind, given)
                for kind, on in said.items():
                    if on:
                        c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you")
                    else:
                        c.delete("fact", held[kind])
                if any(vital["death"].values()):
                    changes["living"] = "no"
                if changes:
                    c.update("person", pid, **changes)
            recheck(pid)
        return {"ok": True}

    def set_vital(c: Any, pid: int, kind: str, given: dict[str, str]) -> None:
        """Set the birth or death shown for someone."""
        check_date(given.get("date", ""))
        old = db.one("SELECT * FROM fact WHERE person_id = ? AND type = ? AND set_aside = 0 ORDER BY "
                     "CASE status WHEN 'confirmed' THEN 0 WHEN 'imported' THEN 1 ELSE 2 END, id", pid, kind)
        if old is None:
            if any(given.values()):
                c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you", **given)
            return
        if all(old[k] == v for k, v in given.items()):
            return
        change_fact(c, old, {**given, "source": "Entered by you"})

    def change_fact(c: Any, old: Any, new: dict[str, str]) -> int:
        """Change a fact. One taken from a record is evidence, so it is set aside and yours is entered beside it."""
        if old["status"] == "provisional":
            raise HTTPException(422, f"The {old['type']} is only suggested, by {old['source'] or 'a record'}. Approve "
                                     "or reject the suggestion first.")
        told = {k: old[k] for k in ("date", "place", "value")} | {k: v for k, v in new.items() if k != "source"}
        given = any(told.values())
        if old["record_person_id"] or old["proposal_id"]:
            if told == {k: old[k] for k in told}:
                return old["id"]
            c.update("fact", old["id"], set_aside=1)
            source = new.get("source", "")
            return c.insert("fact", person_id=old["person_id"], type=old["type"], status="confirmed", **told,
                            source=source if source and source != old["source"] else "Entered by you") if given else 0
        if not given:
            c.delete("fact", old["id"])
            return 0
        c.update("fact", old["id"], status="confirmed", **new)
        return old["id"]

    @app.post("/api/person/{pid}/facts", dependencies=private)
    def add_fact(pid: PersonPath, body: FactIn) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.type not in FACT_TYPES:
            raise HTTPException(422, "Choose a kind of fact from the list.")
        given = {k: v.strip() for k, v in body.model_dump().items()}
        if not (given["date"] or given["place"] or given["value"]):
            raise HTTPException(422, "Give a date, a place or a detail.")
        check_date(given["date"])
        with db.change("you", "edit", f"Added a fact for {person_name(pid)}: {body.type}", person_id=pid) as c:
            fact = c.insert("fact", person_id=pid, status="confirmed",
                            **{**given, "source": given["source"] or "Entered by you"})
        recheck(pid)
        return {"id": fact}

    @app.delete("/api/fact/{fid}", dependencies=private)
    def delete_fact(fid: int) -> dict[str, bool]:
        f = row("SELECT * FROM fact WHERE id = ?", fid)
        with db.change("you", "edit", f"Removed a fact from {person_name(f['person_id'])}: "
                                      f"{stated.spoken(f['type']).lower()}",
                       person_id=f["person_id"]) as c:
            c.delete("fact", fid)
        recheck(f["person_id"])
        return {"ok": True}

    @app.patch("/api/fact/{fid}", dependencies=private)
    def edit_fact(fid: int, body: FactEdit) -> dict[str, bool]:
        """Correct a fact, set it aside, or go by it again."""
        f = row("SELECT * FROM fact WHERE id = ?", fid)
        new = {k: v.strip() for k, v in body.model_dump(exclude_none=True, exclude={"set_aside"}).items()}
        if new:
            if f["type"] in stated.KINDS:
                raise HTTPException(422, "There is nothing to change about this. Remove it if it is not so.")
            if not any({k: new.get(k, f[k]) for k in ("date", "place", "value")}.values()):
                raise HTTPException(422, "Give a date, a place or a detail. To take the fact away, choose Remove.")
            if new.get("date", f["date"]) != f["date"]:  # one from a file or a record may be in words
                check_date(new["date"])
            with db.change("you", "edit", f"Changed a fact of {person_name(f['person_id'])}: {f['type']}",
                           person_id=f["person_id"]) as c:
                change_fact(c, f, new)
            recheck(f["person_id"])
            return {"ok": True}
        if body.set_aside is not None and bool(f["set_aside"]) != body.set_aside:
            what = f"“{stated.spoken(f['type'])}” of {person_name(f['person_id'])} " \
                   f"from {f['source'] or 'an unnamed source'}"
            with db.change("you", "edit", f"{'Set aside' if body.set_aside else 'Went back to using'} {what}",
                           person_id=f["person_id"]) as c:
                c.update("fact", fid, set_aside=int(body.set_aside))
            recheck(f["person_id"])
        return {"ok": True}

    @app.post("/api/person/{pid}/marriage", dependencies=private)
    def add_marriage(pid: PersonPath, body: MarriageIn) -> dict[str, int]:
        """Record a marriage, to someone in the tree or someone new."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id == pid:
            raise HTTPException(422, "Choose someone else.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        date, place = body.date.strip(), body.place.strip()
        check_date(date)
        with db.change("you", "edit", "", person_id=pid) as c:
            other: int = add_person(c, body.person) if body.person else body.person_id  # type: ignore[assignment]
            relatives.relate(db, c, pid, [("spouse_of", other)])
            pair = db.need("SELECT * FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", pid,
                           other)
            if date or place:
                c.update("couple", pair["id"], date=date, place=place)
            c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                           (f"Entered the marriage of {person_name(pid)} and {person_name(other)}", c.event_id))
        for x in (pid, other):
            recheck(x)
        return {"person_id": other}

    @app.patch("/api/couple/{kid}", dependencies=private)
    def edit_marriage(kid: int, body: MarriageEdit) -> dict[str, bool]:
        k = row("SELECT * FROM couple WHERE id = ?", kid)
        if body.date.strip() != k["date"]:
            check_date(body.date.strip())
        with db.change("you", "edit", f"Changed the marriage of {person_name(k['a_id'])} and {person_name(k['b_id'])}",
                       person_id=k["a_id"]) as c:
            c.update("couple", kid, date=body.date.strip(), place=body.place.strip())
        for x in (k["a_id"], k["b_id"]):
            recheck(x)
        return {"ok": True}

    @app.delete("/api/couple/{kid}", dependencies=private)
    def delete_marriage(kid: int) -> dict[str, bool]:
        k = row("SELECT * FROM couple WHERE id = ?", kid)
        with db.change("you", "edit", f"Removed the marriage of {person_name(k['a_id'])} and {person_name(k['b_id'])}",
                       person_id=k["a_id"]) as c:
            conflicts.part(db, c, k)
        for x in (k["a_id"], k["b_id"]):
            recheck(x)
        return {"ok": True}

    @app.post("/api/person/{pid}/names", dependencies=private)
    def add_name(pid: PersonPath, body: NameIn) -> dict[str, int]:
        """Another name they went by. Searches and comparisons with records use it."""
        p = row("SELECT * FROM person WHERE id = ?", pid)
        given, surname = body.given.strip() or p["given"], body.surname.strip() or p["surname"]
        if (given, surname) == (p["given"], p["surname"]):
            raise HTTPException(422, "Give a name that differs from the one they have.")
        with db.change("you", "edit", f"Added another name of {person_name(pid)}: {full(given, surname)}",
                       person_id=pid) as c:
            made = c.insert("person_name", person_id=pid, given=given, surname=surname, kind=body.kind)
        recheck(pid)
        return {"id": made}

    @app.delete("/api/name/{nid}", dependencies=private)
    def delete_name(nid: int) -> dict[str, bool]:
        n = row("SELECT * FROM person_name WHERE id = ?", nid)
        with db.change("you", "edit", f"Removed another name of {person_name(n['person_id'])}: "
                                      f"{full(n['given'], n['surname'])}", person_id=n["person_id"]) as c:
            c.delete("person_name", nid)
        recheck(n["person_id"])
        return {"ok": True}

    @app.post("/api/person/{pid}/parent", dependencies=private)
    def add_parent(pid: PersonPath, body: ParentIn) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.role in tree.parents(db, pid):
            raise HTTPException(409, f"There is already a {body.role} here. Remove that link first.")
        body.sex = "M" if body.role == "father" else "F"
        with db.change("you", "edit", f"Added {full(body.given, body.surname)} as the {body.role} of "
                                      f"{person_name(pid)}", person_id=pid) as c:
            parent = add_person(c, body)
            tree.link_parent(db, c, pid, parent, body.role, status="confirmed")
            for p in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", pid):
                proposals.refresh(db, c, p["id"])
        recheck(pid)
        return {"person_id": parent}

    @app.delete("/api/link/{lid}", dependencies=private)
    def delete_link(lid: int) -> dict[str, bool]:
        k = row("SELECT * FROM parent_link WHERE id = ?", lid)
        with db.change("you", "edit", f"Removed {person_name(k['parent_id'])} as the {k['role']} of "
                                      f"{person_name(k['child_id'])}", person_id=k["child_id"]) as c:
            proposals.remove_link(db, c, k)
        s.agent.wake()
        return {"ok": True}

    @app.delete("/api/kin/{kid}", dependencies=private)
    def delete_kin(kid: int) -> dict[str, bool]:
        k = row("SELECT * FROM kin WHERE id = ?", kid)
        with db.change("you", "edit", f"Removed the relationship between {person_name(k['a_id'])} and "
                                      f"{person_name(k['b_id'])}", person_id=k["a_id"]) as c:
            c.delete("kin", kid)
        s.agent.wake()
        return {"ok": True}

    # Cases ------------------------------------------------------------------------------

    @app.get("/api/cases", dependencies=private)
    def cases(trees: Literal["active", "all"] = "active") -> list[dict[str, Any]]:
        """One case for each person whose parents are, or were, in question."""
        here, doubted, check = tree_people(trees), set(reopen.waiting(db)), s.settings.get().check_known
        result = []
        for p in db.all("SELECT p.*, r.state, r.reason, r.worked_at FROM person p LEFT JOIN research r "
                        "ON r.person_id = p.id WHERE r.person_id NOT NULL OR EXISTS "
                        "(SELECT 1 FROM proposal x WHERE x.child_id = p.id AND x.status != 'withdrawn')"):
            if here is not None and p["id"] not in here:
                continue
            claims = db.all("SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' ORDER BY id", p["id"])
            still = [c for c in claims if c["status"] == "pending" and not proposals.moot(db, c, check)]
            shown = next((c for c in claims if c["status"] == "approved"), None) or next(iter(still), None)
            ruling = db.one("SELECT verdict FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1",
                            shown["id"]) if shown else None
            result.append({
                "person_id": p["id"], "name": full(p["given"], p["surname"]), "life": life(p["id"]),
                "state": p["state"] or "", "reason": p["reason"] or "", "worked_at": p["worked_at"] or "",
                "pending": len(still), "settled": not tree.sought(db, p["id"], check), "claims": len(claims),
                "claim": proposals.named(shown) if shown else "", "strength": shown["strength"] if shown else "",
                "decided": bool(shown and shown["status"] == "approved"), "doubted": p["id"] in doubted,
                "ruling": ruling["verdict"] if ruling else "",
                "on_appeal": any(proposals.open_appeal(db, c["id"]) for c in claims if c["status"] != "denied")})
        return sorted(result, key=lambda c: (not c["doubted"], not c["pending"], c["decided"], -c["person_id"]))

    @app.get("/api/case/{pid}", dependencies=private)
    def case(pid: PersonPath) -> dict[str, Any]:
        p = row("SELECT * FROM person WHERE id = ?", pid)
        research = db.one("SELECT * FROM research WHERE person_id = ?", pid)

        def every(sql: str) -> list[dict[str, Any]]:
            return [dict(x) for x in db.all(sql, pid)]

        return {
            "person_id": pid, "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
            "sought": tree.sought(db, pid, s.settings.get().check_known), "parents": [
                {"role": k["role"], "name": person_name(k["parent_id"]), "personId": public_id(k["parent_id"]),
                 "status": k["status"], "origin": tree.origin(db, k)} for k in tree.parents(db, pid).values()],
            "research": dict(research) if research else None, "maybe_living": tree.maybe_living(db, pid),
                "off_limits": tree.off_limits(db, pid),
            "searches": every("SELECT source, description, results, searched_at FROM search WHERE person_id = ? "
                              "ORDER BY searched_at DESC LIMIT 100"),
            "leads": every("SELECT id, title, url, source, status, artifact_id FROM lead WHERE person_id = ? "
                           "ORDER BY id DESC LIMIT 100"),
            "requests": every("SELECT id, source, title, status FROM request WHERE person_id = ? ORDER BY id"),
            "review": strategy.details(db, pid), "circle": circle.shown(db, tree.known(db, pid)),
            "candidates": candidates.shown(candidates.find(db, tree.known(db, pid))),
            "examined": every("SELECT a.id, a.asset_id, a.title, c.outcome, c.detail FROM comparison c JOIN reading r "
                              "ON r.id = c.reading_id JOIN artifact a ON a.id = r.artifact_id WHERE c.person_id = ? "
                              "AND c.outcome != 'silent' ORDER BY a.id DESC LIMIT 200"),
            "claims": [{**compared(x["id"]), "doubt": reopen.standing(db, x["id"]),
                        "moot": proposals.moot(db, x, s.settings.get().check_known)} for x in db.all(
                "SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' "
                "ORDER BY status = 'denied', status = 'pending', id", pid)]}

    def compared(proposal_id: int) -> dict[str, Any]:
        """A claim, with the tree beside what its records say."""
        p = proposals.details(db, proposal_id)
        return {**p, "lines": waiting.claim_lines(db, p)}

    @app.get("/api/proposal/{pid}", dependencies=private)
    def get_proposal(pid: int) -> dict[str, Any]:
        return {**compared(pid), "doubt": reopen.standing(db, pid)}

    @app.post("/api/proposal/{pid}/approve", dependencies=private)
    def approve(pid: int, body: Approval) -> dict[str, Any]:
        before = latest()
        proposals.approve(db, pid, body.corrections, replace=body.replace)
        s.agent.tidy()
        s.agent.wake()
        return decided(before)

    @app.post("/api/proposal/{pid}/deny", dependencies=private)
    def deny(pid: int, body: Denial) -> dict[str, Any]:
        before = latest()
        proposals.deny(db, pid, body.reason)
        s.agent.wake()
        return decided(before)

    @app.post("/api/proposal/{pid}/keep", dependencies=private)
    def keep(pid: int) -> dict[str, Any]:
        """Stand by parents you approved, although something new speaks against them."""
        before = latest()
        reopen.keep(db, pid)
        return decided(before)

    @app.post("/api/proposal/{pid}/reopen", dependencies=private)
    def open_again(pid: int) -> dict[str, Any]:
        """Take back an approval that is in doubt, so that the case is heard and decided again."""
        before = latest()
        reopen.reopen(db, pid)
        s.agent.wake()
        return decided(before)

    @app.post("/api/proposal/{pid}/appeal", dependencies=private)
    def file_appeal(pid: int, body: Appeal) -> dict[str, bool]:
        proposals.appeal(db, pid, body.grounds)
        s.agent.wake()
        return {"ok": True}

    @app.delete("/api/proposal/{pid}/appeal", dependencies=private)
    def withdraw_appeal(pid: int) -> dict[str, bool]:
        proposals.withdraw_appeals(db, [row("SELECT * FROM proposal WHERE id = ?", pid)])
        return {"ok": True}

    def on_appeal(trees: str) -> list[Any]:
        here = tree_people(trees)
        return [p for p in proposals.appealed(db) if here is None or p["child_id"] in here]

    @app.get("/api/appeals", dependencies=private)
    def appeals(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        """How many older rulings could be appealed together, and how many appeals are waiting."""
        check = s.settings.get().check_known
        return {"older": len(proposals.older(db, tree_people(trees), check)), "waiting": len(on_appeal(trees))}

    @app.post("/api/appeals", dependencies=private)
    def appeal_older(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        filed = proposals.appeal_older(db, tree_people(trees), s.settings.get().check_known)
        s.agent.wake()
        return {"filed": filed}

    @app.delete("/api/appeals", dependencies=private)
    def withdraw_appeals(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        return {"withdrawn": proposals.withdraw_appeals(db, on_appeal(trees))}

    # Other questions ----------------------------------------------------------------------

    def all_questions(trees: str) -> dict[int, list[questions.Question]]:
        """Everyone who is asked about, with their questions."""
        asked = dict(s.agent.questions())
        for t in db.all("SELECT root_id FROM tree WHERE active = 0") if trees == "all" else []:
            for x in questions.people(db, s.settings.get().generations, t["root_id"]):
                if x not in asked:
                    asked[x] = questions.of(db, x)
        return asked

    @app.get("/api/questions", dependencies=private)
    def get_questions(trees: Literal["active", "all"] = "active") -> list[dict[str, Any]]:
        """The cases about births, deaths, homes, brothers and sisters, and marriages, by person."""
        asked = all_questions(trees)
        return [{"person_id": x, "name": person_name(x), "life": life(x), "off_limits": tree.off_limits(db, x),
                 "questions": [{"kind": q.kind, "title": q.title, "status": q.status, "known": q.known,
                                "answers": [a.text for a in q.answers], "ruling": q.answers[0].verdict
                                if len(q.answers) == 1 else ""} for q in found]} for x, found in asked.items()]

    @app.get("/api/questions/{pid}", dependencies=private)
    def person_questions(pid: PersonPath) -> dict[str, Any]:
        """Every question about one person. Outside their tree's direct line, nobody works on them until asked to."""
        p = row("SELECT * FROM person WHERE id = ?", pid)
        found, working = questions.of(db, pid), pid in s.agent.questions()
        named = relatives.alike(db, {a.id for q in found if q.kind not in questions.FACTS for a in q.answers})

        def told_of(q: questions.Question, a: questions.Answer) -> dict[str, Any]:
            first = a.findings[0]
            return {"id": a.id, "text": a.text, "strength": a.strength, "verdict": a.verdict, "differs": a.differs,
                    "relation": first.relation, "artifact_id": first.artifact_id, "alike": who(named.get(a.id, [])),
                    "person": None if q.kind in questions.FACTS else waiting.named_as(db, q, a),
                    "findings": [{k: getattr(f, k) for k in ("artifact_id", "title", "made", "text", "quote", "note",
                                                             "stated", "supports", "against", "hearsay")}
                                 for f in a.findings]}

        return {"person_id": pid, "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
                "off_limits": tree.off_limits(db, pid), "working": working,
                "chosen": bool(db.one("SELECT 1 FROM question WHERE person_id = ? AND kind = 'all'", pid)),
                "questions": [{
                    "kind": q.kind, "title": q.title, "status": q.status, "known": q.known, "claimed": q.claimed,
                    "answers": [told_of(q, a) for a in q.answers],
                    "ruling": {k: q.ruling[k] for k in ("justification", "judge", "created_at")} if q.ruling else None,
                    "why_not": "" if q.ruling else q.barred or s.agent.unheard.get((pid, q.kind), ""),
                    "looking": [{"title": w.title, "why": w.why, "years": "–".join(dict.fromkeys(
                        str(y) for y in (w.low, w.high) if y))} for w in q.looking],
                    "closed": {k: q.closed[k] for k in ("note", "created_at")} if q.closed else None} for q in found]}

    @app.post("/api/questions/{pid}", dependencies=private)
    def open_cases(pid: PersonPath, body: CasesOpen) -> dict[str, bool]:
        """Research someone who is not a direct ancestor, or stop."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.open and pid not in (tree_people() or set()):
            raise HTTPException(422, "They are not in the active tree, so the agent cannot work on them.")
        questions.follow(db, pid, body.open)
        s.agent.wake()
        return {"ok": True}

    @app.post("/api/questions/{pid}/{kind}", dependencies=private)
    def decide_question(pid: PersonPath, kind: str, body: QuestionIn) -> dict[str, Any]:
        before = latest()
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.action == "close":
            questions.close(db, pid, kind, body.note)
        elif body.action == "reopen":
            questions.reopen(db, pid, kind)
        else:
            (questions.accept if body.action == "accept" else questions.reject)(db, pid, kind, body.answer)
        recheck(pid)
        return decided(before)

    # Everything that waits ----------------------------------------------------------------

    def waiting_items(page: str, trees: str = "active", about: str = "start") -> list[waiting.Item]:
        w = waiting.Waiting(db, review, check_known=s.settings.get().check_known)
        found: list[waiting.Item] = []
        if page in ("", "cases"):
            found += w.claims(tree_people(trees)) + w.answers(all_questions(trees))
        if page in ("", "conflicts"):
            # Among everything, parents in question are listed once, as the question.
            found += [x for x in w.conflicts(trees) if page or not x.more["href"]]
        if page in ("", "deductions"):
            found += w.deductions(about)
        if page == "leads":
            found += w.lookups(tree_people(trees))
        return found

    @app.get("/api/review", dependencies=private)
    def get_waiting(page: Literal["", "cases", "conflicts", "deductions", "leads"] = "",
                    trees: Literal["active", "all"] = "active",
                    about: Literal["start", "everyone"] = "start") -> dict[str, Any]:
        """Each decision that waits for you, with a sentence on it and how sure the agent is."""
        found = [x.told for x in waiting_items(page, trees, about)]
        people = {x["id"]: x for x in who(sorted({i for x in found for i in (x["person_id"], *x.get("people", []))}))}
        return {"items": [{**x, "person": people[x["person_id"]], "people": [people[i] for i in x.get("people", [])]}
                          for x in found]}

    def carry_out(x: waiting.Item, accept: bool, reason: str) -> list[int]:
        """Approve or reject one of them. Returns whom to compare with the records again."""
        d = x.more
        if x.kind == "parents":
            if accept:
                proposals.approve(db, d["claim"], {})
            else:
                proposals.deny(db, d["claim"], reason)
            return []
        if x.kind == "answer":
            q = next(q for q in questions.of(db, x.person_id) if q.kind == d["question"])
            if not accept or q.kind in questions.FACTS:
                (questions.accept if accept else questions.reject)(db, x.person_id, q.kind, d["answer"])
                return [x.person_id]
            a = next((a for a in q.answers if a.id == d["answer"]), None)
            if a is None:
                raise proposals.DecisionError("This answer has changed or is already decided.")
            new = waiting.named_as(db, q, a)
            add_named_person(a.findings[0].artifact_id, a.id, NamedIn(
                person=PersonIn(**new, living="no" if new["death_date"] else "unknown"),
                relations=[RelationIn(type=a.findings[0].relation, person_id=x.person_id)]))
            return []
        if x.kind == "relationship":
            made = deductions.decide(db, d["a"], d["type"], d["b"], accept)
            return [made.a, made.b]
        raise proposals.DecisionError("Open this one to decide it.")

    @app.post("/api/review", dependencies=private)
    def decide_waiting(body: WaitingIn) -> dict[str, Any]:
        """Decide from a list. Several at once only where the agent is sure and nothing disagrees."""
        if len(body.keys) > 1 and not body.accept:
            raise HTTPException(422, "Reject one at a time.")
        found = {x.key: x for page in body.pages for about in (("everyone", "start") if page == "deductions" else ("",))
                 for x in waiting_items(page, "all", about)}
        done, failed, again = [], [], set()
        # Those closest to the starting person first, because the others build on them.
        for k in sorted(dict.fromkeys(body.keys), key=lambda k: found[k].distance if k in found else waiting.FAR):
            x, before = found.get(k), latest()
            try:
                if x is None:
                    raise proposals.DecisionError("This has changed or is already decided.")
                if len(body.keys) > 1 and not x.quick:
                    raise proposals.DecisionError("This one needs a closer look.")
                again |= set(carry_out(x, body.accept, body.reason))
            except (proposals.DecisionError, HTTPException) as exc:
                failed.append({"key": k, "title": x.title if x else "",
                               "why": exc.detail if isinstance(exc, HTTPException) else str(exc)})
            else:
                done.append({"key": k, "undo": decided(before)["undo"]})
        with db.tx() as conn:
            for person_id in again:
                conn.execute("DELETE FROM comparison WHERE person_id = ?", (person_id,))
        s.agent.tidy()
        s.agent.wake()
        return {"done": done, "failed": failed}

    # Conflicts and deductions -------------------------------------------------------------

    def who(ids: list[int]) -> list[dict[str, Any]]:
        return [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)} for i in ids]

    def help_with(x: conflicts.Conflict) -> dict[str, Any]:
        """The judge's advice on a conflict, the other records that speak to it, and what is being looked for."""
        if x.kind not in advice.ADVISED:
            return {}
        given = advice.standing(db, x)
        why_not = s.agent.unadvised.get(x.key, "")
        looking = advice.wanted(db, x, no_judge=bool(why_not))
        return {"advised": True, "advice": dict(given) if given else None, "why_not": "" if given else why_not,
                "records": advice.witnesses(db, x),
                "looking": [{"person_id": i, "title": w.title, "why": w.why,
                             "years": "–".join(dict.fromkeys(str(y) for y in (w.low, w.high) if y)),
                             "held": tree.off_limits(db, i)} for i, found in looking.items() for w in found]}

    @app.post("/api/conflicts/{key}/record", dependencies=private)
    def use_record(key: str, body: RecordUse) -> dict[str, Any]:
        """Settle a conflict by what another record says."""
        before = latest()
        for person_id in advice.use(db, key, body.reading_id, body.type):
            recheck(person_id)
        return decided(before)

    @app.delete("/api/conflicts/{key}/advice", dependencies=private)
    def ask_judge_again(key: str) -> dict[str, bool]:
        advice.ask_again(db, key)
        s.agent.wake()
        return {"ok": True}

    @app.get("/api/estimates", dependencies=private)
    def get_estimates() -> list[dict[str, Any]]:
        """Likely years for people in the active tree who have no date."""
        here = tree_people() or set()
        return [{**who([i])[0], "estimates": told(found)} for i, found in review.estimates().items() if i in here]

    def told(found: list[Any]) -> list[dict[str, Any]]:
        return [{"type": x.type, "text": x.text, "reasons": x.reasons} for x in found]

    @app.get("/api/conflicts", dependencies=private)
    def get_conflicts(trees: Literal["active", "all"] = "active") -> dict[str, Any]:
        return {"conflicts": [{**vars(x), "people": who(x.people), **help_with(x)} for x in review.conflicts(trees)],
                "fine": [dict(r) for r in db.all("SELECT * FROM settled ORDER BY id DESC")]}

    @app.post("/api/conflicts/{key}", dependencies=private)
    def settle_conflict(key: str, body: SettleIn) -> dict[str, Any]:
        before = latest()
        check_date(body.date.strip())
        for person_id in conflicts.settle(db, key, body.action, kind=body.kind, side_id=body.id,
                                          day=body.date.strip(), place=body.place.strip(), reason=body.reason):
            recheck(person_id)
        return decided(before)

    @app.delete("/api/conflicts/fine/{sid}", dependencies=private)
    def reopen_conflict(sid: int) -> dict[str, bool]:
        conflicts.reopen(db, sid)
        return {"ok": True}

    @app.get("/api/deductions", dependencies=private)
    def get_deductions(about: Literal["start", "everyone"] = "start",
                       limit: int = Query(50, ge=1, le=1000)) -> dict[str, Any]:
        """Conclusions waiting for you, about the starting person or about everyone in the active tree."""
        found, here = review.deductions(about), tree_people() or set()
        decided = [{**dict(d), "premises": json.loads(d["premises"]),
                    "fills": d["status"] == "accepted" and d["type"] in deductions.FILLS}
                   for d in db.all("SELECT * FROM deduction ORDER BY decided_at DESC, id DESC")
                   if {d["a_id"], d["b_id"]} & here]
        return {"start": person_name(tree.root_id(db)), "total": len(found), "decided": decided, "waiting": [
            {"a": x.a, "type": x.type, "b": x.b, "text": x.text, "premises": [p.text for p in x.premises],
             "fills": x.type in deductions.FILLS, "people": who([x.a, x.b])} for x in found[:limit]]}

    @app.post("/api/deductions", dependencies=private)
    def decide_deduction(body: DeductionIn) -> dict[str, Any]:
        before = latest()
        made = deductions.decide(db, body.a, body.type, body.b, body.accept)
        for person_id in (made.a, made.b):
            recheck(person_id)
        return decided(before)

    @app.delete("/api/deductions/{did}", dependencies=private)
    def take_back_deduction(did: int) -> dict[str, bool]:
        deductions.take_back(db, did)
        return {"ok": True}

    # Records ----------------------------------------------------------------------------

    @app.get("/api/artifacts", dependencies=private)
    def artifacts(show: Literal["check", "all", "waiting", "failed"] = "all") -> list[dict[str, Any]]:
        where = {"all": "1", "waiting": "d.status = 'new'", "failed": "d.status = 'failed'",
                 "check": "d.kind = 'record' AND EXISTS (SELECT 1 FROM reading r WHERE r.artifact_id = d.id "
                          "AND r.checked = 0)"}[show]
        return [dict(d) for d in db.all(
            f"SELECT d.*, (SELECT count(*) FROM reading r JOIN record_person p ON p.reading_id = r.id "
            f"WHERE r.artifact_id = d.id) AS people, (SELECT count(*) FROM reading r WHERE r.artifact_id = d.id "
            f"AND r.checked = 0) AS unchecked, (SELECT count(DISTINCT person_id) FROM artifact_person x "
            f"WHERE x.artifact_id = d.id) AS linked FROM artifact d WHERE {where} ORDER BY d.id DESC LIMIT 500")]

    @app.get("/api/inbox", dependencies=private)
    def inbox_files() -> list[dict[str, Any]]:
        """The files still in the inbox folder, and why. One that was added is moved out, so it is not among them."""
        return [vars(x) for x in s.inbox.files]

    @app.get("/api/inbox/recent", dependencies=private)
    def inbox_recent(limit: int = Query(6, ge=1, le=200)) -> dict[str, Any]:
        """The artifacts that came in through the inbox, latest first. One dropped in again counts as just come in."""
        found = db.all(
            "SELECT a.id, a.asset_id, a.title, a.original_name, a.mime, a.status, e.at, max(e.id) AS last FROM event e "
            "JOIN artifact a ON a.id = e.artifact_id WHERE e.actor = 'app' AND e.kind = 'artifact' AND "
            "(e.message LIKE 'Added % from the inbox' OR e.message LIKE '% in the inbox was already here') "
            "GROUP BY a.id ORDER BY last DESC LIMIT ?", limit + 1)
        return {"files": [{**dict(a), "people": [person_name(x["person_id"]) for x in db.all(
                    "SELECT DISTINCT person_id FROM artifact_person WHERE artifact_id = ?", a["id"])]}
                    for a in found[:limit]],
                "more": len(found) > limit,
                "arriving": sum(x.state == "waiting" for x in s.inbox.files),
                "problems": sum(x.state == "problem" for x in s.inbox.files)}

    @app.post("/api/artifacts", dependencies=private)
    def upload(files: Annotated[list[UploadFile], File()], source: Annotated[str, Form()] = "Uploaded by you",
               mentions_living: Annotated[bool, Form()] = False, ai_allowed: Annotated[bool, Form()] = True,
               request_id: Annotated[int | None, Form()] = None) -> dict[str, Any]:
        """Store files. One found with a prepared search keeps to the rules of the site that was searched."""
        added, problems = [], []
        ai_allowed = ai_allowed and not models_barred(request_id)
        mentions_living = mentions_living or about_living(None, request_id)
        for f in files:
            name = Path(f.filename or "record").name
            try:
                with db.change("you", "artifact", f"Uploaded {name}", source=source[:200]) as c:
                    doc, fresh = s.library.add(c, f.file.read(MAX_BYTES + 1), Path(name).stem, source=source[:200],
                                               ai_allowed=ai_allowed, mentions_living=mentions_living,
                                               original_name=name)
                    if not fresh:
                        raise ArtifactError("this record is already here.")
                    c.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, c.event_id))
                added.append(doc)
            except ArtifactError as exc:
                problems.append(f"{name}: {exc}")
        s.agent.wake()
        return {"added": added, "assetIds": [asset_id(x) for x in added], "problems": problems}

    @app.post("/api/artifacts/address", dependencies=private)
    def from_address(body: Address) -> dict[str, Any]:
        url = body.url.strip()
        return add_from(download(url), url, body.title.strip() or Path(urlsplit(url).path).stem or "Record")

    @app.post("/api/artifacts/census", dependencies=private)
    def from_census(body: CensusPage) -> dict[str, Any]:
        """A 1940 census page, found by the district and sheet the user looked up."""
        try:
            title, url = page_1940(body.state, body.district, body.sheet)
        except SourceError as exc:
            raise ArtifactError(str(exc)) from exc
        return add_from(download(url), url, title, "National Archives")

    def add_from(content: bytes, url: str, title: str, source: str = "") -> dict[str, Any]:
        source = source or urlsplit(url).hostname or ""
        with db.change("you", "artifact", f"Added {title} from {source}", source=source) as c:
            doc, fresh = s.library.add(c, content, title, source=source, url=url)
            if not fresh:
                raise ArtifactError("This record is already here.")
            c.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, c.event_id))
        s.agent.wake()
        return stored(doc)

    @app.post("/api/artifacts/typed", dependencies=private)
    def typed(body: Typed) -> dict[str, Any]:
        return keep_typed(body)

    @app.post("/api/artifacts/printed/save", dependencies=private)
    def typed_with_file(file: Annotated[UploadFile, File()], body: Annotated[str, Form()]) -> dict[str, Any]:
        """A checked record together with the PDF it was printed to, which is kept as the artifact."""
        try:
            record = Typed.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(422, "Some details of the record are not valid.") from exc
        data = file.file.read(MAX_BYTES + 1)
        if not data.startswith(b"%PDF"):
            raise ArtifactError("That is not a PDF.")
        return keep_typed(record, data, Path(file.filename or "record.pdf").name)

    def keep_typed(body: Typed, file: bytes = b"", file_name: str = "") -> dict[str, Any]:
        """A record the user typed in. It never goes to a model, unless the user overrode the rules of its source."""
        named_source = s.registry.named(body.source)
        if not body.reading.people:
            raise HTTPException(422, "Add at least one person from the record.")
        check_found_for(body.person_id, body.request_id)
        r = body.reading
        put_in_words(r)
        link = body.url if urlsplit(body.url).scheme in ("http", "https") else ""
        text = f"{body.title}\n{body.source}\n{body.url}\n\n{r.transcription}"
        with db.change("you", "artifact", f"Typed in {body.title}", source=body.source) as c:
            doc, fresh = s.library.add(c, file or text.encode(), body.title, source=body.source, url=link,
                                       original_name=file_name,
                                       ai_allowed=bool(named_source and s.registry.overridden(named_source)),
                                       mentions_living=about_living(body.person_id, body.request_id))
            if not fresh:
                raise ArtifactError("This record is already here." + (
                    " Open it under Records and press “Read the file again” to fill it in anew." if file else ""))
            pages = c.conn.execute("SELECT pages FROM artifact WHERE id = ?", (doc,)).fetchone()[0]
            save(c.conn, doc, r, "you", pages=(1, pages), checked=True)
            c.conn.execute("UPDATE artifact SET status = 'read', pages_read = pages WHERE id = ?", (doc,))
            c.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, c.event_id))
        found_for(doc, body.person_id, body.request_id)
        s.agent.wake()
        return stored(doc)

    def put_in_words(r: Reading) -> None:
        """Give a typed record without a transcription one made from its details."""
        if not r.transcription.strip():
            named = {p.id: full(p.given, p.surname) for p in r.people}
            r.transcription = "\n".join(
                [f"{r.record_type}, {r.record_date}, {r.record_place}"] + list(named.values())
                + [f"{named.get(x.a)} {x.type.replace('_', ' ')} {named.get(x.b)}" for x in r.relations]
                + [": ".join(y for y in (x.label, x.value, x.date, x.place) if y) for x in r.details])

    def models_barred(request_id: int | None) -> bool:
        """Whether what was found with a prepared search must stay away from models."""
        if request_id is None:
            return False
        c = s.registry.connectors.get(row("SELECT source FROM request WHERE id = ?", request_id)["source"])
        return c is not None and not s.registry.ai_allowed(c)

    def about_living(person_id: int | None, request_id: int | None) -> bool:
        """Whether the person a record is for, or the one its search is about, may be living."""
        people = {person_id}
        if request_id is not None:
            people.add(row("SELECT person_id FROM request WHERE id = ?", request_id)["person_id"])
        return any(tree.maybe_living(db, x) for x in people if x is not None)

    def by_code(d: dict[str, Any], source: str) -> Draft:
        """Read a stored web page without a model."""
        if d["mime"] == "text/plain":
            return read_page(d["text"], d["url"], "", source)
        page = read_print((s.library.folder / d["file"]).read_bytes())
        return read_page(page.text, page.url or d["url"], page.title)

    def same_people(draft: Draft, held: list[Any]) -> Draft:
        """Give people the ids of those already stored under the same name, so what was built on them stays."""
        ids: dict[str, str] = {}
        for p in draft.reading.people:
            old = next((x for x in held if str(x["id"]) not in ids.values() and fold(full(x["given"], x["surname"]))
                        == fold(full(p.given, p.surname)) and (not x["sex"] or not p.sex or x["sex"] == p.sex)), None)
            ids[p.id] = str(old["id"]) if old else p.id
            p.id = ids[p.id]
        for r in draft.reading.relations:
            r.a, r.b = ids[r.a], ids[r.b]
        for x in draft.reading.details:
            x.about = ids.get(x.about, "")
        return draft

    @app.get("/api/artifact/{did}/draft", dependencies=private)
    def stored_draft(did: ArtifactPath, request_id: RequestQuery = None, fresh: bool = False) -> dict[str, Any]:
        """The form for an artifact already stored, filled in from its deposition or, failing that, by plain code.

        ``reading`` is missing when neither can fill it in and a model may still depose it. With ``fresh``, plain code
        reads the file anew, whatever is stored, which an update may have taught it to do better.
        """
        d = artifact(did)
        source = one_request(request_id)["source_name"] if request_id and d["source"] == "Inbox" else d["source"]
        about = {"title": d["title"], "source": source, "url": d["url"], "status": d["status"]}
        if fresh:
            if len(d["readings"]) > 1 or d["mime"] not in ("application/pdf", "text/plain"):
                raise HTTPException(422, "Only a web page saved as a PDF or as text can be read this way.")
            held = [p for r in d["readings"] for p in r["people"]]
            found = same_people(by_code(d, source), held)
            return {**about, **shown(found), "title": d["title"], "source": source, "url": d["url"] or found.url,
                    "reader": "the app", "again": bool(held)}
        if len(d["readings"]) == 1 and d["status"] != "new":
            r = d["readings"][0]
            return {**about, "reading": r, "reader": r["reader"],
                    "searches": open_searches([(p["given"], p["surname"]) for p in r["people"]])}
        if not d["readings"] and d["mime"] in ("application/pdf", "text/plain"):
            try:
                return {**about, **shown(by_code(d, source)), "reader": "the app"}
            except PasteError:
                pass
        about["searches"] = open_searches([])
        if not d["readings"] and (d["status"] != "new" or not d["ai_allowed"] or models_barred(request_id)):
            return {**about, "reading": {}, "reader": ""}
        return about

    @app.post("/api/artifact/{did}/found", dependencies=private)
    def stored_found(did: ArtifactPath, body: Found) -> dict[str, Any]:
        """Save the checked form of a stored artifact, link it to a person, and finish the search it was found with."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        check_found_for(body.person_id, body.request_id)
        r = body.reading
        if r is None and body.person_id is None:
            raise HTTPException(422, "Choose the search this belongs to.")
        if r is not None and not r.people:
            raise HTTPException(422, "Add at least one person from the record.")
        named_source = s.registry.named(body.source)
        link = body.url if urlsplit(body.url).scheme in ("http", "https") else ""
        barred = (models_barred(body.request_id) or bool(named_source and not s.registry.ai_allowed(named_source))
                  or bool(link and not s.registry.page_ai_allowed(link)))
        living = about_living(body.person_id, body.request_id)
        title = body.title.strip() or d["title"]
        with db.change("you", "check", f"Checked the reading of {title}" if r else f"Chose {title} from the inbox",
                       artifact_id=did) as c:
            status = "manual" if barred and d["status"] == "new" else d["status"]
            if r:
                put_in_words(r)
                have = [x["id"] for x in c.conn.execute("SELECT id FROM reading WHERE artifact_id = ?", (did,))]
                if len(have) > 1:
                    raise HTTPException(409, "This was read in several parts meanwhile. Check them on its own page.")
                if have:
                    proposals.withdraw_reading(db, c, have[0])
                    corrections.note(c.conn, have[0], r)
                    save(c.conn, did, r, "", checked=True, reading_id=have[0])
                else:
                    save(c.conn, did, r, "you", pages=(1, d["pages"]), checked=True)
                c.conn.execute("UPDATE artifact SET pages_read = pages, error = '' WHERE id = ?", (did,))
                status = "read"
            c.conn.execute(
                "UPDATE artifact SET title = ?, source = ?, url = ?, status = ?, ai_allowed = ai_allowed AND ?, "
                "mentions_living = mentions_living OR ? WHERE id = ?",
                (title, body.source or d["source"], link or d["url"], status, int(not barred), int(living), did))
        found_for(did, body.person_id, body.request_id)
        s.agent.wake()
        return stored(did)

    def check_found_for(person_id: int | None, request_id: int | None) -> None:
        if person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", person_id)
        if request_id is not None:
            row("SELECT 1 FROM request WHERE id = ?", request_id)

    def found_for(doc: int, person_id: int | None, request_id: int | None) -> None:
        """Link an artifact to the person the user found it for, and finish the search that led to it."""
        if person_id is not None:
            link_artifact(doc, LinkIn(person_id=person_id))
        if request_id is not None:
            close_request(request_id, Closed(status="done"))

    @app.post("/api/artifacts/pasted", dependencies=private)
    def pasted(body: Pasted) -> dict[str, Any]:
        """Fill in the form from a copied record page. Plain code reads it, no model does, and nothing is saved."""
        return shown(read_page(body.text, body.url, body.title, body.source))

    @app.post("/api/artifacts/printed", dependencies=private)
    def printed(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        """The same for a record page that was printed to PDF. Nothing is saved yet."""
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
            raise ArtifactError("That is not a PDF, or it is too large.")
        page = read_print(data)
        return shown(read_page(page.text, page.url, page.title))

    @app.post("/api/artifacts/link", dependencies=private)
    def from_link(body: PageLink) -> dict[str, Any]:
        """Open one page the user chose. Answers with a filled-in form, a saved artifact, or why the user must copy it.

        The same limits hold as for the agent: no sign-in, no private addresses, and robots.txt is followed.
        """
        check_found_for(body.person_id, body.request_id)
        if known := s.registry.item(body.url):
            c, lead = known
            if s.registry.missing(c):
                needs = ", ".join(s.registry.missing(c))
                return {"copy": f"To save from this link, first fill in {needs} for {c.name} under Sources."}
            try:
                doc = copy_item(c, lead, body.person_id, request_id=body.request_id)
            except SourceError as exc:
                return {"copy": str(exc)}
            found_for(doc, body.person_id, body.request_id)
            return stored(doc)
        registry, web = s.registry, cast(WebSearch, s.registry.connectors["web-search"])

        def allowed(url: str) -> None:
            if registry.barred(url):
                raise SourceError(f"{urlsplit(url).hostname} does not let programs open its pages.", permanent=True)
            web._allowed(url)

        try:
            page = open_page(web.http, body.url, allowed)
            if page.mime == "text/html" or page.mime == "text/plain":
                try:
                    draft = read_page(page.cells or page.text, page.url, page.title)
                    if draft.details >= 3:
                        return {"draft": shown(draft)}
                except PasteError:
                    pass
                who = tree.known(db, body.person_id) if body.person_id is not None else None
                near = passages(page.text, who.names, whole=CHOSEN_PAGE) if who else ""
                if not near:
                    raise SourceError(f"The app opened the page but could not find {who.name if who else 'a record'} "
                                      "on it.", permanent=True)
                content, kind = f"{page.title}\n{page.url}\n\n{near}".encode(), "clue"
            else:
                content, kind = page.body, "record"
        except SourceError as exc:
            return {"copy": str(exc)}
        host = urlsplit(page.url).hostname or ""
        title = page.title or Path(urlsplit(page.url).path).stem or "Record"
        with db.change("you", "artifact", f"Added {title} from {host}", source=host) as ch:
            doc, fresh = s.library.add(
                ch, content, title, source=host, url=page.url, kind=kind, ai_allowed=registry.page_ai_allowed(page.url),
                mentions_living=about_living(body.person_id, body.request_id))
            if not fresh:
                raise ArtifactError("This page is already here.")
            ch.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, ch.event_id))
        found_for(doc, body.person_id, body.request_id)
        s.agent.wake()
        return stored(doc)

    def copy_item(c: Connector, lead: Lead, person_id: int | None, lead_id: int | None = None,
                  request_id: int | None = None) -> int:
        """Save an item of a source the app can copy from, and return the record's id."""
        who = tree.known(db, person_id) if person_id is not None else None
        found = s.agent.call_source(c, lambda: c.save(lead, who))
        with db.change("you", "artifact", f"Saved {found.title} from {c.name}", person_id=person_id,
                       source=c.name) as ch:
            doc, fresh = s.agent.keep(ch, c, found, about_living(person_id, request_id))
            if not fresh and lead_id is None:
                raise ArtifactError("This record is already here.")
            if lead_id is not None:
                ch.conn.execute("UPDATE lead SET status = 'fetched', artifact_id = ? WHERE id = ?", (doc, lead_id))
        s.agent.wake()
        return doc

    def shown(draft: Draft) -> dict[str, Any]:
        """A draft for the form, with the open searches it could belong to."""
        r = draft.reading
        searches = open_searches([(p.given, p.surname) for p in r.people])
        return {"title": draft.title, "source": draft.source, "url": draft.url, "searches": searches, "reading": {
            **r.model_dump(exclude={"relations"}),
            "relations": [{"a_id": x.a, "type": x.type, "b_id": x.b, "stated": x.stated, "quote": x.quote}
                          for x in r.relations]}}

    def open_searches(names: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """The prepared searches a record could belong to, and whether it names who each is about."""
        searches = []
        for x in db.all("SELECT * FROM request WHERE status = 'open' ORDER BY id DESC"):
            connector = s.registry.connectors.get(x["source"])
            looked_for = re.search(r"^Name: (.+)$", x["terms"], re.M)
            wanted = [split_full(looked_for[1])] if looked_for else []
            searches.append({"id": x["id"], "requestId": x["uid"], "person_id": x["person_id"],
                             "person": person_name(x["person_id"]),
                             "title": x["title"], "source_name": connector.name if connector else x["source"],
                             "fits": any(same_name(a, b) for a in wanted for b in names)})
        return searches

    def details_for(r: Any, title: str, settled: dict[int, int]) -> list[dict[str, Any]]:
        """The other details of a deposition, and whom in the tree each could be added to as a fact."""
        found = []
        for x in details_of(db.conn, r["id"]):
            pid, fact = settled.get(x["record_person_id"]), proposals.as_fact(x, r["record_date"])
            held = pid and fact and db.one("SELECT 1 FROM fact WHERE person_id = ? AND type = ? AND date = ? AND "
                                           "place = ? AND value = ? AND source = ?", pid, *fact, title)
            found.append({**x, "about": x["record_person_id"] or "", "held": bool(held),
                          "for": person_name(pid) if pid and fact else ""})
        return found

    @app.post("/api/artifact/{did}/detail/{detail}", dependencies=private)
    def use_detail(did: ArtifactPath, detail: int) -> dict[str, str]:
        """Add a detail to the page of the person in the tree it is about."""
        x = row("SELECT d.*, r.record_date, a.title FROM record_detail d JOIN reading r ON r.id = d.reading_id "
                "JOIN artifact a ON a.id = r.artifact_id WHERE d.id = ? AND a.id = ?", detail, did)
        pid, fact = relatives.identified(db, did).get(x["record_person_id"]), proposals.as_fact(x, x["record_date"])
        if not pid or not fact:
            raise HTTPException(422, "This detail is not a fact about someone in the tree.")
        kind, date, place, value = fact
        if db.one("SELECT 1 FROM fact WHERE person_id = ? AND type = ? AND date = ? AND place = ? AND value = ? AND "
                  "source = ?", pid, *fact, x["title"]):
            raise HTTPException(409, "This is already on their page.")
        with db.change("you", "edit", f"Added {kind} of {person_name(pid)} from {x['title']}", person_id=pid,
                       artifact_id=did) as c:
            c.insert("fact", person_id=pid, type=kind, date=date, place=place, value=value, source=x["title"],
                     status="confirmed", record_person_id=x["record_person_id"])
        recheck(pid)
        return {"name": person_name(pid)}

    def older_readings(did: int | None = None) -> list[Any]:
        return extraction.older(db, [c.name for c in s.registry.connectors.values()], did)

    @app.get("/api/artifacts/older", dependencies=private)
    def older() -> dict[str, Any]:
        """What reading the older depositions again would take. Its cost is guessed from the ones taken so far."""
        found = older_readings()
        count = extraction.requests(db, found)
        each = db.value("SELECT avg(cost) FROM usage WHERE purpose = 'read' AND cost > 0") or 0
        return {"count": len(found), "requests": count, "dollars": round(each * count, 2),
                "waiting": len(extraction.wanted(db))}

    @app.post("/api/artifacts/older", dependencies=private)
    def read_older(did: ArtifactQuery = None) -> dict[str, int]:
        """Have older depositions read again for what was left out. What they hold stays as it is."""
        found = older_readings(did)
        with db.tx() as conn:
            conn.executemany("UPDATE reading SET extent = 'wanted' WHERE id = ?", [(r["id"],) for r in found])
        s.agent.wake()
        return {"count": len(found)}

    @app.get("/api/artifact/{did}", dependencies=private)
    def artifact(did: ArtifactPath) -> dict[str, Any]:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        readings = []
        settled = relatives.identified(db, did)
        for r in db.all("SELECT * FROM reading WHERE artifact_id = ? ORDER BY page_from", did):
            readings.append({**dict(r), "people": ocr_notes(r, [
                {**dict(p), "flags": json.loads(p["flags"])}
                for p in db.all("SELECT * FROM record_person WHERE reading_id = ? ORDER BY id", r["id"])]),
                "relations": [dict(x) for x in db.all("SELECT * FROM record_relation WHERE reading_id = ?", r["id"])],
                "details": details_for(r, d["title"], settled),
                "compared": [{"name": person_name(x["person_id"]), "outcome": x["outcome"], "detail": x["detail"]}
                             for x in db.all("SELECT * FROM comparison WHERE reading_id = ? AND outcome != 'silent'",
                                             r["id"])]})
        return {**dict(d), "assetId": d["asset_id"], "readings": readings, "older": len(older_readings(did)),
                "people": [{"id": x["person_id"], "personId": public_id(x["person_id"]),
                            "name": person_name(x["person_id"]), "roles": x["roles"].split(",")}
                           for x in db.all("SELECT person_id, group_concat(role) AS roles FROM artifact_person "
                                           "WHERE artifact_id = ? GROUP BY person_id", did)],
                "text": s.library.text(d) if d["mime"] == "text/plain" else "",
                "attached": [{k: x[k] for k in ("uid", "name", "mime", "size")} for x in s.library.attached(did)],
                "more_files": not s.library.attached(did) and bool(files_of(d))}

    def files_of(d: Any) -> Connector | None:
        """The source that can still add the scan to a record saved without it."""
        found = s.registry.item(d["url"]) if d["url"] else None
        return found[0] if found and type(found[0]).files is not Connector.files else None

    @app.post("/api/artifact/{did}/files", dependencies=private)
    def add_files(did: ArtifactPath) -> dict[str, int]:
        """Download the scan of a page whose text was saved without it."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        c = files_of(d)
        if c is None:
            raise HTTPException(422, "There is nothing more to download for this record.")
        files = s.agent.call_source(c, lambda: c.files(d["url"]))
        with db.change("you", "artifact", f"Downloaded the scan of {d['title']}", source=c.name,
                       artifact_id=did) as ch:
            return {"added": sum(s.library.attach(ch, did, x.name, x.data, x.url) for x in files)}

    @app.get("/api/artifact/{did}/files/{uid}", dependencies=private)
    def attached_file(did: ArtifactPath, uid: str, show: bool = False) -> FileResponse:
        x = row("SELECT x.*, a.title FROM attachment x JOIN artifact a ON a.id = x.artifact_id "
                "WHERE x.artifact_id = ? AND x.uid = ?", did, uid)
        path = s.library.folder / x["file"]
        return FileResponse(path, media_type=x["mime"], filename=f"{x['title'][:80]}, {x['name'].lower()}{path.suffix}",
                            content_disposition_type="inline" if show else "attachment")

    @app.get("/api/artifact/{did}/people", dependencies=private)
    def named_people(did: ArtifactPath) -> list[dict[str, Any]]:
        """Everyone the artifact names, and how it relates them to people already here."""
        row("SELECT 1 FROM artifact WHERE id = ?", did)
        return [{**x, "personId": public_id(x["person_id"]), "tree_name": person_name(x["person_id"]),
                 "alike": [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)}
                           for i in x["alike"]]} for x in relatives.named(db, did)]

    @app.post("/api/artifact/{did}/people/{rid}", dependencies=private)
    def add_named_person(did: ArtifactPath, rid: int, body: NamedIn) -> dict[str, Any]:
        """Add someone the artifact names, or say who they are, with the relationships you accept."""
        rp = row("SELECT p.*, r.record_date, r.record_type, r.record_place, a.title FROM record_person p "
                 "JOIN reading r ON r.id = p.reading_id JOIN artifact a ON a.id = r.artifact_id "
                 "WHERE p.id = ? AND a.id = ?", rid, did)
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        before = latest()
        with db.change("you", "edit", "", artifact_id=did) as c:
            settled = relatives.identified(db, did).get(rid)
            if body.person is not None:
                if settled:
                    raise HTTPException(409, f"This is already {person_name(settled)} in the tree.")
                pid = add_person(c, body.person, rp["title"], rid)
                relatives.keep_name(c, pid, body.person.given.strip(), body.person.surname.strip(), rp)
                for kind, date, place, value in (*proposals.record_facts(rp, rp),
                                                 *proposals.detail_facts(db, rid, rp["record_date"])):
                    if kind not in ("birth", "death"):  # those two were on the form
                        c.insert("fact", person_id=pid, type=kind, date=date, place=place, value=value,
                                 source=rp["title"], status="confirmed", record_person_id=rid)
                message = f"Added {person_name(pid)} from {rp['title']}"
            else:
                pid = body.person_id  # type: ignore[assignment]
                message = f"Said that {full(rp['given'], rp['surname'])} in {rp['title']} is {person_name(pid)}"
            if settled != pid:
                relatives.identify(db, c, rid, pid)
            elif body.relations:
                message = f"Added relationships of {person_name(pid)} from {rp['title']}"
            relatives.relate(db, c, pid, [(r.type, r.person_id) for r in body.relations])
            c.conn.execute("UPDATE event SET message = ?, person_id = ? WHERE id = ?", (message, pid, c.event_id))
        for x in {pid, *(r.person_id for r in body.relations)}:
            recheck(x)
        return decided(before, person_id=pid, personId=public_id(pid), name=person_name(pid))

    @app.get("/api/artifact/{did}/page/{number}/marks", dependencies=private)
    def page_marks(did: ArtifactPath, number: int, q: Annotated[list[str], Query(max_length=40)]) -> list[list[float]]:
        """Where the quoted words stand on a page, when the file itself holds its text."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if not 1 <= number <= d["pages"]:
            raise HTTPException(404, "There is no such page.")
        return s.library.marks(d, number, q)

    @app.get("/api/artifact/{did}/page/{number}", dependencies=private)
    def page(did: ArtifactPath, number: int) -> Response:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if d["mime"] == "text/plain" or not 1 <= number <= d["pages"]:
            raise HTTPException(404, "There is no such page.")
        return Response(s.library.page_image(d, number), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/artifact/{did}/thumbnail", dependencies=private)
    def thumbnail(did: ArtifactPath) -> Response:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if d["mime"] == "text/plain":
            raise HTTPException(404, "Text has no picture.")
        return Response(s.library.thumbnail(d), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/artifact/{did}/person", dependencies=private)
    def link_artifact(did: ArtifactPath, body: LinkIn) -> dict[str, bool]:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "artifact", f"Linked {d['title']} to {person_name(body.person_id)}",
                       person_id=body.person_id, artifact_id=did) as c:
            c.conn.execute("INSERT OR IGNORE INTO artifact_link (artifact_id, person_id) VALUES (?, ?)",
                           (did, body.person_id))
        return {"ok": True}

    @app.delete("/api/artifact/{did}/person/{pid}", dependencies=private)
    def unlink_artifact(did: ArtifactPath, pid: PersonPath) -> dict[str, bool]:
        row("SELECT 1 FROM artifact_link WHERE artifact_id = ? AND person_id = ?", did, pid)
        with db.change("you", "artifact", f"Unlinked {person_name(pid)} from a record", person_id=pid,
                       artifact_id=did) as c:
            c.conn.execute("DELETE FROM artifact_link WHERE artifact_id = ? AND person_id = ?", (did, pid))
        return {"ok": True}

    @app.get("/api/artifact/{did}/file", dependencies=private)
    def original(did: ArtifactPath) -> FileResponse:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        path = s.library.folder / d["file"]
        return FileResponse(path, media_type=d["mime"], filename=f"{d['title'][:80]}{path.suffix}")

    @app.post("/api/artifact/{did}/read", dependencies=private)
    def read_again(did: ArtifactPath) -> dict[str, bool]:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if not d["ai_allowed"]:
            raise HTTPException(422, "This record is kept away from models. Type in what it says instead.")
        with db.change("you", "artifact", f"Asked for {d['title']} to be read again", artifact_id=did) as c:
            for r in db.all("SELECT id FROM reading WHERE artifact_id = ?", did):
                proposals.withdraw_reading(db, c, r["id"])
                c.conn.execute("DELETE FROM reading WHERE id = ?", (r["id"],))
            c.conn.execute("UPDATE artifact SET status = 'new', pages_read = 0, attempts = 0, error = '' WHERE id = ?",
                           (did,))
        s.agent.wake()
        return {"ok": True}

    @app.post("/api/artifact/{did}/ocr", dependencies=private)
    def ocr_again(did: ArtifactPath) -> dict[str, bool]:
        row("SELECT 1 FROM artifact WHERE id = ?", did)
        with db.tx() as conn:
            conn.execute("UPDATE reading SET ocr_text = '', ocr_by = '', ocr_error = '' WHERE artifact_id = ?", (did,))
        s.ocr.changed()
        return {"ok": True}

    @app.delete("/api/artifact/{did}", dependencies=private)
    def delete_artifact(did: ArtifactPath) -> dict[str, bool]:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        s.actions.forget(did)
        attached = s.library.attached(did)
        with db.change("you", "artifact", f"Deleted {d['title']}") as c:
            for r in db.all("SELECT id FROM reading WHERE artifact_id = ?", did):
                proposals.withdraw_reading(db, c, r["id"])
            c.conn.execute("DELETE FROM artifact WHERE id = ?", (did,))
        s.library.delete(d, attached)
        return {"ok": True}

    @app.put("/api/artifact/{did}/reading/{rid}", dependencies=private)
    def correct(did: ArtifactPath, rid: int, body: Reading) -> dict[str, bool]:
        """Save a checked or corrected reading. Matches built on it are worked out again."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if rid:
            row("SELECT 1 FROM reading WHERE id = ? AND artifact_id = ?", rid, did)
        with db.change("you", "check", f"Checked the reading of {d['title']}", artifact_id=did) as c:
            if rid:
                proposals.withdraw_reading(db, c, rid)
                corrections.note(c.conn, rid, body)
                save(c.conn, did, body, "", checked=True, reading_id=rid)
            else:  # typed in from the image, for a record no model may see
                save(c.conn, did, body, "you", pages=(1, d["pages"]), checked=True)
                c.conn.execute("UPDATE artifact SET status = 'read', pages_read = pages WHERE id = ?", (did,))
        s.agent.wake()
        return {"ok": True}

    # Trail ------------------------------------------------------------------------------

    def trail_rows(sql: str, *args: Any) -> list[dict[str, Any]]:
        result = []
        for e in db.all(sql, *args):
            can_undo = not e["undone"] and e["kind"] in UNDOABLE and db.one(
                "SELECT 1 FROM change WHERE event_id = ?", e["id"]) is not None
            result.append({**dict(e), "person": person_name(e["person_id"]),
                           "personId": public_id(e["person_id"]), "can_undo": can_undo})
        return result

    @app.get("/api/trail", dependencies=private)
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

    @app.post("/api/undo/{eid}", dependencies=private)
    def undo(eid: int) -> dict[str, bool]:
        db.undo(eid)
        s.agent.wake()
        return {"ok": True}

    # Leads ------------------------------------------------------------------------------

    @app.get("/api/leads", dependencies=private)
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

    @app.get("/api/leads/{pid}", dependencies=private)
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

    @app.get("/api/request/{rid}", dependencies=private)
    def one_request(rid: RequestPath) -> dict[str, Any]:
        r = row("SELECT * FROM request WHERE id = ?", rid)
        c = s.registry.connectors.get(r["source"])
        return {**dict(r), "requestId": r["uid"], "source_name": c.name if c else r["source"]}

    @app.post("/api/request/{rid}", dependencies=private)
    def close_request(rid: RequestPath, body: Closed) -> dict[str, bool]:
        r = row("SELECT * FROM request WHERE id = ?", rid)
        c = s.registry.connectors.get(r["source"])
        words = {"done": "Finished", "nothing": "Found nothing in", "open": "Reopened"}[body.status]
        with db.change("you", "request", f"{words} the search on {c.name if c else r['source']} for "
                                         f"{person_name(r['person_id'])}", person_id=r["person_id"],
                       source=c.name if c else r["source"]) as ch:
            ch.conn.execute("UPDATE request SET status = ?, closed_at = ? WHERE id = ?",
                            (body.status, None if body.status == "open" else now(), rid))
        s.agent.wake()
        return {"ok": True}

    def set_lead(lid: int, was: str, status: str) -> dict[str, bool]:
        row("SELECT 1 FROM lead WHERE id = ?", lid)
        with db.tx() as conn:
            conn.execute("UPDATE lead SET status = ? WHERE id = ? AND status = ?", (status, lid, was))
        return {"ok": True}

    @app.post("/api/lead/{lid}/save", dependencies=private)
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

    @app.post("/api/lead/{lid}/dismiss", dependencies=private)
    def dismiss_lead(lid: int) -> dict[str, bool]:
        return set_lead(lid, "open", "dismissed")

    @app.delete("/api/lead/{lid}/dismiss", dependencies=private)
    def bring_back_lead(lid: int) -> dict[str, bool]:
        return set_lead(lid, "dismissed", "open")

    # Sources and settings -----------------------------------------------------------------

    @app.get("/api/sources", dependencies=private)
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
                           "rules": c.rules, "unlocks": c.unlocks, "overridden": s.registry.overridden(c),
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

    @app.get("/api/sources/setup", dependencies=private)
    def source_setup() -> dict[str, Any]:
        config = s.settings.get()
        return {"access": sourcebook.ACCESS, "good_for": sourcebook.GOOD_FOR, "order": config.source_order,
                "profiles": sourcebook.profiles(s.registry, config), "records": court.RECORDS,
                "timezone": config.timezone}

    measured: dict[str, Any] = {}  # the last answer of the next one, which takes a while in a large tree

    @app.get("/api/sources/tree", dependencies=private)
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

    @app.post("/api/sources/switch", dependencies=private)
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

    @app.post("/api/sources/order", dependencies=private)
    def order_sources(body: OrderIn) -> dict[str, bool]:
        for cid in body.ids:
            connector(cid)
        change_sources({cid: {"order": n} for n, cid in enumerate(body.ids)}, source_order=body.by)
        db.log("you", "source", "Set the order sources are tried in" if body.by == "mine"
               else "Let the track record decide the order of sources")
        s.agent.wake()
        return {"ok": True}

    @app.post("/api/sources/own", dependencies=private)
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

    @app.delete("/api/sources/own/{cid}", dependencies=private)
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

    @app.post("/api/source/{cid}", dependencies=private)
    def set_source(cid: str, body: SourceIn) -> dict[str, bool]:
        c = connector(cid)
        known_names = {x.name for x in c.credentials}
        for name, value in body.credentials.items():
            if name in known_names:
                s.secrets.set(f"source:{cid}:{name}", value.strip())
        if body.enabled is not None and (var := s.settings.env.fixed.get(f"source:{cid}")):
            raise HTTPException(422, f"{var} in .env decides this. Change it there and restart the app.")
        if body.override is not None and (var := s.settings.env.fixed.get(f"override:{cid}")):
            raise HTTPException(422, f"{var} in .env decides this. Change it there and restart the app.")
        if body.override and not c.rules:
            raise HTTPException(422, "This source has no usage rules to override.")
        changes = body.model_dump(include={"enabled", "override", "account"}, exclude_none=True)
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
        if body.override is not None:
            db.log("you", "source", f"{'Overrode' if body.override else 'Went back to'} the usage rules of {c.name}",
                   source=c.name)
        s.registry.refresh(c)
        with db.tx() as conn:  # a new key or a fresh start deserves an immediate try
            if body.override and c.can_open():  # links left for the user are now the agent's to follow
                conn.execute("UPDATE lead SET status = 'new', attempts = 0 WHERE source = ? AND status = 'open'",
                             (cid,))
            conn.execute("UPDATE source_state SET next_at = '', failures = 0, error = '', code = 0 WHERE source = ?",
                         (cid,))
        s.agent.wake()
        return {"ok": True}

    @app.post("/api/source/{cid}/test", dependencies=private)
    def test_source(cid: str) -> dict[str, str]:
        c = connector(cid)
        if c.mode != "automatic":
            raise HTTPException(422, "You search this source yourself, so there is no connection to test.")
        if s.registry.missing(c):
            raise HTTPException(422, f"Fill in {', '.join(s.registry.missing(c))} first.")
        return {"message": s.agent.call_source(c, c.test)}

    @app.get("/api/settings", dependencies=private)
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
                        "key_fixed": s.secrets.variable("source:web-search:brave_key")},
                "spent": s.model.spent(),
                "usage": [dict(r) for r in db.all(
                    "SELECT endpoint, model, count(*) AS calls, sum(tokens_in) AS tokens_in, sum(tokens_out) AS "
                    "tokens_out, sum(cost) AS cost FROM usage WHERE at LIKE ? GROUP BY endpoint, model", month + "%")],
                "backups": [{"name": p.name, "size": p.stat().st_size}
                            for p in sorted(db.backup_dir.glob("*.sqlite3"), reverse=True)[:20]],
                "records": s.backups.status()}

    choosing = threading.Lock()  # two quick clicks must not undo each other

    def apply_settings(changes: dict[str, Any]) -> Any:
        try:
            return s.settings.update(changes)
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = str(problem["loc"][-1]).replace("_", " ") + ": " if problem["loc"] else ""
            raise HTTPException(422, where + problem["msg"].removeprefix("Value error, ")) from exc

    @app.put("/api/settings", dependencies=private)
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

    @app.get("/api/address-kind", dependencies=private)
    def address_kind(url: str) -> dict[str, bool]:
        return {"local": looks_local(url)}

    @app.get("/api/endpoint/{eid}/models", dependencies=private)
    def offered_models(eid: str) -> list[dict[str, Any]]:
        """What the endpoint itself says it offers, asked for afresh each time."""
        found = s.settings.get().endpoint(eid)
        if found is None:
            raise HTTPException(404, "There is no such endpoint.")
        return list_models(found, s.secrets.get(f"endpoint:{eid}"))

    @app.put("/api/endpoint/{eid}/model", dependencies=private)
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

    @app.post("/api/endpoint/{eid}/test", dependencies=private)
    def test_endpoint(eid: str, model: str = "") -> dict[str, Any]:
        s.model.forget()
        return modeltest.run(s.model, endpoint(eid, model).id)

    @app.get("/api/sight", dependencies=private)
    def sight() -> dict[str, bool | None]:
        """Which enabled models accept images. Asked for by itself, because an endpoint that is down answers slowly."""
        return {c.id: s.model.sees(c) for e in s.settings.get().endpoints for c in map(e.choose, e.models)}

    @app.post("/api/endpoint/{eid}/judge-test", dependencies=private)
    def start_judge_test(eid: str, model: str = "") -> dict[str, Any]:
        s.judge_test.start(endpoint(eid, model))
        return s.judge_test.status(endpoint(eid, model))

    @app.get("/api/endpoint/{eid}/judge-test", dependencies=private)
    def judge_test(eid: str, model: str = "") -> dict[str, Any]:
        return s.judge_test.status(endpoint(eid, model))

    # Results ----------------------------------------------------------------------------

    @app.get("/api/ask", dependencies=private)
    def ask() -> dict[str, Any]:
        """The question for the family that would help the research most."""
        return {"question": asking.shown(asking.choose(db, s.agent.targets(), s.settings.get().check_known))}

    @app.post("/api/ask/skip", dependencies=private)
    def skip_question(body: SkipIn) -> dict[str, Any]:
        asking.skip(db, body.key)
        return ask()

    @app.get("/api/results", dependencies=private)
    def results() -> dict[str, Any]:
        """How well the agent does its work."""
        return {"digests": digest.recent(db), "benchmark": s.benchmark.status(), "track": track.summary(db),
                "reader": corrections.count(db),
                "costs": costs.summary(db, {c.id: c.name for c in s.registry.connectors.values()})}

    @app.post("/api/benchmark/{family}", dependencies=private)
    def start_benchmark(family: Literal["made-up", "own"]) -> dict[str, Any]:
        s.benchmark.start(family)
        return s.benchmark.status()

    @app.delete("/api/benchmark", dependencies=private)
    def stop_benchmark() -> dict[str, Any]:
        s.benchmark.stop()
        return s.benchmark.status()

    @app.get("/api/ocr", dependencies=private)
    def ocr_status() -> dict[str, Any]:
        return s.ocr.status()

    @app.post("/api/ocr", dependencies=private)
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

    @app.delete("/api/ocr/{mid}", dependencies=private)
    def delete_ocr_model(mid: str) -> dict[str, Any]:
        if mid not in OCR_MODELS:
            raise HTTPException(404, "There is no such model.")
        s.ocr.delete(OCR_MODELS[mid])
        return s.ocr.status()

    @app.post("/api/password", dependencies=private)
    def change_password(body: NewPassword, request: Request, response: Response) -> dict[str, bool]:
        # Not 401, which the pages take to mean that the user is signed out.
        require_password(body.current, 422, "The current password is not right.")
        db.set("password", hash_password(body.password))
        with db.tx() as conn:
            conn.execute("DELETE FROM session")
        new_session(response, request)
        return {"ok": True}

    @app.get("/api/export", dependencies=private)
    def export(provisional: bool = False, living: bool = False, tree_id: TreeQuery = None) -> Response:
        only = tree.members(db, row("SELECT * FROM tree WHERE id = ?", tree_id)["root_id"]) if tree_id else None
        return Response(gedcom.export(db, provisional=provisional, living=living, only=only),
                        media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="family-tree.ged"'})

    @app.post("/api/backup", dependencies=private)
    def backup() -> dict[str, str]:
        name = s.backups.run("manual").name
        return {"name": name, "problem": db.get("backup_problem", "")}

    @app.get("/api/backup/{name}", dependencies=private)
    def get_backup(name: str) -> FileResponse:
        found = next((p for p in db.backup_dir.glob("*.sqlite3") if p.name == name), None)
        if found is None:
            raise HTTPException(404, "There is no such backup.")
        return FileResponse(found, filename=name)

    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")
    return app


def download(url: str) -> bytes:
    """Fetch a record from a known public archive, checking every redirect against the list too."""
    for _ in range(5):
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or parts.port not in (None, 443) or not any(
            host == h or host.endswith("." + h) for h in RECORD_HOSTS
        ):
            raise ArtifactError("Records can be added by address only from the National Archives, Library of Congress, "
                                "Internet Archive, JFK Library and Wikimedia. Download others and upload them.")
        try:
            with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}) as client, client.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise ArtifactError(f"{host} answered with error {r.status_code}.")
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ArtifactError("That file is too large.")
        except httpx.HTTPError as exc:
            raise ArtifactError(f"{host} could not be reached.") from exc
        if body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
            raise ArtifactError("That address is a web page, not a record image. Use the address of the image itself.")
        return bytes(body)
    raise ArtifactError("That address redirects too many times.")

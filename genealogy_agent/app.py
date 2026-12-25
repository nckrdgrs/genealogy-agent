"""The web app and its API. One process also runs the research agent."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import secrets as tokens
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, gedcom, modeltest, proposals, tree
from .agent import Agent
from .connectors import Registry
from .connectors.base import USER_AGENT, SourceError
from .connectors.census import page_1940
from .dates import DateParseError, parse_date
from .db import Database, UndoError, now
from .documents import MAX_BYTES, DocumentError, Library
from .llm import ModelClient, ModelError
from .names import full
from .reading import Reading, save
from .settings import Secrets, SettingsFile, looks_local

HERE = Path(str(files("genealogy_agent")))
SESSION_DAYS = 30
FACT_TYPES = ("birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization",
              "military", "probate")
# Public record hosts the "add by address" box may download from. Anything else must be uploaded.
RECORD_HOSTS = ("archives.gov", "loc.gov", "archive.org", "jfklibrary.org", "wikimedia.org",
                "nara-1940-census.s3.us-east-2.amazonaws.com", "nara-1950-census.s3.us-east-2.amazonaws.com")


class Services:
    def __init__(self, data: Path, inbox: Path | None, key_file: Path) -> None:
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
        self.library = Library(self.db, data / "documents")
        self.registry = Registry(self.settings, self.secrets, data / "connectors")
        self.model = ModelClient(self.db, self.settings, self.secrets)
        self.agent = Agent(self.db, self.settings, self.library, self.registry, self.model, inbox)

    def close(self) -> None:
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
    return bool(best) and best[2] in {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "fuse.sshfs"}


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
    notes: str | None = Field(None, max_length=20000)


class FactIn(BaseModel):
    type: str
    date: str = Field("", max_length=80)
    place: str = Field("", max_length=200)
    value: str = Field("", max_length=200)
    source: str = Field("", max_length=400)


class ParentIn(PersonIn):
    role: Literal["father", "mother"]


class Root(BaseModel):
    person_id: int


class Paused(BaseModel):
    paused: bool


class Approval(BaseModel):
    corrections: dict[str, str] = {}
    replace: bool = False


class Denial(BaseModel):
    reason: str = Field("", max_length=1000)


class Typed(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: str = Field("", max_length=200)
    url: str = Field("", max_length=1000)
    reading: Reading


class Address(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field("", max_length=200)


class CensusPage(BaseModel):
    state: str = Field(max_length=40)
    district: str = Field(max_length=20)
    sheet: str = Field(max_length=10)


class Closed(BaseModel):
    status: Literal["open", "done", "nothing"]


class SourceIn(BaseModel):
    enabled: bool | None = None
    credentials: dict[str, str] = {}


class SettingsIn(BaseModel):
    settings: dict[str, Any]
    keys: dict[str, str] = {}


def create_app(data: Path | None = None, inbox: Path | None = None, key_file: Path | None = None, *,
               run_agent: bool = True, hosts: list[str] | None = None) -> FastAPI:
    data = data or Path(os.environ.get("GENEALOGY_DATA", "/data"))
    inbox = inbox or Path(os.environ.get("GENEALOGY_INBOX", "/inbox"))
    key_file = key_file or Path(os.environ.get("GENEALOGY_KEY_FILE", "/secrets/key"))
    s = Services(data, inbox, key_file)
    db = s.db

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if run_agent:
            s.agent.start()
        yield
        s.close()

    app = FastAPI(title="Genealogy agent", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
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

    for kind in (DocumentError, proposals.DecisionError, UndoError, gedcom.GedcomError, ModelError, SourceError):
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

    def person_name(person_id: int | None) -> str:
        p = db.one("SELECT given, surname FROM person WHERE id = ?", person_id) if person_id else None
        return full(p["given"], p["surname"]) if p else ""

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
            result |= {"has_root": tree.root_id(db) is not None, "people": db.value("SELECT count(*) FROM person"),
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

    @app.post("/api/login")
    def sign_in(body: Password, request: Request, response: Response) -> dict[str, bool]:
        if len(failures) == failures.maxlen and time.monotonic() - failures[0] < 300:
            raise HTTPException(429, "Too many attempts. Wait five minutes.")
        stored = db.get("password")
        if not stored or not check_password(body.password, stored):
            failures.append(time.monotonic())
            raise HTTPException(401, "That password is not right.")
        failures.clear()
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

    @app.get("/api/home", dependencies=private)
    def home() -> dict[str, Any]:
        config = s.settings.get()
        found = [x for x in tree.slots(db, config.generations) if x.number > 1]
        week = (datetime.now(UTC) - timedelta(days=7)).isoformat(timespec="seconds")
        counts = {r["kind"]: r["n"] for r in db.all(
            "SELECT kind, count(*) AS n FROM event WHERE at > ? GROUP BY kind", week)}
        warnings = list(s.registry.errors)
        if s.settings.error:
            warnings.append(s.settings.error)
        if network_share(s.data):
            warnings.append("Your data folder is on a network share. The database is unreliable there, so move it "
                            "to a local disk.")
        if not config.reading_endpoint:
            warnings.append("No model is set, so uploaded records cannot be read. Add one in Settings.")
        return {
            "activity": {**s.agent.activity, "person": person_name(s.agent.activity["person_id"])},
            "paused": db.get("paused", False), "blockers": list(s.agent.blockers.values()), "warnings": warnings,
            "slots": {k: sum(x.state == k for x in found) for k in ("proven", "unproven", "missing")},
            "total": len(found),
            "waiting": {
                "proposals": db.value("SELECT count(*) FROM proposal WHERE status = 'pending'"),
                "readings": db.value("SELECT count(*) FROM reading r JOIN document d ON d.id = r.document_id "
                                     "WHERE r.checked = 0 AND d.kind = 'record'"),
                "requests": db.value("SELECT count(*) FROM request WHERE status = 'open'"),
                "leads": db.value("SELECT count(*) FROM lead WHERE status = 'open'"),
                "failed": db.value("SELECT count(*) FROM document WHERE status = 'failed'")},
            "queue": db.value("SELECT count(*) FROM document WHERE status = 'new'"),
            "week": {"searches": counts.get("search", 0), "records": counts.get("document", 0),
                     "readings": counts.get("reading", 0), "proposals": counts.get("proposal", 0),
                     "ruled_out": counts.get("different", 0), "approved": counts.get("approve", 0)},
            "lines": [{"person_id": r["person_id"], "name": full(r["given"], r["surname"]), "state": r["state"],
                       "reason": r["reason"]} for r in db.all(
                "SELECT r.*, p.given, p.surname FROM research r JOIN person p ON p.id = r.person_id "
                "ORDER BY r.worked_at DESC")],
            "recent": trail_rows("SELECT * FROM event ORDER BY id DESC LIMIT 8"),
            "spent": s.model.spent(), "limit": config.monthly_limit}

    @app.post("/api/agent", dependencies=private)
    def pause(body: Paused) -> dict[str, bool]:
        db.set("paused", body.paused)
        db.log("you", "agent", "Paused the research" if body.paused else "Resumed the research")
        s.agent.wake()
        return {"paused": body.paused}

    # Tree -------------------------------------------------------------------------------

    def add_person(c: Any, body: PersonIn) -> int:
        if not (body.given.strip() or body.surname.strip()):
            raise HTTPException(422, "Give at least one name.")
        living = "no" if body.death_date or body.death_place else body.living
        pid = c.insert("person", given=body.given.strip(), surname=body.surname.strip(), sex=body.sex, living=living,
                       status="confirmed", origin="you", created_at=now())
        for kind in ("birth", "death"):
            date, place = getattr(body, f"{kind}_date").strip(), getattr(body, f"{kind}_place").strip()
            if date or place:
                check_date(date)
                c.insert("fact", person_id=pid, type=kind, date=date, place=place, source="Entered by you",
                         status="confirmed")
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
        s.agent.wake()

    def empty_tree(replace: bool) -> None:
        if db.value("SELECT count(*) FROM person"):
            if not replace:
                raise HTTPException(409, "There is already a tree here.")
            db.backup("before-new-tree")

    @app.post("/api/start", dependencies=private)
    def start(body: PersonIn, replace: bool = False) -> dict[str, int]:
        empty_tree(replace)
        with db.change("you", "tree", f"Started a tree with {full(body.given, body.surname)}") as c:
            tree.replace_tree(db, c)
            pid = add_person(c, body)
            db.set("root", pid)
        s.agent.wake()
        return {"person_id": pid}

    def load_file(content: bytes, label: str, replace: bool) -> dict[str, Any]:
        empty_tree(replace)
        with db.change("you", "tree", f"Imported {label}") as c:
            tree.replace_tree(db, c)
            return gedcom.import_file(db, c, content)

    @app.post("/api/import", dependencies=private)
    def import_file(file: Annotated[UploadFile, File()], replace: Annotated[bool, Form()] = False) -> dict[str, Any]:
        content = file.file.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, "That file is too large.")
        return load_file(content, Path(file.filename or "a family file").name, replace)

    @app.post("/api/sample", dependencies=private)
    def sample(replace: bool = False) -> dict[str, int]:
        load_file((HERE / "samples" / "kennedy.ged").read_bytes(), "the Kennedy sample family", replace)
        pid = db.value("SELECT id FROM person WHERE xref = '@I1@'")
        db.set("root", pid)
        s.agent.wake()
        return {"person_id": pid}

    @app.post("/api/root", dependencies=private)
    def set_root(body: Root) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "tree", f"Chose {person_name(body.person_id)} as the starting person",
                       person_id=body.person_id):
            db.set("root", body.person_id)
        s.agent.wake()
        return {"ok": True}

    def life(person_id: int) -> str:
        info = tree.known(db, person_id)
        def show(span: tuple[int | None, int | None]) -> str:
            low, high = span[0] or span[1], span[1] or span[0]
            return "" if low is None or high is None else str(low) if low == high else f"c. {(low + high) // 2}"
        born, died = show(info.birth), show(info.death)
        return f"{born}–{died}" if born and died else f"b. {born}" if born else f"d. {died}" if died else ""

    @app.get("/api/tree", dependencies=private)
    def get_tree() -> dict[str, Any]:
        states = {r["person_id"]: r for r in db.all("SELECT * FROM research")}
        result = []
        for x in tree.slots(db, s.settings.get().generations):
            item: dict[str, Any] = {"number": x.number, "state": x.state, "person_id": x.person_id,
                                    "child_id": x.child_id, "role": "mother" if x.number % 2 else "father"}
            if x.person_id:
                p = db.one("SELECT * FROM person WHERE id = ?", x.person_id)
                link = db.one("SELECT * FROM parent_link WHERE id = ?", x.link_id) if x.link_id else None
                item |= {"name": full(p["given"], p["surname"]), "life": life(x.person_id), "status": p["status"],
                         "strength": link["strength"] if link else "", "link_status": link["status"] if link else "",
                         "proposal_id": link["proposal_id"] if link and link["status"] == "provisional" else None}
            elif x.child_id in states:
                item["research"] = states[x.child_id]["state"]
            result.append(item)
        return {"slots": result, "generations": s.settings.get().generations}

    @app.get("/api/people", dependencies=private)
    def people(q: str = "", limit: int = Query(100, le=500)) -> dict[str, Any]:
        like = "%" + "%".join(q.split()) + "%"
        rows = db.all("SELECT * FROM person WHERE given || ' ' || surname LIKE ? OR surname || ' ' || given LIKE ? "
                      "ORDER BY surname, given LIMIT ?", like, like, limit)
        return {"people": [{"id": p["id"], "name": full(p["given"], p["surname"]), "status": p["status"],
                            "life": life(p["id"])} for p in rows],
                "total": db.value("SELECT count(*) FROM person")}

    @app.get("/api/person/{pid}", dependencies=private)
    def person(pid: int) -> dict[str, Any]:
        p = row("SELECT * FROM person WHERE id = ?", pid)
        facts = [dict(f) for f in db.all(
            "SELECT f.*, r.document_id, rp.quote FROM fact f LEFT JOIN record_person rp ON rp.id = f.record_person_id "
            "LEFT JOIN reading r ON r.id = rp.reading_id WHERE f.person_id = ? ORDER BY f.id", pid)]
        links = [{**dict(k), "name": person_name(k["parent_id"])}
                 for k in db.all("SELECT * FROM parent_link WHERE child_id = ? ORDER BY role", pid)]
        research = db.one("SELECT * FROM research WHERE person_id = ?", pid)
        return {**dict(p), "name": full(p["given"], p["surname"]), "life": life(pid), "facts": facts,
                "names": [dict(n) for n in db.all("SELECT * FROM person_name WHERE person_id = ?", pid)],
                "parents": links, "is_root": tree.root_id(db) == pid, "maybe_living": tree.maybe_living(db, pid),
                "children": [{"id": r["child_id"], "name": person_name(r["child_id"])} for r in db.all(
                    "SELECT child_id FROM parent_link WHERE parent_id = ?", pid)],
                "spouses": [{"id": r["o"], "name": person_name(r["o"]), "date": r["date"], "place": r["place"]}
                            for r in db.all("SELECT date, place, CASE WHEN a_id = ?1 THEN b_id ELSE a_id END AS o "
                                            "FROM couple WHERE a_id = ?1 OR b_id = ?1", pid)],
                "research": dict(research) if research else None,
                "searches": [dict(x) for x in db.all(
                    "SELECT source, description, results, searched_at FROM search WHERE person_id = ? "
                    "ORDER BY searched_at DESC LIMIT 100", pid)],
                "proposals": [{"id": x["id"], "names": proposals.named(x), "status": x["status"],
                               "strength": x["strength"]} for x in db.all(
                    "SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' ORDER BY id DESC", pid)]}

    @app.patch("/api/person/{pid}", dependencies=private)
    def edit_person(pid: int, body: PersonEdit) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        changes = {k: v.strip() for k, v in body.model_dump(exclude_none=True).items()}
        if changes:
            with db.change("you", "edit", f"Edited {person_name(pid)}", person_id=pid) as c:
                c.update("person", pid, **changes)
            recheck(pid)
        return {"ok": True}

    @app.post("/api/person/{pid}/facts", dependencies=private)
    def add_fact(pid: int, body: FactIn) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.type not in FACT_TYPES:
            raise HTTPException(422, "Choose a kind of fact from the list.")
        if not (body.date or body.place or body.value):
            raise HTTPException(422, "Give a date, a place or a detail.")
        check_date(body.date.strip())
        with db.change("you", "edit", f"Added a {body.type} fact for {person_name(pid)}", person_id=pid) as c:
            fact = c.insert("fact", person_id=pid, status="confirmed",
                            **{**body.model_dump(), "source": body.source or "Entered by you"})
        recheck(pid)
        return {"id": fact}

    @app.delete("/api/fact/{fid}", dependencies=private)
    def delete_fact(fid: int) -> dict[str, bool]:
        f = row("SELECT * FROM fact WHERE id = ?", fid)
        with db.change("you", "edit", f"Removed a {f['type']} fact from {person_name(f['person_id'])}",
                       person_id=f["person_id"]) as c:
            c.delete("fact", fid)
        recheck(f["person_id"])
        return {"ok": True}

    @app.post("/api/person/{pid}/parent", dependencies=private)
    def add_parent(pid: int, body: ParentIn) -> dict[str, int]:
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
        if k["status"] == "provisional":
            raise HTTPException(422, "This link is only proposed. Deny it on the Review screen.")
        with db.change("you", "edit", f"Removed {person_name(k['parent_id'])} as the {k['role']} of "
                                      f"{person_name(k['child_id'])}", person_id=k["child_id"]) as c:
            c.delete("parent_link", lid)
            if k["proposal_id"] and not db.one("SELECT 1 FROM parent_link WHERE proposal_id = ?", k["proposal_id"]):
                c.update("proposal", k["proposal_id"], status="denied", placed=0, decided_at=now())
        s.agent.wake()
        return {"ok": True}

    # Review -----------------------------------------------------------------------------

    @app.get("/api/proposals", dependencies=private)
    def list_proposals(status: Literal["pending", "approved", "denied"] = "pending") -> list[dict[str, Any]]:
        return [{"id": p["id"], "child": person_name(p["child_id"]), "names": proposals.named(p),
                 "strength": p["strength"], "placed": bool(p["placed"]), "conflicts": json.loads(p["conflicts"]),
                 "records": db.value("SELECT count(*) FROM evidence WHERE proposal_id = ?", p["id"])}
                for p in db.all("SELECT * FROM proposal WHERE status = ? ORDER BY placed DESC, id", status)]

    @app.get("/api/proposal/{pid}", dependencies=private)
    def get_proposal(pid: int) -> dict[str, Any]:
        return proposals.details(db, pid)

    @app.post("/api/proposal/{pid}/approve", dependencies=private)
    def approve(pid: int, body: Approval) -> dict[str, bool]:
        proposals.approve(db, pid, body.corrections, replace=body.replace)
        s.agent.wake()
        return {"ok": True}

    @app.post("/api/proposal/{pid}/deny", dependencies=private)
    def deny(pid: int, body: Denial) -> dict[str, bool]:
        proposals.deny(db, pid, body.reason)
        s.agent.wake()
        return {"ok": True}

    # Records ----------------------------------------------------------------------------

    @app.get("/api/documents", dependencies=private)
    def documents(show: Literal["check", "all", "waiting", "failed"] = "all") -> list[dict[str, Any]]:
        where = {"all": "1", "waiting": "d.status = 'new'", "failed": "d.status = 'failed'",
                 "check": "d.kind = 'record' AND EXISTS (SELECT 1 FROM reading r WHERE r.document_id = d.id "
                          "AND r.checked = 0)"}[show]
        return [dict(d) for d in db.all(
            f"SELECT d.*, (SELECT count(*) FROM reading r JOIN record_person p ON p.reading_id = r.id "
            f"WHERE r.document_id = d.id) AS people, (SELECT count(*) FROM reading r WHERE r.document_id = d.id "
            f"AND r.checked = 0) AS unchecked FROM document d WHERE {where} ORDER BY d.id DESC LIMIT 500")]

    @app.post("/api/documents", dependencies=private)
    def upload(files: Annotated[list[UploadFile], File()], source: Annotated[str, Form()] = "Uploaded by you",
               mentions_living: Annotated[bool, Form()] = False, ai_allowed: Annotated[bool, Form()] = True,
               ) -> dict[str, Any]:
        added, problems = [], []
        for f in files:
            name = Path(f.filename or "record").name
            try:
                with db.change("you", "document", f"Uploaded {name}", source=source[:200]) as c:
                    doc, fresh = s.library.add(c, f.file.read(MAX_BYTES + 1), Path(name).stem, source=source[:200],
                                               ai_allowed=ai_allowed, mentions_living=mentions_living)
                    if not fresh:
                        raise DocumentError("this record is already here.")
                    c.conn.execute("UPDATE event SET document_id = ? WHERE id = ?", (doc, c.event_id))
                added.append(doc)
            except DocumentError as exc:
                problems.append(f"{name}: {exc}")
        s.agent.wake()
        return {"added": added, "problems": problems}

    @app.post("/api/documents/address", dependencies=private)
    def from_address(body: Address) -> dict[str, int]:
        url = body.url.strip()
        return add_from(download(url), url, body.title.strip() or Path(urlsplit(url).path).stem or "Record")

    @app.post("/api/documents/census", dependencies=private)
    def from_census(body: CensusPage) -> dict[str, int]:
        """A 1940 census page, found by the district and sheet the user looked up."""
        try:
            title, url = page_1940(body.state, body.district, body.sheet)
        except SourceError as exc:
            raise DocumentError(str(exc)) from exc
        return add_from(download(url), url, title, "National Archives")

    def add_from(content: bytes, url: str, title: str, source: str = "") -> dict[str, int]:
        source = source or urlsplit(url).hostname or ""
        with db.change("you", "document", f"Added {title} from {source}", source=source) as c:
            doc, fresh = s.library.add(c, content, title, source=source, url=url)
            if not fresh:
                raise DocumentError("This record is already here.")
            c.conn.execute("UPDATE event SET document_id = ? WHERE id = ?", (doc, c.event_id))
        s.agent.wake()
        return {"id": doc}

    @app.post("/api/documents/typed", dependencies=private)
    def typed(body: Typed) -> dict[str, int]:
        """A record the user typed in. It never goes to a model."""
        if not body.reading.people:
            raise HTTPException(422, "Add at least one person from the record.")
        r = body.reading
        named = {p.id: full(p.given, p.surname) for p in r.people}
        if not r.transcription.strip():
            r.transcription = "\n".join(
                [f"{r.record_type}, {r.record_date}, {r.record_place}"] + list(named.values())
                + [f"{named.get(x.a)} {x.type.replace('_', ' ')} {named.get(x.b)}" for x in r.relations])
        link = body.url if urlsplit(body.url).scheme in ("http", "https") else ""
        text = f"{body.title}\n{body.source}\n{body.url}\n\n{r.transcription}"
        with db.change("you", "document", f"Typed in {body.title}", source=body.source) as c:
            doc, fresh = s.library.add(c, text.encode(), body.title, source=body.source, url=link, ai_allowed=False)
            if not fresh:
                raise DocumentError("This record is already here.")
            save(c.conn, doc, r, "you", checked=True)
            c.conn.execute("UPDATE document SET status = 'read', pages_read = pages WHERE id = ?", (doc,))
            c.conn.execute("UPDATE event SET document_id = ? WHERE id = ?", (doc, c.event_id))
        s.agent.wake()
        return {"id": doc}

    @app.get("/api/document/{did}", dependencies=private)
    def document(did: int) -> dict[str, Any]:
        d = row("SELECT * FROM document WHERE id = ?", did)
        readings = []
        for r in db.all("SELECT * FROM reading WHERE document_id = ? ORDER BY page_from", did):
            readings.append({**dict(r), "people": [
                {**dict(p), "flags": json.loads(p["flags"])}
                for p in db.all("SELECT * FROM record_person WHERE reading_id = ? ORDER BY id", r["id"])],
                "relations": [dict(x) for x in db.all("SELECT * FROM record_relation WHERE reading_id = ?", r["id"])],
                "compared": [{"name": person_name(x["person_id"]), "outcome": x["outcome"], "detail": x["detail"]}
                             for x in db.all("SELECT * FROM comparison WHERE reading_id = ? AND outcome != 'silent'",
                                             r["id"])]})
        return {**dict(d), "readings": readings,
                "text": s.library.text(d) if d["mime"] == "text/plain" else ""}

    @app.get("/api/document/{did}/page/{number}", dependencies=private)
    def page(did: int, number: int) -> Response:
        d = row("SELECT * FROM document WHERE id = ?", did)
        if d["mime"] == "text/plain" or not 1 <= number <= d["pages"]:
            raise HTTPException(404, "There is no such page.")
        return Response(s.library.page_image(d, number), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/document/{did}/file", dependencies=private)
    def original(did: int) -> FileResponse:
        d = row("SELECT * FROM document WHERE id = ?", did)
        path = s.library.folder / d["file"]
        return FileResponse(path, media_type=d["mime"], filename=f"{d['title'][:80]}{path.suffix}")

    @app.post("/api/document/{did}/read", dependencies=private)
    def read_again(did: int) -> dict[str, bool]:
        d = row("SELECT * FROM document WHERE id = ?", did)
        if not d["ai_allowed"]:
            raise HTTPException(422, "This record is kept away from models. Type in what it says instead.")
        with db.change("you", "document", f"Asked for {d['title']} to be read again", document_id=did) as c:
            for r in db.all("SELECT id FROM reading WHERE document_id = ?", did):
                proposals.withdraw_reading(db, c, r["id"])
                c.conn.execute("DELETE FROM reading WHERE id = ?", (r["id"],))
            c.conn.execute("UPDATE document SET status = 'new', pages_read = 0, attempts = 0, error = '' WHERE id = ?",
                           (did,))
        s.agent.wake()
        return {"ok": True}

    @app.delete("/api/document/{did}", dependencies=private)
    def delete_document(did: int) -> dict[str, bool]:
        d = row("SELECT * FROM document WHERE id = ?", did)
        with db.change("you", "document", f"Deleted {d['title']}") as c:
            for r in db.all("SELECT id FROM reading WHERE document_id = ?", did):
                proposals.withdraw_reading(db, c, r["id"])
            c.conn.execute("DELETE FROM document WHERE id = ?", (did,))
        (s.library.folder / d["file"]).unlink(missing_ok=True)
        return {"ok": True}

    @app.put("/api/document/{did}/reading/{rid}", dependencies=private)
    def correct(did: int, rid: int, body: Reading) -> dict[str, bool]:
        """Save a checked or corrected reading. Matches built on it are worked out again."""
        d = row("SELECT * FROM document WHERE id = ?", did)
        if rid:
            row("SELECT 1 FROM reading WHERE id = ? AND document_id = ?", rid, did)
        with db.change("you", "check", f"Checked the reading of {d['title']}", document_id=did) as c:
            if rid:
                proposals.withdraw_reading(db, c, rid)
                save(c.conn, did, body, "", checked=True, reading_id=rid)
            else:  # typed in from the image, for a record no model may see
                save(c.conn, did, body, "you", pages=(1, d["pages"]), checked=True)
                c.conn.execute("UPDATE document SET status = 'read', pages_read = pages WHERE id = ?", (did,))
        s.agent.wake()
        return {"ok": True}

    # Trail ------------------------------------------------------------------------------

    def trail_rows(sql: str, *args: Any) -> list[dict[str, Any]]:
        result = []
        for e in db.all(sql, *args):
            can_undo = not e["undone"] and e["kind"] in ("approve", "deny", "edit") and db.one(
                "SELECT 1 FROM change WHERE event_id = ?", e["id"]) is not None
            result.append({**dict(e), "person": person_name(e["person_id"]), "can_undo": can_undo})
        return result

    @app.get("/api/trail", dependencies=private)
    def trail(person_id: int = 0, source: str = "", kind: str = "", before: int = 0) -> dict[str, Any]:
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
                "people": [{"id": r["person_id"], "name": person_name(r["person_id"])} for r in db.all(
                    "SELECT DISTINCT e.person_id FROM event e JOIN person p ON p.id = e.person_id "
                    "ORDER BY p.surname, p.given")]}

    @app.post("/api/undo/{eid}", dependencies=private)
    def undo(eid: int) -> dict[str, bool]:
        db.undo(eid)
        s.agent.wake()
        return {"ok": True}

    # Requests ---------------------------------------------------------------------------

    @app.get("/api/requests", dependencies=private)
    def requests() -> dict[str, Any]:
        rows = []
        for r in db.all("SELECT * FROM request ORDER BY status != 'open', id DESC LIMIT 200"):
            c = s.registry.connectors.get(r["source"])
            rows.append({**dict(r), "person": person_name(r["person_id"]), "source_name": c.name if c else r["source"],
                         "limits": c.limits if c else "", "ai_allowed": c.ai_allowed if c else True})
        leads = [{**dict(x), "person": person_name(x["person_id"]),
                  "source_name": s.registry.connectors[x["source"]].name if x["source"] in s.registry.connectors
                  else x["source"]} for x in db.all("SELECT * FROM lead WHERE status = 'open' ORDER BY id DESC "
                                                    "LIMIT 200")]
        return {"requests": rows, "leads": leads}

    @app.post("/api/request/{rid}", dependencies=private)
    def close_request(rid: int, body: Closed) -> dict[str, bool]:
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

    @app.post("/api/lead/{lid}/dismiss", dependencies=private)
    def dismiss_lead(lid: int) -> dict[str, bool]:
        row("SELECT 1 FROM lead WHERE id = ?", lid)
        with db.tx() as conn:
            conn.execute("UPDATE lead SET status = 'dismissed' WHERE id = ?", (lid,))
        return {"ok": True}

    # Sources and settings -----------------------------------------------------------------

    @app.get("/api/sources", dependencies=private)
    def sources() -> list[dict[str, Any]]:
        month = datetime.now(UTC).strftime("%Y-%m")
        result = []
        for c in sorted(s.registry.connectors.values(), key=lambda c: c.order):
            used = db.one("SELECT * FROM source_state WHERE source = ?", c.id)
            result.append({"id": c.id, "name": c.name, "mode": c.mode, "about": c.about, "limits": c.limits,
                           "website": c.website, "kind": c.kind, "ai_allowed": c.ai_allowed,
                           "enabled": s.registry.enabled(c), "missing": s.registry.missing(c),
                           "credentials": [{"name": x.name, "label": x.label, "help_url": x.help_url,
                                            "saved": s.secrets.has(f"source:{c.id}:{x.name}")} for x in c.credentials],
                           "calls": used["calls"] if used and used["month"] == month else 0,
                           "error": used["error"] if used else ""})
        return result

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
        if body.enabled is not None:
            config = s.settings.get()
            chosen = {k: v.model_dump() for k, v in config.sources.items()} | {cid: {"enabled": body.enabled}}
            s.settings.update({"sources": chosen})
            db.log("you", "source", f"Turned {c.name} {'on' if body.enabled else 'off'}", source=c.name)
        with db.tx() as conn:  # a new key or a fresh start deserves an immediate try
            conn.execute("UPDATE source_state SET next_at = '', failures = 0, error = '' WHERE source = ?", (cid,))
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
        return {"settings": config.model_dump(exclude={"sources"}),
                "keys": {e.id: s.secrets.has(f"endpoint:{e.id}") for e in config.endpoints},
                "spent": s.model.spent(),
                "usage": [dict(r) for r in db.all(
                    "SELECT endpoint, model, count(*) AS calls, sum(tokens_in) AS tokens_in, sum(tokens_out) AS "
                    "tokens_out, sum(cost) AS cost FROM usage WHERE at LIKE ? GROUP BY endpoint, model", month + "%")],
                "backups": [{"name": p.name, "size": p.stat().st_size}
                            for p in sorted(db.backup_dir.glob("*.sqlite3"), reverse=True)[:20]]}

    @app.put("/api/settings", dependencies=private)
    def put_settings(body: SettingsIn) -> dict[str, bool]:
        changes = {k: v for k, v in body.settings.items() if k != "sources"}
        try:
            config = s.settings.update(changes)
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = str(problem["loc"][-1]).replace("_", " ") + ": " if problem["loc"] else ""
            raise HTTPException(422, where + problem["msg"].removeprefix("Value error, ")) from exc
        ids = {e.id for e in config.endpoints}
        for eid, key in body.keys.items():
            if eid in ids:
                s.secrets.set(f"endpoint:{eid}", key.strip())
        for r in db.all("SELECT key FROM secret WHERE key LIKE 'endpoint:%'"):
            if r["key"].split(":", 1)[1] not in ids:
                s.secrets.set(r["key"], "")
        s.agent.retry_model()
        db.log("you", "settings", "Changed the settings")
        return {"ok": True}

    @app.get("/api/address-kind", dependencies=private)
    def address_kind(url: str) -> dict[str, bool]:
        return {"local": looks_local(url)}

    @app.post("/api/endpoint/{eid}/test", dependencies=private)
    def test_endpoint(eid: str) -> dict[str, Any]:
        return modeltest.run(s.model, eid)

    @app.post("/api/password", dependencies=private)
    def change_password(body: Password, request: Request, response: Response) -> dict[str, bool]:
        db.set("password", hash_password(body.password))
        with db.tx() as conn:
            conn.execute("DELETE FROM session")
        new_session(response, request)
        return {"ok": True}

    @app.get("/api/export", dependencies=private)
    def export(provisional: bool = False, living: bool = False) -> Response:
        return Response(gedcom.export(db, provisional=provisional, living=living),
                        media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="family-tree.ged"'})

    @app.post("/api/backup", dependencies=private)
    def backup() -> dict[str, str]:
        return {"name": db.backup("manual").name}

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
            raise DocumentError("Records can be added by address only from the National Archives, Library of Congress, "
                                "Internet Archive, JFK Library and Wikimedia. Download others and upload them.")
        try:
            with httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT}) as client, client.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise DocumentError(f"{host} answered with error {r.status_code}.")
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise DocumentError("That file is too large.")
        except httpx.HTTPError as exc:
            raise DocumentError(f"{host} could not be reached.") from exc
        if body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
            raise DocumentError("That address is a web page, not a record image. Use the address of the image itself.")
        return bytes(body)
    raise DocumentError("That address redirects too many times.")

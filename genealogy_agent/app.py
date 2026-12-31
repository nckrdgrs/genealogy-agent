"""The web app and its API. One process also runs the research agent."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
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
    deductions,
    digest,
    gedcom,
    proposals,
    questions,
    relatives,
    reopen,
    stated,
    strategy,
    suggestions,
    track,
    tree,
    waiting,
)
from .actions import ActionLog
from .addresses import PersonPath, PersonQuery, TreePath, answers
from .agent import Agent
from .artifacts import MAX_BYTES, ArtifactError, Library
from .backup import Backups
from .benchmark import Benchmark
from .connectors import Registry
from .connectors.base import SourceError
from .dates import years
from .db import UNDOABLE, Database, UndoError
from .downloads import download as download
from .forms import (
    Appeal,
    Approval,
    CasesOpen,
    DeductionIn,
    Denial,
    FactEdit,
    FactIn,
    MarriageEdit,
    MarriageIn,
    NamedIn,
    NameIn,
    ParentIn,
    Password,
    Paused,
    PersonEdit,
    PersonIn,
    QuestionIn,
    RecordUse,
    RelationIn,
    RelativeIn,
    SettleIn,
    SkipIn,
    TreeEdit,
    TreeIn,
    WaitingIn,
)
from .inbox import Inbox
from .judgetest import JudgeTest
from .llm import ModelClient, ModelError
from .names import full, same_name
from .ocr import OcrError, SecondReader
from .pasted import PasteError
from .routes import Context, records, searches, sources, system
from .settings import Secrets, SettingsFile
from .sign_in import SignIn, hash_password

HERE = Path(str(files("genealogy_agent")))
FACT_TYPES = ("birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization",
              "military", "divorce", "probate", "education", "religion", "other")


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

    def tree_uid(tree_id: int) -> str:
        return str(db.value("SELECT uid FROM tree WHERE id = ?", tree_id))

    def shown_tree(t: Any) -> dict[str, Any] | None:
        return {**dict(t), "treeId": t["uid"]} if t else None

    sign_in = SignIn(db)
    ctx = Context(s, sign_in)
    review = ctx.review
    add_named_person, add_person, check_date = ctx.add_named_person, ctx.add_person, ctx.check_date
    decided, latest, life, person_name = ctx.decided, ctx.latest, ctx.life, ctx.person_name
    public_id, recheck, row, tree_people = ctx.public_id, ctx.recheck, ctx.row, ctx.tree_people
    years_lived = ctx.years_lived
    private = [Depends(ctx.login)]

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

    for area in (records, searches, sources, system):
        app.include_router(area.routes(ctx))
    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")
    return app

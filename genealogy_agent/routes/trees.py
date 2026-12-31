"""Trees, and the people suggested for them."""

from __future__ import annotations

from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

from .. import gedcom, photos, report, suggestions, tree
from ..addresses import PersonQuery, TreePath
from ..artifacts import MAX_BYTES, ArtifactError
from ..db import Change
from ..forms import TreeEdit, TreeIn
from ..names import full
from . import Context

SAMPLE = files("genealogy_agent") / "samples" / "kennedy.ged"


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, review, s = ctx.db, ctx.review, ctx.s
    add_person, life, person_name, public_id = ctx.add_person, ctx.life, ctx.person_name, ctx.public_id
    row, shown_tree, tree_uid, years_lived = ctx.row, ctx.shown_tree, ctx.tree_uid, ctx.years_lived

    @router.get("/api/trees")
    def trees() -> list[dict[str, Any]]:
        result = []
        for t in db.all("SELECT * FROM tree ORDER BY active DESC, name"):
            config = s.settings.get()
            found = tree.slots(db, config.generations, t["root_id"], config.check_known)[1:] if t["root_id"] else []
            result.append({**dict(t), "treeId": t["uid"], "root": person_name(t["root_id"]),
                           "people": len(tree.members(db, t["root_id"])),
                           "slots": {k: sum(x.state == k for x in found) for k in ("settled", "open", "missing")}})
        return result

    @router.post("/api/trees")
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

    def load_file(content: bytes, label: str, name: str,
                  get: Callable[[str], bytes | None] = lambda path: None) -> dict[str, Any]:
        """Take in a family file. ``get`` finds a picture it lists, where one came along."""
        with db.change("you", "tree", f"Imported {label}") as c:
            result = gedcom.import_file(db, c, content)
            result["photos"] = add_photos(c, result, get)
            result["id"] = tree.create(c, name, None)
            result["treeId"] = tree_uid(result["id"])
        ids = result.pop("ids")
        return result | {"first": [{"id": i, "name": person_name(i), "life": life(i)} for i in ids[:50]]}

    def add_photos(c: Change, result: dict[str, Any], get: Callable[[str], bytes | None]) -> int:
        added = missing = papers = 0
        for m in sorted(result.pop("media"), key=lambda m: not m.first):
            data = get(m.path)
            if data is None:
                missing += 1
                continue
            try:
                added += photos.add(s.library, c, m.person_id, data, m.title)
            except ArtifactError:
                papers += 1
        if missing:
            result["warnings"].append(
                f"{missing} picture{'s or papers are' if missing > 1 else ' or paper is'} named in the file but did "
                "not come with it. Import a zip that holds the family file and its pictures to bring them along")
        if papers:
            result["warnings"].append(f"{papers} file{'s are' if papers > 1 else ' is'} not a picture. Add papers "
                                      "under Records, where the agent reads them")
        return added

    @router.post("/api/trees/import")
    def import_file(file: Annotated[UploadFile, File()], name: Annotated[str, Form()] = "") -> dict[str, Any]:
        path = Path(file.filename or "a family file")
        if file.file.read(4) == b"PK\x03\x04":
            content, get = gedcom.unpack(file.file)
            return load_file(content, path.name, name or path.stem, get)
        file.file.seek(0)
        content = file.file.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, "That file is too large.")
        return load_file(content, path.name, name or path.stem)

    @router.post("/api/trees/sample")
    def sample() -> dict[str, Any]:
        data = SAMPLE.read_bytes()
        made = load_file(data, "the Kennedy sample family", "Kennedy sample")
        pid = next(p["id"] for p in made["first"] if p["name"] == "John Fitzgerald Kennedy")
        with db.tx() as conn:
            conn.execute("UPDATE tree SET root_id = ? WHERE id = ?", (pid, made["id"]))
        s.agent.wake()
        return {"id": made["id"], "treeId": made["treeId"], "person_id": pid}

    @router.patch("/api/tree/{tid}")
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

    @router.delete("/api/tree/{tid}")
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

    @router.get("/api/tree/{tid}")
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

        found, guesses, pictures = [], review.estimates(), photos.portraits(db)
        for p in db.all("SELECT id, uid, given, surname, sex, status FROM person ORDER BY id"):
            if p["id"] in everyone:
                info = tree.known(db, p["id"])
                found.append((info.birth_year or 9999, p["id"], {
                    "id": p["id"], "personId": p["uid"], "name": full(p["given"], p["surname"]), "sex": p["sex"],
                    # Set only when both surnames are known, so a card can show one above the other.
                    "married": full(p["given"], info.married[0]) if p["surname"] and info.married else "",
                    "surname": p["surname"], "life": years_lived(info), "status": p["status"],
                    "estimate": next((x.text for x in guesses.get(p["id"], []) if x.type == "birth"), ""),
                    "research": states.get(p["id"], ""), "photo": pictures.get(p["id"], ""),
                    "beyond": p["id"] in beyond}))  # has parents who are drawn only when looking from them
        root = {"id": t["root_id"], "name": person_name(t["root_id"])} if t["root_id"] else None
        return {"tree": shown_tree(t), "root": root,
                "base": base, "generations": s.settings.get().generations,
                "people": [x[2] for x in sorted(found, key=lambda x: x[:2])],  # eldest first
                "links": ties(links), "couples": ties(db.all("SELECT a_id AS a, b_id AS b FROM couple ORDER BY id")),
                "kin": ties([*db.all("SELECT a_id AS a, type, b_id AS b FROM kin ORDER BY id"), *db.all(
                    "SELECT parent_id AS a, CASE kind WHEN 'step' THEN 'step_parent_of' WHEN '' THEN 'other_parent_of' "
                    "ELSE kind || '_parent_of' END AS type, child_id AS b FROM other_parent ORDER BY id")])}

    @router.get("/api/tree/{tid}/report")
    def family_report(tid: TreePath, person_id: PersonQuery = None, generations: int = Query(5, ge=1, le=12),
                      living: bool = False) -> dict[str, Any]:
        """The starting person, or anyone else, and their ancestors, to read or print."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        who = person_id or t["root_id"]
        if who is None:
            raise HTTPException(422, "This tree has no starting person yet.")
        return {"tree": shown_tree(t), **report.build(db, who, generations=generations, living=living)}

    @router.get("/api/tree/{tid}/suggestions")
    def suggested(tid: TreePath, person_id: PersonQuery = None) -> list[dict[str, Any]]:
        """People found in records who belong beside those the tree page shows, but are not in the tree."""
        t = row("SELECT * FROM tree WHERE id = ?", tid)
        return [{**x, "alike": [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)}
                                for i in x["alike"]],
                 "proposed": [{**k, "name": person_name(k["person_id"])} for k in x["proposed"]]}
                for x in suggestions.find(db, person_id or t["root_id"])]

    @router.post("/api/tree/{tid}/suggestions/{rid}/dismiss")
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

    return router

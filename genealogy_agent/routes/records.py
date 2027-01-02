"""Records: adding them, what they say, and the inbox."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError

from .. import corrections, extraction, private, proposals, relatives, tree
from ..addresses import ArtifactPath, ArtifactQuery, PersonPath, RequestQuery
from ..artifacts import CHOSEN_PAGE, MAX_BYTES, ArtifactError, passages
from ..connectors.base import Connector, SourceError
from ..connectors.census import page_1940
from ..connectors.pages import Page, open_page
from ..connectors.web import WebSearch
from ..downloads import download
from ..forms import Address, CensusPage, Closed, Found, LinkIn, NamedIn, PageLink, Pasted, Private, Typed
from ..names import fold, full, same_name, split_full
from ..ocr import notes as ocr_notes
from ..pasted import Draft, PasteError, read_page
from ..printed import read_print
from ..reading import Reading, details_of, save
from . import Context


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, s = ctx.db, ctx.s
    about_living, asset_id, close_request = ctx.about_living, ctx.asset_id, ctx.close_request
    copy_item, life, one_request, person_name = ctx.copy_item, ctx.life, ctx.one_request, ctx.person_name
    public_id, recheck, row, stored = ctx.public_id, ctx.recheck, ctx.row, ctx.stored

    @router.get("/api/artifacts")
    def artifacts(show: Literal["check", "all", "waiting", "failed"] = "all") -> list[dict[str, Any]]:
        where = {"all": "1", "waiting": "d.status = 'new'", "failed": "d.status = 'failed'",
                 "check": "d.kind = 'record' AND EXISTS (SELECT 1 FROM reading r WHERE r.artifact_id = d.id "
                          "AND r.checked = 0)"}[show]
        return [dict(d) for d in db.all(
            f"SELECT d.*, (SELECT count(*) FROM reading r JOIN record_person p ON p.reading_id = r.id "
            f"WHERE r.artifact_id = d.id) AS people, (SELECT count(*) FROM reading r WHERE r.artifact_id = d.id "
            f"AND r.checked = 0) AS unchecked, (SELECT count(DISTINCT person_id) FROM artifact_person x "
            f"WHERE x.artifact_id = d.id) AS linked FROM artifact d WHERE {where} ORDER BY d.id DESC LIMIT 500")]

    @router.get("/api/inbox")
    def inbox_files() -> list[dict[str, Any]]:
        """The files still in the inbox folder, and why. One that was added is moved out, so it is not among them."""
        return [vars(x) for x in s.inbox.files]

    @router.get("/api/inbox/recent")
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

    @router.post("/api/artifacts")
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
                    private.guard(db, s.library, c, doc)
                added.append(doc)
            except ArtifactError as exc:
                problems.append(f"{name}: {exc}")
        s.agent.wake()
        return {"added": added, "assetIds": [asset_id(x) for x in added], "problems": problems}

    @router.post("/api/artifacts/address")
    def from_address(body: Address) -> dict[str, Any]:
        url = body.url.strip()
        return add_from(url, body.title.strip() or Path(urlsplit(url).path).stem or "Record")

    @router.post("/api/artifacts/census")
    def from_census(body: CensusPage) -> dict[str, Any]:
        """A 1940 census page, found by the district and sheet the user looked up."""
        try:
            title, url = page_1940(body.state, body.district, body.sheet)
        except SourceError as exc:
            raise ArtifactError(str(exc)) from exc
        return add_from(url, title, "National Archives")

    def add_from(url: str, title: str, source: str = "") -> dict[str, Any]:
        """Download a record and store it. The rules of each site on the way to it count, redirects included."""
        visited = [url]

        def allowed(at: str) -> None:
            if s.registry.barred(at):
                raise ArtifactError(f"{urlsplit(at).hostname} does not let programs open its pages. Download the "
                                    "record yourself and upload it.")
            visited.append(at)

        allowed(url)
        content = download(url, allowed)
        source = source or urlsplit(url).hostname or ""
        with db.change("you", "artifact", f"Added {title} from {source}", source=source) as c:
            doc, fresh = s.library.add(c, content, title, source=source, url=url,
                                       ai_allowed=all(s.registry.page_ai_allowed(x) for x in visited))
            if not fresh:
                raise ArtifactError("This record is already here.")
            c.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, c.event_id))
            private.guard(db, s.library, c, doc)
        s.agent.wake()
        return stored(doc)

    @router.post("/api/artifacts/typed")
    def typed(body: Typed) -> dict[str, Any]:
        return keep_typed(body)

    @router.post("/api/artifacts/printed/save")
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
                                       ai_allowed=bool(named_source and s.registry.set_aside(named_source)
                                                       and s.registry.ai_allowed(named_source)),
                                       mentions_living=about_living(body.person_id, body.request_id))
            if not fresh:
                raise ArtifactError("This record is already here." + (
                    " Open it under Records and press “Read the file again” to fill it in anew." if file else ""))
            pages = c.conn.execute("SELECT pages FROM artifact WHERE id = ?", (doc,)).fetchone()[0]
            save(c.conn, doc, r, "you", pages=(1, pages), checked=True)
            c.conn.execute("UPDATE artifact SET status = 'read', pages_read = pages WHERE id = ?", (doc,))
            c.conn.execute("UPDATE event SET artifact_id = ? WHERE id = ?", (doc, c.event_id))
            # What was typed counts as well, because a file kept with it may be a scan.
            private.guard(db, s.library, c, doc, [r.transcription, *(full(p.given, p.surname) for p in r.people)])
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

    @router.get("/api/artifact/{did}/draft")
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

    @router.post("/api/artifact/{did}/found")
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

    @router.post("/api/artifacts/pasted")
    def pasted(body: Pasted) -> dict[str, Any]:
        """Fill in the form from a copied record page. Plain code reads it, no model does, and nothing is saved."""
        return shown(read_page(body.text, body.url, body.title, body.source))

    @router.post("/api/artifacts/printed")
    def printed(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        """The same for a record page that was printed to PDF. Nothing is saved yet."""
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
            raise ArtifactError("That is not a PDF, or it is too large.")
        page = read_print(data)
        return shown(read_page(page.text, page.url, page.title))

    @router.post("/api/artifacts/link")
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

        who = tree.known(db, body.person_id) if body.person_id is not None else None

        def drafted(page: Page) -> Draft | None:
            try:
                draft = read_page(page.cells or page.text, page.url, page.title)
            except PasteError:
                return None
            return draft if draft.details >= 3 else None

        def about(page: Page) -> str:
            return passages(page.text, who.names, whole=CHOSEN_PAGE) if who else ""

        try:
            page = open_page(web.http, body.url, allowed, lambda p: drafted(p) is None and not about(p))
            if page.mime == "text/html" or page.mime == "text/plain":
                if draft := drafted(page):
                    return {"draft": shown(draft)}
                near = about(page)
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
            private.guard(db, s.library, ch, doc)
        found_for(doc, body.person_id, body.request_id)
        s.agent.wake()
        return stored(doc)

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
            pid = settled.get(x["record_person_id"])
            fact = proposals.as_fact(x, r["record_date"], r["record_type"])
            held = pid and fact and db.one("SELECT 1 FROM fact WHERE person_id = ? AND type = ? AND date = ? AND "
                                           "place = ? AND value = ? AND source = ?", pid, *fact, title)
            found.append({**x, "about": x["record_person_id"] or "", "held": bool(held),
                          "for": person_name(pid) if pid and fact else ""})
        return found

    @router.post("/api/artifact/{did}/detail/{detail}")
    def use_detail(did: ArtifactPath, detail: int) -> dict[str, str]:
        """Add a detail to the page of the person in the tree it is about."""
        x = row("SELECT d.*, r.record_date, r.record_type, a.title FROM record_detail d "
                "JOIN reading r ON r.id = d.reading_id JOIN artifact a ON a.id = r.artifact_id "
                "WHERE d.id = ? AND a.id = ?", detail, did)
        pid = relatives.identified(db, did).get(x["record_person_id"])
        fact = proposals.as_fact(x, x["record_date"], x["record_type"])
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

    @router.get("/api/artifacts/older")
    def older() -> dict[str, Any]:
        """What reading the older depositions again would take. Its cost is guessed from the ones taken so far."""
        found = older_readings()
        count = extraction.requests(db, found)
        each = db.value("SELECT avg(cost) FROM usage WHERE purpose = 'read' AND cost > 0") or 0
        return {"count": len(found), "requests": count, "dollars": round(each * count, 2),
                "waiting": len(extraction.wanted(db))}

    @router.post("/api/artifacts/older")
    def read_older(did: ArtifactQuery = None) -> dict[str, int]:
        """Have older depositions read again for what was left out. What they hold stays as it is."""
        found = older_readings(did)
        with db.tx() as conn:
            conn.executemany("UPDATE reading SET extent = 'wanted' WHERE id = ?", [(r["id"],) for r in found])
        s.agent.wake()
        return {"count": len(found)}

    @router.get("/api/artifact/{did}")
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

    @router.post("/api/artifact/{did}/files")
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

    @router.get("/api/artifact/{did}/files/{uid}")
    def attached_file(did: ArtifactPath, uid: str, show: bool = False) -> FileResponse:
        x = row("SELECT x.*, a.title FROM attachment x JOIN artifact a ON a.id = x.artifact_id "
                "WHERE x.artifact_id = ? AND x.uid = ?", did, uid)
        path = s.library.folder / x["file"]
        return FileResponse(path, media_type=x["mime"], filename=f"{x['title'][:80]}, {x['name'].lower()}{path.suffix}",
                            content_disposition_type="inline" if show else "attachment")

    @router.get("/api/artifact/{did}/people")
    def named_people(did: ArtifactPath) -> list[dict[str, Any]]:
        """Everyone the artifact names, and how it relates them to people already here."""
        row("SELECT 1 FROM artifact WHERE id = ?", did)
        return [{**x, "personId": public_id(x["person_id"]), "tree_name": person_name(x["person_id"]),
                 "alike": [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)}
                           for i in x["alike"]]} for x in relatives.named(db, did)]

    @router.post("/api/artifact/{did}/people/{rid}")
    def add_named_person(did: ArtifactPath, rid: int, body: NamedIn) -> dict[str, Any]:
        return ctx.add_named_person(did, rid, body)

    @router.get("/api/artifact/{did}/page/{number}/marks")
    def page_marks(did: ArtifactPath, number: int, q: Annotated[list[str], Query(max_length=40)]) -> list[list[float]]:
        """Where the quoted words stand on a page, when the file itself holds its text."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if not 1 <= number <= d["pages"]:
            raise HTTPException(404, "There is no such page.")
        return s.library.marks(d, number, q)

    @router.get("/api/artifact/{did}/page/{number}")
    def page(did: ArtifactPath, number: int) -> Response:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if d["mime"] == "text/plain" or not 1 <= number <= d["pages"]:
            raise HTTPException(404, "There is no such page.")
        return Response(s.library.page_image(d, number), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    @router.get("/api/artifact/{did}/thumbnail")
    def thumbnail(did: ArtifactPath) -> Response:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if d["mime"] == "text/plain":
            raise HTTPException(404, "Text has no picture.")
        return Response(s.library.thumbnail(d), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})

    @router.post("/api/artifact/{did}/person")
    def link_artifact(did: ArtifactPath, body: LinkIn) -> dict[str, bool]:
        return ctx.link_artifact(did, body)

    @router.delete("/api/artifact/{did}/person/{pid}")
    def unlink_artifact(did: ArtifactPath, pid: PersonPath) -> dict[str, bool]:
        row("SELECT 1 FROM artifact_link WHERE artifact_id = ? AND person_id = ?", did, pid)
        with db.change("you", "artifact", f"Unlinked {person_name(pid)} from a record", person_id=pid,
                       artifact_id=did) as c:
            c.conn.execute("DELETE FROM artifact_link WHERE artifact_id = ? AND person_id = ?", (did, pid))
        return {"ok": True}

    @router.get("/api/artifact/{did}/file")
    def original(did: ArtifactPath) -> FileResponse:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        path = s.library.folder / d["file"]
        return FileResponse(path, media_type=d["mime"], filename=f"{d['title'][:80]}{path.suffix}")

    @router.post("/api/artifact/{did}/read")
    def read_again(did: ArtifactPath) -> dict[str, bool]:
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        if not d["ai_allowed"]:
            raise HTTPException(422, "This record is kept away from models. Type in what it says instead.")
        with db.change("you", "artifact", f"Asked for {d['title']} to be read again", artifact_id=did) as c:
            proposals.read_afresh(db, c, did)
        s.agent.wake()
        return {"ok": True}

    @router.post("/api/artifact/{did}/private")
    def keep_private(did: ArtifactPath, body: Private) -> dict[str, bool]:
        """Say whether a record names someone who may be living, which keeps it from hosted models."""
        d = row("SELECT * FROM artifact WHERE id = ?", did)
        said = "is kept from hosted models" if body.private else "may be read by hosted models"
        with db.change("you", "artifact", f"Said that {d['title']} {said}", artifact_id=did) as c:
            c.conn.execute("UPDATE artifact SET mentions_living = ? WHERE id = ?", (int(body.private), did))
        s.agent.retry_model()
        return {"ok": True}

    @router.post("/api/artifact/{did}/ocr")
    def ocr_again(did: ArtifactPath) -> dict[str, bool]:
        row("SELECT 1 FROM artifact WHERE id = ?", did)
        with db.tx() as conn:
            conn.execute("UPDATE reading SET ocr_text = '', ocr_by = '', ocr_error = '' WHERE artifact_id = ?", (did,))
        s.ocr.changed()
        return {"ok": True}

    @router.delete("/api/artifact/{did}")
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

    @router.put("/api/artifact/{did}/reading/{rid}")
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

    return router

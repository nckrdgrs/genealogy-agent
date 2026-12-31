"""Copying and downloading from the Library of Congress newspapers and the Digital Public Library of America."""

from __future__ import annotations

import io
import json
from typing import Any

import httpx
import pypdfium2 as pdfium
import pytest
from conftest import World
from PIL import Image
from test_app import client, inside, start  # noqa: F401
from test_reach import THOMAS, names, site  # noqa: F401

from genealogy_agent.connectors import base
from genealogy_agent.connectors.base import Lead, SourceError
from genealogy_agent.connectors.files import MOST_PAGES, manifest_images
from genealogy_agent.connectors.open_sources import Newspapers
from genealogy_agent.connectors.world import PublicLibrary
from genealogy_agent.migrations import MIGRATIONS

ITEM = "0123456789abcdef0123456789abcdef"
PAGE = "https://www.loc.gov/resource/sn1/1910-05-05/ed-1/?sp=4"
NOTICE = "DIED. Thomas Hawthorne of Millbrook, a son of the late Nathaniel Hawthorne and Hannah Pell. " + "News. " * 40
PDF_AT = "https://tile.loc.gov/storage-services/service/ndnp/ohi/0004.pdf"
IMAGE_AT = "https://tile.loc.gov/image-services/iiif/service:ndnp:ohi:0004/full/pct:12.5/0/default.jpg"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.Connector, "rest", lambda self: None)


def picture(color: str = "white") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80), color).save(out, "JPEG")
    return out.getvalue()


def pdf() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80)).save(out, "PDF")
    return out.getvalue()


def file(data: bytes, mime: str = "image/jpeg") -> httpx.Response:
    return httpx.Response(200, content=data, headers={"content-type": mime})


def newspaper(text: str = NOTICE, **routes: Any) -> dict[str, Any]:
    return {**routes, "0004.pdf": file(pdf(), "application/pdf"), "/image-services/": file(picture()),
            "/resource/sn1/": {"item": {"title": "Millbrook News, May 5, 1910"}, "full_text": text, "page": [
                {"mimetype": "image/jpeg", "url": IMAGE_AT}, {"mimetype": "application/pdf", "url": PDF_AT}]}}


def item(**more: Any) -> dict[str, Any]:
    return {"docs": [{"id": ITEM, "isShownAt": "https://lib.example/1", "dataProvider": {"name": "Wayne Library"},
                      "rights": "http://rightsstatements.org/vocab/NoC-US/1.0/", "sourceResource": {
                          "title": ["Hawthorne family Bible"], "description": "Births of the <b>Hawthornes</b>",
                          "date": [{"displayDate": "1842"}]}, **more}]}


def test_a_newspaper_page_keeps_its_text_and_scan() -> None:
    source = Newspapers(site(newspaper()))
    found = source.fetch(Lead(PAGE, "Millbrook News", PAGE), THOMAS)
    assert found and "Hannah Pell" in found.text and not found.note
    assert [(x.name, x.url) for x in found.attached] == [
        ("Scan of the page", IMAGE_AT.replace("pct:12.5", "pct:50")), ("Text of the whole page", PAGE)]
    # Without the image the PDF is tried. Without either, the text still counts.
    asked: list[str] = []
    found = Newspapers(site(newspaper() | {"/image-services/": httpx.Response(404)}, asked)).fetch(
        Lead(PAGE, "Millbrook News", PAGE), THOMAS)
    assert found and found.attached[0].data.startswith(b"%PDF") and asked[-1] == PDF_AT
    gone = {"0004.pdf": httpx.Response(503), "/image-services/": httpx.Response(503)}
    found = Newspapers(site(newspaper() | gone)).fetch(Lead(PAGE, "Millbrook News", PAGE), THOMAS)
    assert found and "could not be downloaded" in found.note and len(found.attached) == 1


def test_the_right_page_of_an_issue() -> None:
    issue = {"full_text": "x", "resources": [{"files": [
        [{"url": f"https://tile.loc.gov/storage-services/{n}.pdf"}] for n in range(1, 6)]}]}
    asked: list[str] = []
    Newspapers(site({"4.pdf": file(pdf(), "application/pdf"), "/resource/": issue}, asked)).files(PAGE)
    assert asked[-1].endswith("/4.pdf")


@pytest.mark.parametrize(("url", "sheet"), [
    ("https://www.loc.gov/resource/sn1/1910-05-05/ed-1/?sp=4&q=Hawthorne&st=text", "4"),
    ("https://www.loc.gov/item/sn1/1910-05-05/ed-1/", "1"),
    ("https://chroniclingamerica.loc.gov/lccn/sn1/1910-05-05/ed-1/seq-4/#words=x", "4"),
    ("https://chroniclingamerica.loc.gov/lccn/sn1/1910-05-05/ed-1/seq-4.pdf", "4")])
def test_links_to_newspaper_pages(url: str, sheet: str) -> None:
    lead = Newspapers().item(url)
    assert lead and lead.url == f"https://www.loc.gov/resource/sn1/1910-05-05/ed-1/?sp={sheet}"


def test_other_links_are_left_alone() -> None:
    for url in ("https://www.loc.gov/item/2020/", "https://evilloc.gov/resource/sn1/1910-05-05/ed-1/",
                "https://loc.gov.evil.example/resource/sn1/1910-05-05/ed-1/", "https://www.loc.gov/"):
        assert Newspapers().item(url) is None
    assert PublicLibrary().item(f"https://dp.la/item/{ITEM}?q=x") and not PublicLibrary().item("https://dp.la/search")


def library(doc: dict[str, Any], **routes: Any) -> PublicLibrary:
    return PublicLibrary(site({"api.dp.la": doc, **{k.replace("_", "/"): v for k, v in routes.items()}}))


def test_library_scans_and_description() -> None:
    lead = Lead(ITEM, "Hawthorne family Bible", "https://lib.example/1")
    media = ["https://lib.example/a.jpg", "https://lib.example/b.jpg"]
    found = library(item(mediaMaster=media), **{"a.jpg": file(picture()), "b.jpg": file(picture("black"))}).fetch(
        lead, THOMAS)
    assert found and found.kind == "record"
    with pdfium.PdfDocument(found.file) as made:
        assert len(made) == 2
    words = found.attached[0].data.decode()
    assert all(x in words for x in ("Births of the Hawthornes", "Date: 1842", "Wayne Library", "NoC-US", ITEM))

    manifest = {"sequences": [{"canvases": [{"images": [{"resource": {
        "@id": "https://lib.example/a.jpg"}}]}]}]}
    one = picture()
    found = library(item(iiifManifest="https://lib.example/manifest"), manifest=manifest, **{"a.jpg": file(one)}).fetch(
        lead, THOMAS)
    assert found and found.file == one  # a single file is kept as it is


def test_library_items_without_a_scan() -> None:
    lead = Lead(ITEM, "Hawthorne family Bible", "https://lib.example/1")
    page = "<html><body><p>Thomas Hawthorne, son of Nathaniel Hawthorne, was born here in 1842.</p></body></html>"
    found = library(item(), **{"lib.example/1": page}).fetch(lead, THOMAS)
    assert found and not found.file and "son of Nathaniel" in found.text and "Births of" in found.text
    # A site that keeps programs out is not asked for the file.
    asked: list[str] = []
    source = PublicLibrary(site({"api.dp.la": item(mediaMaster=["https://lib.example/a.jpg"]),
                                 "robots.txt": file(b"User-agent: *\nDisallow: /", "text/plain")}, asked))
    found = source.fetch(lead, THOMAS)
    assert found and "asks programs not to" in found.note and not any("a.jpg" in x for x in asked)
    many = [f"https://lib.example/{n}.jpg" for n in range(MOST_PAGES + 1)]
    found = library(item(mediaMaster=many)).fetch(lead, THOMAS)
    assert found and "too many" in found.note
    # Nothing but a title says no more than the link, so the agent leaves it, and the user can still save it.
    bare = {"docs": [{"id": ITEM, "isShownAt": "https://lib.example/1", "sourceResource": {"title": "Bible"}}]}
    assert library(bare).fetch(lead, THOMAS) is None and "Title: Bible" in library(bare).save(lead, None).text
    with pytest.raises(SourceError):
        library({"docs": []}).fetch(lead, THOMAS)


def test_manifests_of_both_versions() -> None:
    service = {"id": "https://i.example/iiif/1"}
    three = {"items": [{"items": [{"items": [{"body": {"id": "https://i.example/x", "service": [service]}}]}]}]}
    assert manifest_images(three) == ["https://i.example/iiif/1/full/max/0/default.jpg"]
    assert manifest_images({"sequences": [{"canvases": [{}]}]}) == [] and manifest_images([]) == []


def test_the_agent_saves_the_scan_beside_the_record(world: World) -> None:
    thomas = world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", "1910", root=True)
    source = world.registry.connectors["loc-newspapers"]
    source.http.transport = site(newspaper(**{"/collections/": {"results": [
        {"id": PAGE, "date": "1910-05-05", "partof_title": "Millbrook News"}]}}))
    source.enabled_by_default = True
    world.model.readings = [{"transcription": NOTICE, "record_type": "obituary", "people": [], "relations": []}] * 20
    world.run()
    [doc] = world.db.all("SELECT * FROM artifact")
    kept = world.library.attached(doc["id"])
    assert [x["mime"] for x in kept] == ["image/jpeg", "text/plain"]
    assert world.db.value("SELECT status FROM lead WHERE person_id = ?", thomas) == "fetched"
    # Backups hold these files too, and put them back.
    assert world.agent.backups.run("daily") and not world.db.get("backup_problem", "")
    scan = world.library.folder / kept[0]["file"]
    scan.unlink()
    assert world.agent.backups.restore_missing() == 1 and scan.exists()
    with world.db.tx() as conn:
        conn.execute("DELETE FROM artifact")
    world.library.delete(doc, kept)
    assert not scan.exists() and not world.db.all("SELECT * FROM attachment")


def test_saving_from_a_link_and_from_a_lead(inside: Any) -> None:  # noqa: F811
    start(inside)
    s = inside.app.state.services
    thomas = s.db.value("SELECT id FROM person")
    s.registry.connectors["loc-newspapers"].http.transport = site(newspaper())
    saved = inside.post("/api/artifacts/link", json={"url": PAGE + "&q=x", "person_id": thomas}).json()
    doc = inside.get(f"/api/artifact/{saved['id']}").json()
    assert (doc["title"], doc["kind"]) == ("Millbrook News, May 5, 1910, page 4", "newspaper")
    assert [p["id"] for p in doc["people"]] == [thomas] and not doc["more_files"]
    scan, whole = doc["attached"]
    path = f"/api/artifact/{saved['id']}/files/"
    r = inside.get(path + scan["uid"])
    assert r.content == picture() and r.headers["content-disposition"].startswith("attachment")
    assert "inline" in inside.get(path + scan["uid"] + "?show=true").headers["content-disposition"]
    assert NOTICE.strip() in inside.get(path + whole["uid"]).text and inside.get(path + "x").status_code == 404
    assert inside.post("/api/artifacts/link", json={"url": PAGE, "person_id": thomas}).status_code == 422

    # A record saved before scans were kept can still get its own.
    with s.db.tx() as conn:
        conn.execute("DELETE FROM attachment")
    assert inside.get(f"/api/artifact/{saved['id']}").json()["more_files"]
    assert inside.post(f"/api/artifact/{saved['id']}/files").json() == {"added": 2}

    # The DPLA needs its key first. A page the agent could not use is saved from the list.
    link = {"url": f"https://dp.la/item/{ITEM}"}
    assert "API key" in inside.post("/api/artifacts/link", json=link).json()["copy"]
    with s.db.tx() as conn:
        lead = conn.execute("INSERT INTO lead (person_id, source, external_id, title, url, data, status) VALUES "
                            "(?, 'dpla', ?, 'Bible', 'https://lib.example/1', ?, 'open')",
                            (thomas, ITEM, json.dumps({}))).lastrowid
    assert not inside.get(f"/api/leads/{thomas}").json()["leads"][0]["can_save"]
    s.secrets.set("source:dpla:api_key", "k" * 32)
    s.registry.connectors["dpla"].http.transport = site({"api.dp.la": item(mediaMaster="https://lib.example/a.jpg"),
                                                         "a.jpg": file(picture())})
    assert inside.get(f"/api/leads/{thomas}").json()["leads"][0]["can_save"]
    saved = inside.post(f"/api/lead/{lead}/save").json()
    doc = inside.get(f"/api/artifact/{saved['id']}").json()
    assert (doc["mime"], doc["attached"][0]["name"]) == ("image/jpeg", "The library's description")
    assert inside.post(f"/api/lead/{lead}/save").status_code == 422
    files = [s.library.folder / x["file"] for x in s.library.attached(saved["id"])]
    assert inside.delete(f"/api/artifact/{saved['id']}").status_code == 200 and not files[0].exists()


def test_a_page_that_does_not_name_the_person_is_kept_as_its_scan() -> None:
    source = Newspapers(site(newspaper("Nobody we know. " * 20)))
    assert source.fetch(Lead(PAGE, "News", PAGE), THOMAS) is None
    found = source.save(Lead(PAGE, "News", PAGE), THOMAS)
    assert found.file == picture() and "Nobody we know" in found.attached[0].data.decode()


def found_page(world: World, text: str, **answers: Any) -> None:
    world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", "1910", root=True)
    source = world.registry.connectors["loc-newspapers"]
    source.http.transport = site({"/collections/": {"results": [
        {"id": PAGE, "date": "1910-05-05", "partof_title": "Millbrook News"}]}, **newspaper(text), **answers})
    source.enabled_by_default = True
    world.model.readings = [{"transcription": text, "record_type": "newspaper", "people": [], "relations": []}] * 20


def test_the_agent_saves_a_page_that_does_not_name_the_person(world: World) -> None:
    found_page(world, "Nobody we know. " * 20)
    world.run()
    [doc] = world.db.all("SELECT * FROM artifact")
    assert doc["mime"] == "image/jpeg" and doc["status"] == "read"
    assert {r["status"] for r in world.db.all("SELECT status FROM lead")} == {"fetched"}  # nothing is left to save
    assert not world.db.all("SELECT * FROM artifact_link")  # it is not yet known to be about them


def test_a_page_with_nothing_to_copy_is_left_as_a_link(world: World) -> None:
    found_page(world, "", **{"/image-services/": httpx.Response(404), "0004.pdf": httpx.Response(404)})
    world.run()
    assert not world.db.all("SELECT * FROM artifact")
    assert {r["status"] for r in world.db.all("SELECT status FROM lead")} == {"open"}


def test_pages_waiting_to_be_saved_by_hand_go_to_the_agent(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne")
    with world.db.tx() as conn:
        for source in ("loc-newspapers", "dpla", "uk-archives"):
            conn.execute("INSERT INTO lead (person_id, source, external_id, title, status) VALUES (?, ?, 'a', 'A', "
                         "'open')", (pid, source))
        dict(MIGRATIONS)[32](conn)
    assert [r["status"] for r in world.db.all("SELECT status FROM lead ORDER BY id")] == ["new", "new", "open"]


def test_the_update_hands_waiting_library_pages_to_the_agent(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne")
    with world.db.tx() as conn:
        for source in ("dpla", "uk-archives"):
            conn.execute("INSERT INTO lead (person_id, source, external_id, title, status) VALUES (?, ?, 'a', 'A', "
                         "'open')", (pid, source))
        conn.execute("DROP TABLE attachment")
        dict(MIGRATIONS)[30](conn)
    assert [r["status"] for r in world.db.all("SELECT status FROM lead ORDER BY id")] == ["new", "open"]

"""Faults found by going through the code: each test is one that failed before it was fixed."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World, certificate
from PIL import Image
from test_app import client, inside, start  # noqa: F401
from test_reach import site
from test_saving import PAGE, file, newspaper, picture

from genealogy_agent import downloads, llm, names, photos, proposals, questions, tree
from genealogy_agent.artifacts import Library
from genealogy_agent.conflicts import dates_differ, span
from genealogy_agent.connectors import base
from genealogy_agent.connectors.base import Attached, Found
from genealogy_agent.connectors.files import gather
from genealogy_agent.court import Wanted
from genealogy_agent.dates import DateParseError, parse_date, years
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.gedcom import _date
from genealogy_agent.matching import agrees, compare
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.names import same_given
from genealogy_agent.settings import EnabledModel, Endpoint
from genealogy_agent.tree import known

# Dates ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["0000", "0000-01", "0000-01-01", "Q1 0000", "0000-Q1", "Jan 0000", "1 Jan 0000",
                                  "BEF 0000", "BEF 0001", "BEF 1 JAN 0001", "AFT 9999", "ABT 0000", "ABT 9999",
                                  "AFT DEC 9999", "BET 0000 AND 1850"])
def test_a_year_no_calendar_has_is_unknown(text: str) -> None:
    with pytest.raises(DateParseError):
        parse_date(text)
    years(text), span(text)  # neither raises


def test_someone_with_year_zero_can_be_looked_up(world: World) -> None:
    p = world.person("Ann", "Hale", "F", birth="1850", place="Ohio", death="0000", root=True)
    assert tree.known(world.db, p).death == (None, None)


def test_a_family_file_with_year_zero_leaves_the_app_working(inside: Any) -> None:  # noqa: F811
    start(inside)
    ged = ("0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Ann /Hale/\n1 SEX F\n1 BIRT\n2 DATE 0000\n1 DEAT\n2 DATE 0000\n"
           "0 TRLR\n")
    r = inside.post("/api/trees/import", files={"file": ("x.ged", ged.encode())}, data={"name": "Hale"})
    assert r.status_code == 200, r.text
    for path in ("/api/people", "/api/home", "/api/counts"):
        assert inside.get(path).status_code == 200


@pytest.mark.parametrize(("text", "span_", "exported"), [
    ("BEF 1900", (None, 1899), "BEF 1900"), ("BEF 12 MAR 1900", (None, 1900), "BEF 12 MAR 1900"),
    ("before March 12, 1900", (None, 1900), "BEF 12 MAR 1900"), ("BEF 1 JAN 1900", (None, 1899), "BEF 1 JAN 1900"),
    ("bef. Jan 1900", (None, 1899), "BEF JAN 1900"), ("AFT 3 MAR 1850", (1850, None), "AFT 3 MAR 1850"),
    ("after 31 Dec 1850", (1851, None), "AFT 31 DEC 1850"), ("AFT MAR 1850", (1850, None), "AFT MAR 1850"),
    ("ABT MAR 1842", (1840, 1844), "ABT MAR 1842"), ("c. 12 March 1842", (1840, 1844), "ABT 12 MAR 1842"),
    ("cal 1842-03", (1840, 1844), "ABT MAR 1842"), ("c1842", (1840, 1844), "ABT 1842"),
    ("BET 12 MAR 1842 AND 3 JUN 1850", (1842, 1850), "BET 12 MAR 1842 AND 3 JUN 1850"),
    ("12 Mar 1842", (1842, 1842), "12 MAR 1842"), ("Q1 1871", (1871, 1871), "BET JAN 1871 AND MAR 1871")])
def test_a_word_before_a_month_or_day_still_counts(text: str, span_: Any, exported: str) -> None:
    parsed = parse_date(text)
    assert years(text) == span_ and _date(text) == exported
    assert parse_date(parsed.norm).norm == parsed.norm and years(parsed.norm) == years(exported) == span_


@pytest.mark.parametrize(("text", "span_"), [
    ("BEF the war of 1900", (None, 1900)), ("aft Easter 1850", (1850, None)), ("abt spring 1842", (1840, 1844)),
    ("spring 1842", (1842, 1842)), ("BEF 30 FEB 1900", (None, 1900))])
def test_an_unreadable_date_is_no_more_exact_than_its_first_word(text: str, span_: Any) -> None:
    assert years(text) == span_


def test_a_record_from_before_the_day_is_not_ruled_out(world: World) -> None:
    assert not dates_differ("BEF 12 MAR 1900", "1899") and dates_differ("BEF 12 MAR 1900", "13 March 1900")
    p = world.person("Thomas", "Hawthorne", "M", birth="12 March 1842", place="Millbrook, Ohio",
                     death="BEF 12 MAR 1900", root=True)
    text, reading = certificate(made="4 May 1895")
    world.record(text, reading)
    world.agent._read_one()
    assert compare(world.db, world.db.one("SELECT * FROM reading"), known(world.db, p)).kind != "different"


# Names ------------------------------------------------------------------------------------------


def test_no_group_of_short_forms_has_only_one_name() -> None:
    assert all(len(g.split()) > 1 for g in names._GROUPS.strip().replace("\n", "|").split("|"))
    for a, b in (("Catherine", "Kate"), ("Eleanor", "Nell"), ("Eleanor", "Ellen"), ("Katherine", "Kate")):
        assert same_given(a, b)
    assert agrees(("Catherine", "Murphy"), ("Kate", "Murphy"))


def test_the_upgrade_compares_again_what_was_passed_over(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    for number, upgrade in MIGRATIONS:
        if number < 36:
            upgrade(old)
    old.execute("PRAGMA user_version = 35")
    old.execute("INSERT INTO person (given, surname, status, origin, created_at) VALUES ('A','B','confirmed','you','')")
    old.execute("INSERT INTO artifact (asset_id, sha256, file, mime, title, kind, status, created_at) "
                "VALUES ('a','a','f','text/plain','t','record','read','')")
    for n, kind in enumerate(("different", "silent", "match", "weak"), 1):
        old.execute("INSERT INTO reading (artifact_id, reader, transcription, created_at) VALUES (1,'m','','')")
        old.execute("INSERT INTO comparison VALUES (?, 1, ?, '')", (n, kind))
    old.close()
    assert {r["outcome"] for r in Database(path).all("SELECT outcome FROM comparison")} == {"match", "weak"}


def test_a_name_in_another_alphabet_does_not_stop_the_agent(world: World) -> None:
    child = world.person("John", "Petrov", "M", birth="1870", place="Ohio", root=True)
    father = world.person("Иван", "Петров", "M", birth="1840", place="Ohio")
    world.parent(child, father, "father")
    for connector in world.registry.connectors.values():
        connector.enabled_by_default = connector.mode == "assisted"
    world.agent._research_one()
    world.run()
    assert not world.db.all("SELECT * FROM event WHERE message LIKE '%IndexError%'")
    assert Wanted("birth", "person", "Иван Петрович", "Петров", None, None, "", "").key == "birth|person иван|-"


# Parents two claims share -----------------------------------------------------------------------


def _two_mothers(world: World) -> tuple[int, int, int]:
    child = world.person("Thomas", "Hale", "M", birth="12 March 1842", place="Millbrook, Ohio", root=True)
    for given, surname, title, born in (("Mary", "Pell", "Birth register", "1810"),
                                        ("Susan", "Crane", "Town book", "1812")):
        who, mother = "Thomas Hale born 12 March 1842 Millbrook, Ohio", f"Mother: {given} {surname}"
        father = f"Father: John Hale born {born}"
        world.record(f"{title}\n{who}\n{father}\n{mother}", {
            "record_type": "birth", "record_date": "1842", "record_place": "Millbrook, Ohio",
            "people": [
                {"id": "p1", "given": "Thomas", "surname": "Hale", "sex": "M", "birth_date": "12 March 1842",
                 "birth_place": "Millbrook, Ohio", "quote": who},
                {"id": "p2", "given": "John", "surname": "Hale", "sex": "M", "birth_date": born, "quote": father},
                {"id": "p3", "given": given, "surname": surname, "sex": "F", "quote": mother}],
            "relations": [
                {"a": "p2", "type": "parent_of", "b": "p1", "stated": True, "quote": father},
                {"a": "p3", "type": "parent_of", "b": "p1", "stated": True, "quote": mother}]}, title=title)
        world.run()
    first, second = (world.db.value("SELECT id FROM proposal WHERE mother_given = ?", x) for x in ("Mary", "Susan"))
    return child, first, second


def test_a_parent_two_claims_share_stays_when_one_is_approved(world: World) -> None:
    child, first, second = _two_mothers(world)
    before = tree.parents(world.db, child)
    assert before["father"]["proposal_id"] == first
    father = before["father"]["parent_id"]
    grandfather = world.person("Amos", "Hale", "M")
    world.parent(father, grandfather, "father")
    proposals.approve(world.db, second, replace=True)
    links = tree.parents(world.db, child)
    assert set(links) == {"father", "mother"} and links["father"]["parent_id"] == father
    assert {(x["status"], x["proposal_id"]) for x in links.values()} == {("confirmed", second)}
    assert world.db.value("SELECT status FROM person WHERE id = ?", father) == "confirmed"
    assert tree.parents(world.db, father)["father"]["parent_id"] == grandfather
    # Only what the approved claim rests on is taken as known of him.
    assert [(f["date"], f["status"]) for f in world.db.all(
        "SELECT * FROM fact WHERE person_id = ? AND type = 'birth'", father)] == [("1812", "confirmed")]
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'approve'"))
    assert tree.parents(world.db, child)["father"]["proposal_id"] == first
    assert tree.parents(world.db, child)["mother"]["proposal_id"] == first


def test_a_name_you_correct_reaches_a_shared_parent(world: World) -> None:
    child, _, second = _two_mothers(world)
    proposals.approve(world.db, second, {"father_given": "John Amos"}, replace=True)
    father = tree.parents(world.db, child)["father"]["parent_id"]
    assert world.db.value("SELECT given FROM person WHERE id = ?", father) == "John Amos"


# People who may be living -----------------------------------------------------------------------


def _family(world: World) -> tuple[int, int]:
    dead = world.person("Thomas", "Hawthorne", "M", birth="12 March 1842", place="Millbrook, Ohio", death="1910",
                        root=True)
    for given, living in (("Wendy", "yes"), ("Albert", "no")):
        kid = world.person(given, "Hawthorne")
        with world.db.change("you", "edit", "x") as c:
            c.update("person", kid, living=living)
        world.parent(kid, dead, "father")
    wife = world.person("Vera", "Stone", "F")
    with world.db.change("you", "edit", "x") as c:
        c.update("person", wife, living="yes")
        tree.add_couple(world.db, c, dead, wife)
    return dead, kid


def test_living_relatives_are_not_named_to_hosted_models(world: World) -> None:
    dead, _ = _family(world)
    world.record(*certificate())
    world.run()
    sent = [p for _, p, private in world.model.prompts if not private]
    assert any("Child: Albert Hawthorne" in p for p in sent)
    assert not any("Wendy" in p or "Vera" in p for p in sent)
    person = known(world.db, dead)
    q = questions.Question(dead, "death", "When?", [], [], False, [])
    assert "Wendy" not in questions.prompt(world.db, q) and "Wendy" in questions.prompt(world.db, q, living=True)
    assert any("Wendy" in x for x in world.agent._facts(person, True))  # kept from hosted models anyway
    world.settings.update({"withhold_living": False})
    assert any("Wendy" in x for x in world.agent._facts(person))


OBITUARY = ("DIED. Thomas Hawthorne of Millbrook, a son of the late Nathaniel Hawthorne. He leaves a great-grandchild, "
            "Wendy Hale of this town. " + "News. " * 40)


@pytest.mark.parametrize("scan", [False, True])
def test_a_saved_page_that_names_someone_living_is_kept_from_hosted_models(world: World, scan: bool) -> None:
    world.person("Thomas", "Hale", "M", death="1940", root=True)
    world.person("Wendy", "Hale", "F")
    web = world.registry.connectors["web-search"]
    attached = [Attached("Text of the whole page", OBITUARY.encode())]
    found = Found("News", "https://x.example/1", file=picture(), attached=attached) if scan else Found(
        "News", "https://x.example/1", text=OBITUARY)
    with world.db.change("agent", "artifact", "Found News") as c:
        doc, _ = world.agent.keep(c, web, found, False)
    assert world.db.value("SELECT mentions_living FROM artifact WHERE id = ?", doc) == 1
    assert "Wendy Hale, who may be living" in world.db.value("SELECT message FROM event ORDER BY id DESC")


def test_so_is_one_from_a_link(inside: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(base.Connector, "rest", lambda self: None)
    start(inside)
    s = inside.app.state.services
    with s.db.change("you", "edit", "x") as c:
        c.insert("person", given="Wendy", surname="Hale", sex="F", status="confirmed", origin="you", created_at="")
    s.registry.connectors["loc-newspapers"].http.transport = site(newspaper(OBITUARY))
    saved = inside.post("/api/artifacts/link", json={"url": PAGE}).json()
    assert s.db.value("SELECT mentions_living FROM artifact WHERE id = ?", saved["id"]) == 1


@pytest.mark.parametrize("with_file", [False, True])
@pytest.mark.parametrize(("given", "kept"), [("Wendy", 1), ("Amos", 0)])
def test_so_is_one_typed_in(inside: Any, with_file: bool, given: str, kept: int) -> None:  # noqa: F811
    start(inside)
    s = inside.app.state.services
    with s.db.change("you", "edit", "x") as c:
        c.insert("person", given="Wendy", surname="Hale", sex="F", status="confirmed", origin="you", created_at="")
    body = {"title": "Notice", "source": "A paper", "url": "", "reading": {
        "record_type": "obituary", "record_date": "1940", "record_place": "Ohio", "transcription": "A notice.",
        "people": [{"id": "p1", "given": given, "surname": "Hale"}], "relations": []}}
    scan = io.BytesIO()
    Image.new("RGB", (60, 80)).save(scan, "PDF")
    r = inside.post("/api/artifacts/printed/save", files={"file": ("x.pdf", scan.getvalue())},
                    data={"body": json.dumps(body)}) if with_file else inside.post("/api/artifacts/typed", json=body)
    assert r.status_code == 200, r.text
    assert s.db.value("SELECT mentions_living FROM artifact WHERE id = ?", r.json()["id"]) == kept


# Scans with 16 bits ------------------------------------------------------------------------------


def deep_scan(kind: str = "TIFF", mode: str = "I;16") -> bytes:
    image = Image.frombytes(mode, (200, 200), b"".join(
        (x * 300).to_bytes(2, "big" if mode.endswith("B") else "little") for _ in range(200) for x in range(200)))
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


def grey(data: bytes) -> int:
    with Image.open(io.BytesIO(data)) as image:
        return int(image.convert("L").getpixel((image.width // 4, image.height // 2)))  # type: ignore[arg-type]


@pytest.mark.parametrize(("kind", "mode"), [("TIFF", "I;16"), ("PNG", "I;16"), ("TIFF", "I;16B")])
def test_a_scan_with_16_bits_is_not_white(world: World, kind: str, mode: str) -> None:
    data = deep_scan(kind, mode)
    with world.db.change("you", "artifact", "x") as c:
        doc, _ = world.library.add(c, data, "scan")
    row = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
    assert 50 <= grey(world.library.page_image(row, 1)) <= 68  # 15000 of 65535
    assert 50 <= grey(photos.prepare(data)) <= 68


def test_nor_are_several_put_in_one_file(world: World) -> None:
    scans = iter([deep_scan(), deep_scan("PNG")])
    with world.db.change("you", "artifact", "x") as c:
        doc, _ = world.library.add(c, gather(["https://x/1", "https://x/2"], lambda u: next(scans), lambda: None), "x")
    row = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
    assert all(50 <= grey(world.library.page_image(row, n)) <= 68 for n in (1, 2))


def test_white_previews_from_before_are_made_again_once(world: World) -> None:
    def add(data: bytes) -> tuple[Any, Path]:
        with world.db.change("you", "artifact", "x") as c:
            doc, _ = world.library.add(c, data, "scan")
        row = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
        world.library.page_image(row, 1)
        return row, next(world.library.folder.glob(f"thumbs/**/{row['asset_id']}_preview_1.jpg"))

    plain = io.BytesIO()
    Image.new("L", (50, 50), 90).save(plain, "PNG")
    (deep, white), (_, fine) = add(deep_scan()), add(plain.getvalue())
    white.write_bytes(picture())
    Library(world.db, world.library.folder)
    assert white.exists()  # this was done when the database was new
    with world.db.tx() as conn:
        conn.execute("DELETE FROM kv WHERE key = 'white pages cleared'")
    again = Library(world.db, world.library.folder)
    assert not white.exists() and fine.exists() and grey(again.page_image(deep, 1)) < 200


# Adding by address -------------------------------------------------------------------------------


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, httpx.Response]]:
    """Stands in for the public archives that records are downloaded from."""
    answers: dict[str, httpx.Response] = {}
    real = httpx.Client
    monkeypatch.setattr(downloads.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda r: answers[str(r.url)]), **kw))
    yield answers


def test_an_address_keeps_to_the_rules_of_its_source(inside: Any, archive: Any) -> None:  # noqa: F811
    start(inside)
    barred, other = "https://catalog.archives.gov/catalogmedia/x/page1.png", "https://www.archives.gov/go.png"
    archive[barred] = file(picture())
    archive[other] = httpx.Response(302, headers={"location": barred})
    for url in (barred, other):
        r = inside.post("/api/artifacts/address", json={"url": url})
        assert r.status_code == 422 and "does not let programs open" in r.text
    inside.app.state.services.registry.overridden = lambda c, settings=None: c.id == "nara-catalog"
    assert inside.post("/api/artifacts/address", json={"url": other}).status_code == 200


@pytest.mark.parametrize("redirected", [False, True])
def test_one_that_bars_ai_has_it_kept_from_models(inside: Any, archive: Any, redirected: bool) -> None:  # noqa: F811
    start(inside)
    inside.post("/api/sources/own", json={"name": "Town papers", "website": "https://www.jfklibrary.org",
                                          "ai": "barred", "programs": "allowed"})
    url, last = "https://www.jfklibrary.org/a.png", "https://www.archives.gov/a.png"
    archive[url] = httpx.Response(302, headers={"location": last}) if redirected else file(picture())
    archive[last] = file(picture())
    doc = inside.post("/api/artifacts/address", json={"url": url}).json()["id"]
    row = inside.app.state.services.db.one("SELECT ai_allowed, status FROM artifact WHERE id = ?", doc)
    assert tuple(row) == (0, "manual")
    assert inside.app.state.services.db.value("SELECT count(*) FROM artifact") == 1


# An overloaded model -----------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "temporary"), [
    ("overloaded_error", True), ("api_error", True), ("rate_limit_error", True), ("timeout_error", True),
    ("invalid_request_error", False)])
def test_trouble_while_an_answer_arrives_is_temporary(kind: str, temporary: bool) -> None:
    begun = {"type": "message_start", "message": {
        "id": "m", "type": "message", "role": "assistant", "content": [], "model": "x", "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}
    failed = {"type": "error", "error": {"type": kind, "message": "Overloaded"}}

    class Server(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for x in (begun, failed):
                self.wfile.write(f"event: {x['type']}\ndata: {json.dumps(x)}\n\n".encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        endpoint = Endpoint(id="a", name="Anthropic", provider="anthropic", hosted=True,
                            base_url=f"http://127.0.0.1:{server.server_port}").choose(EnabledModel(name="x"))
        with pytest.raises(llm.ModelError) as caught:
            llm._anthropic(endpoint, "key", "", "hello", [])
    finally:
        server.shutdown()
        server.server_close()
    assert caught.value.temporary is temporary and ("error 200" in str(caught.value)) is not temporary

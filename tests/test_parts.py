from __future__ import annotations

import io
import json
import os
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import World
from PIL import Image

from genealogy_agent import gedcom
from genealogy_agent.app import HERE
from genealogy_agent.artifacts import ArtifactError, passages
from genealogy_agent.connectors.base import Lead, SourceError
from genealogy_agent.connectors.census import Census1940, Census1950, household_score, page_1940
from genealogy_agent.connectors.open_sources import (
    InternetArchive,
    NationalArchives,
    Newspapers,
    WikiTree,
    states,
    wikitree_date,
)
from genealogy_agent.dates import DateParseError, parse_date, years
from genealogy_agent.db import Database
from genealogy_agent.llm import ModelClient, NotAvailable, parse_json
from genealogy_agent.names import same_given, same_name, search_forms, split_full
from genealogy_agent.reading import Reading, ReadPerson, flags
from genealogy_agent.settings import Endpoint, Settings, SettingsFile, SourceConfig, looks_local
from genealogy_agent.tree import Known, known, maybe_living


@pytest.mark.parametrize(("raw", "norm", "span"), [
    ("12 Mar 1842", "1842-03-12", (1842, 1842)), ("March 12, 1842", "1842-03-12", (1842, 1842)),
    ("abt. 1842", "ABT 1842", (1840, 1844)), ("bef 1900", "BEF 1900", (None, 1899)),
    ("1840–1850", "BET 1840 AND 1850", (1840, 1850)), ("Q1 1871", "1871-Q1", (1871, 1871))])
def test_dates(raw: str, norm: str, span: tuple) -> None:
    assert parse_date(raw).norm == norm
    assert years(raw) == span


def test_unreadable_dates_are_never_guessed() -> None:
    with pytest.raises(DateParseError):
        parse_date("31 Feb 1842")
    assert years("some time ago") == (None, None)
    assert years("Tuesday the 4th inst., 1910") == (1910, 1910)


@pytest.mark.parametrize(("a", "b", "same"), [
    ("William", "Wm.", True), ("Elizabeth Ann", "Lizzie", True), ("John F", "John P", False), ("J.", "John", True),
    ("Thomas", "Theodore", False), ("Mary Augusta", "Augusta", True), ("John", "James", False),
    ("Catherine", "Katharine", True)])
def test_given_names(a: str, b: str, same: bool) -> None:
    assert same_given(a, b) is same and same_given(b, a) is same


def test_full_names() -> None:
    assert same_name(("Thomas", "Hawthorne"), ("Thos", "Hawthorn"))
    assert not same_name(("Thomas", "Hawthorne"), ("Thomas", "Hathaway"))
    assert not same_name(("", ""), ("Thomas", "Hawthorne"))
    assert split_full("Hawthorne, Thomas") == ("Thomas", "Hawthorne")
    assert split_full("Ludwig van Beethoven") == ("Ludwig", "van Beethoven")
    assert search_forms("Joseph Patrick", "Kennedy") == [
        "Joseph Patrick Kennedy", "Joseph Kennedy", "Joseph P. Kennedy"]


def test_reading_flags_what_the_page_does_not_say() -> None:
    page = "Hawthorne, Thomas, son, 8"
    assert flags(ReadPerson(id="1", given="Thomas", surname="Hawthorne", age="8", quote=page), page) == []
    assert flags(ReadPerson(id="1", given="Thomas", age="9", quote=page), page) == [
        "The age is not in the transcription."]
    assert flags(ReadPerson(id="1", given="Thomas", quote="Thomas, a sailor"), page)


def test_a_reading_survives_sloppy_model_output() -> None:
    r = Reading.model_validate({"record_type": "Census ", "people": [{"id": 1, "given": "A", "age": 8, "sex": "male"}],
                                "relations": [{"a": 1, "type": "employer_of", "b": 2}], "record_date": None})
    assert (r.record_type, r.people[0].age, r.people[0].sex, r.relations) == ("census", "8", "M", [])
    assert parse_json('<think>{"x": 1}</think>Here:\n```json\n{"a": {"b": 2}, "c": 3}\n```') == {"a": {"b": 2}, "c": 3}
    with pytest.raises(ValueError):
        parse_json("I cannot help")


def test_the_family_file_round_trip(world: World) -> None:
    data = (HERE / "samples" / "kennedy.ged").read_bytes()
    with world.db.change("you", "tree", "Import") as c:
        assert gedcom.import_file(world.db, c, data)["people"] == 3
    first = gedcom.export(world.db)
    with world.db.change("you", "tree", "Again") as c:
        again = gedcom.import_file(world.db, c, first.encode())
    assert again["reused"] == 3 and world.db.value("SELECT count(*) FROM person") == 3  # nobody is added twice
    assert gedcom.export(world.db).count("1 CHIL") == 1
    joseph = world.db.value("SELECT id FROM person WHERE given = 'Joseph Patrick'")
    info = known(world.db, joseph)
    assert info.birth == (1888, 1888) and info.spouses == [("Rose Elizabeth", "Fitzgerald")]
    assert "2 DATE 6 SEP 1888" in first


def test_every_fact_survives_an_export_and_a_new_import(world: World, tmp_path: Path) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", birth="12 Mar 1842", death="1910")
    cut_in_sign = "x" * 199 + "@" + "y" * 250 + "\n\nwrite to a@b.example\n  and indented"
    cut_at_space = "x" * 199 + " then more"
    facts = [("military", "1862", "Camp Chase, Ohio", "Private, 5th Ohio Infantry", "Muster roll"),
             ("other", "1870", "", cut_in_sign, cut_at_space),
             ("divorce", "1880", "Ohio", "Granted to her", ""),
             ("never married", "", "", "", ""),
             ("occupation", "", "", cut_at_space, "")]
    with world.db.change("you", "edit", "Facts") as c:
        for kind, date, place, value, source in facts:
            c.insert("fact", person_id=pid, type=kind, date=date, place=place, value=value, source=source,
                     status="confirmed")
    text = gedcom.export(world.db)
    assert "@\n2 CONC @" in text  # the two signs that stand for one are on different lines
    new = World(tmp_path / "new")
    with new.db.change("you", "tree", "Import") as c:
        assert gedcom.import_file(new.db, c, text.encode())["warnings"] == []
    found = new.db.all("SELECT * FROM fact WHERE type NOT IN ('birth', 'death') ORDER BY id")
    assert [(f["type"], f["date"], f["place"], f["value"], f["source"]) for f in found] == facts


def test_family_file_problems(world: World) -> None:
    with world.db.change("you", "tree", "Import") as c, pytest.raises(gedcom.GedcomError):
        gedcom.import_file(world.db, c, b"hello there")
    loop = ("0 HEAD\n0 @A@ INDI\n1 NAME A /X/\n0 @B@ INDI\n1 NAME B /X/\n"
            "0 @F1@ FAM\n1 HUSB @A@\n1 CHIL @B@\n0 @F2@ FAM\n1 HUSB @B@\n1 CHIL @A@\n0 TRLR")
    with world.db.change("you", "tree", "Import") as c:
        assert "own ancestor" in str(gedcom.import_file(world.db, c, loop.encode())["warnings"])


def test_living_people_are_hidden_from_exports(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", birth="1990", root=True)
    parent = world.person("Morgan", "Hawthorne", "M")
    world.parent(pid, parent, "father")
    assert maybe_living(world.db, pid) and maybe_living(world.db, parent)
    text = gedcom.export(world.db)
    assert "Avery" not in text and "1990" not in text and "Living" in text
    assert "Avery" in gedcom.export(world.db, living=True)


def test_files(world: World) -> None:
    out = io.BytesIO()
    Image.new("RGBA", (3000, 100), (0, 0, 0, 0)).save(out, "PNG")
    with world.db.change("you", "artifact", "x") as c:
        doc, fresh = world.library.add(c, out.getvalue(), "Scan")
        assert fresh and not world.library.add(c, out.getvalue(), "Same scan")[1]
        for bad in (b"\0\1\2", b"%PDF-1.7 broken", b"\xff\xd8\xff broken", b"   "):
            with pytest.raises(ArtifactError):
                world.library.add(c, bad, "Bad")
    page = Image.open(io.BytesIO(world.library.page_image(world.db.one("SELECT * FROM artifact"), 1)))
    assert page.size[0] == 2400 and page.format == "JPEG"


def test_passages_keep_only_the_part_near_the_name() -> None:
    text = "x " * 5000 + "the late Joseph P. Kennedy, son of Patrick" + " y" * 5000
    near = passages(text, [("Joseph Patrick", "Kennedy")])
    assert "son of Patrick" in near and len(near) < 3200
    assert passages(text, [("Rose", "Fitzgerald")]) == ""


# Settings, keys and spending -------------------------------------------------------------


def test_settings_survive_a_bad_edit(world: World) -> None:
    world.settings.update({"recheck_days": 12})
    good = world.settings.path.read_text()
    world.settings.path.write_text("recheck_days: [oops")
    assert world.settings.get().recheck_days == 12 and "last good settings" in world.settings.error
    world.settings.path.write_text(good.replace("12", "20"))
    assert world.settings.get().recheck_days == 20 and not world.settings.error


def test_a_settings_file_that_cannot_be_read_is_kept(tmp_path: Path) -> None:
    def broken() -> list[str]:
        return [p.read_text() for p in sorted(tmp_path.glob("config.yaml.broken-*"))]

    path = tmp_path / "config.yaml"
    path.write_text("recheck_days: [first")
    settings = SettingsFile(path, env={})
    assert settings.get().recheck_days == Settings().recheck_days and "default settings" in settings.error
    with pytest.raises(ValueError):
        settings.update({"recheck_days": "often"})
    assert broken() == [] and path.read_text() == "recheck_days: [first"  # nothing was saved
    assert settings.update({"recheck_days": 12}).recheck_days == 12
    assert broken() == ["recheck_days: [first"] and not settings.error
    settings.update({"recheck_days": 13})
    assert len(broken()) == 1  # a good file is not copied

    for copy in tmp_path.glob("config.yaml.broken-*"):
        copy.unlink()
    path.write_text("recheck_days: [later")
    assert settings.get().recheck_days == 13 and "last good settings" in settings.error
    settings.update({"generations": 4})
    assert broken() == ["recheck_days: [later"]
    assert (settings.get().recheck_days, settings.get().generations, settings.error) == (13, 4, "")


def test_settings_are_worked_out_once_until_they_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.yaml"
    settings = SettingsFile(path, env={"GENERATIONS": "5"})
    worked_out, over = [], settings.env.over
    monkeypatch.setattr(settings.env, "over", lambda saved: worked_out.append(saved) or over(saved))
    first = settings.get()
    first.recheck_days = 99
    first.sources["wikitree"] = SourceConfig(enabled=False)
    assert settings.get().recheck_days == Settings().recheck_days and "wikitree" not in settings.get().sources
    assert len(worked_out) == 1

    path.write_text("recheck_days: 21\ngenerations: 3")
    os.utime(path, ns=(1, 1))  # a time of its own, however fast this runs
    assert (settings.get().recheck_days, settings.get().generations) == (21, 5) and len(worked_out) == 2
    assert settings.update({"recheck_days": 22}).recheck_days == settings.get().recheck_days == 22
    assert len(worked_out) == 3


def test_finding_the_usable_sources_fetches_the_settings_once(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    for c in world.registry.connectors.values():
        c.enabled_by_default = True
    fetched, get = [], world.settings.get
    monkeypatch.setattr(world.settings, "get", lambda: fetched.append(1) or get())
    assert len(world.registry.ready("assisted")) > 1 and len(fetched) == 1


def test_keys_are_encrypted_and_kept_out_of_the_settings_file(world: World) -> None:
    world.secrets.set("endpoint:a", "sk-very-secret")
    assert world.secrets.get("endpoint:a") == "sk-very-secret"
    world.db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"sk-very-secret" not in world.db.path.read_bytes()
    assert "secret" not in world.settings.path.read_text().split("\n", 1)[1]


def test_local_addresses() -> None:
    assert all(looks_local(u) for u in ("http://localhost:11434/v1", "http://host.docker.internal:1", "http://ollama:1",
                                        "http://192.168.1.4/v1"))
    assert not looks_local("https://api.openai.com/v1")


def endpoint(**kw: object) -> Endpoint:
    return Endpoint.model_validate({"id": "m", "name": "M", "base_url": "https://models.example.com/v1",
                                    "model": "big", "price_in": 1, "price_out": 1, **kw})


def test_privacy_and_spending_rules(world: World) -> None:
    client = ModelClient(world.db, world.settings, world.secrets)
    with pytest.raises(NotAvailable, match="No model"):
        client.check("read")

    def use(**kw: object) -> None:
        world.settings.save(Settings(endpoints=[endpoint(**kw)], reading_endpoint="m", monthly_limit=5))

    use()
    client.check("read")
    with pytest.raises(NotAvailable, match="living"):
        client.check("read", private=True)
    use(price_in=0, price_out=0)
    with pytest.raises(NotAvailable, match="prices"):
        client.check("read")
    with world.db.tx() as conn:
        from genealogy_agent.db import now
        conn.execute("INSERT INTO usage (at, endpoint, model, purpose, tokens_in, tokens_out, cost) "
                     "VALUES (?, 'm', 'big', 'read', 1, 1, 5.0)", (now(),))
    use()
    with pytest.raises(NotAvailable, match="limit"):
        client.check("read")
    use(hosted=False)
    client.check("read", private=True)


def test_the_monthly_limit_is_shared_out_over_the_days(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from genealogy_agent import llm

    class Clock(datetime):
        day_now = 21  # ten days left in a month of thirty

        @classmethod
        def now(cls, tz: object = None) -> datetime:
            return datetime(2026, 6, cls.day_now, 12, tzinfo=UTC)

    def spend(day: int, cost: float) -> None:
        with world.db.tx() as conn:
            conn.execute("INSERT INTO usage (at, endpoint, model, purpose, tokens_in, tokens_out, cost) "
                         "VALUES (?, 'm', 'big', 'read', 1, 1, ?)", (f"2026-06-{day:02d}T10:00:00+00:00", cost))

    monkeypatch.setattr(llm, "datetime", Clock)
    client = ModelClient(world.db, world.settings, world.secrets)
    world.settings.save(Settings(endpoints=[endpoint()], reading_endpoint="m", monthly_limit=5))
    spend(1, 3)
    spend(21, 0.19)
    assert not client.share_spent("m/big")
    spend(21, 0.01)  # a tenth of the two dollars that were left this morning
    assert "$0.20, is spent" in client.share_spent("m/big")
    client.check("read")  # what the user starts still may
    Clock.day_now = 22
    assert not client.share_spent("m/big")
    world.settings.update({"spread_budget": False})
    Clock.day_now = 21
    assert not client.share_spent("m/big")


def test_openai_style_and_anthropic_calls(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[tuple[str, dict, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((self.path, dict(self.headers), body))
            if "response_format" in body:
                self.answer(400, b'{"error": "response_format is not supported"}')
            elif self.path == "/v1/chat/completions":
                self.answer(200, json.dumps({
                    "choices": [{"message": {"content": '{"ok": "openai"}'}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}).encode())
            else:
                events = [
                    {"type": "message_start", "message": {
                        "id": "m", "type": "message", "role": "assistant", "model": "c", "content": [],
                        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0,
                     "delta": {"type": "text_delta", "text": '{"ok": "anthropic"}'}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                     "usage": {"output_tokens": 20}},
                    {"type": "message_stop"}]
                self.answer(200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode(),
                            "text/event-stream")

        def answer(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    world.settings.save(Settings(reading_endpoint="o", reasoning_endpoint="a", endpoints=[
        endpoint(id="o", base_url=base + "/v1"), endpoint(id="a", provider="anthropic", base_url=base)]))
    world.secrets.set("endpoint:a", "key-a")
    client = ModelClient(world.db, world.settings, world.secrets)
    assert client.ask("read", "s", "p", [b"image"]) == {"ok": "openai"}
    assert client.ask("check", "s", "p", [b"image"]) == {"ok": "anthropic"}
    server.shutdown()
    assert [p for p, _, _ in seen] == ["/v1/chat/completions"] * 2 + ["/v1/messages"]
    assert seen[2][2]["messages"][0]["content"][0]["type"] == "image"
    assert any("key-a" in v for v in seen[2][1].values())
    assert client.spent() == pytest.approx((1500 + 30) / 1e6)


# Sources ---------------------------------------------------------------------------------


JOSEPH = Known(1, "Joseph Patrick", "Kennedy", "M", [("Joseph Patrick", "Kennedy")], (1888, 1888), True,
               (1969, 1969), ["East Boston, Suffolk County, Massachusetts"])


def serve(*answers: object) -> httpx.MockTransport:
    queue = list(answers)

    def handle(_: httpx.Request) -> httpx.Response:
        a = queue.pop(0)
        return a if isinstance(a, httpx.Response) else httpx.Response(200, json=a)
    return httpx.MockTransport(handle)


def test_states_come_only_from_places_that_name_them() -> None:
    assert states(["St. Louis, Missouri", "Charleston, West Virginia", "Millbrook"]) == ["missouri", "west virginia"]
    assert states(["Kansas City, Missouri"]) == ["missouri"]


def test_newspapers() -> None:
    source = Newspapers(serve(
        {"results": [{"id": "http://www.loc.gov/resource/sn1/1929-05-19/ed-1/?sp=4&q=x", "date": "1929-05-19",
                      "partof_title": ["Evening Star"]}, {"id": "https://elsewhere.example/1"}]},
        {"resource": {"x": 1}, "page": [
            {"full_text": "P. J. Kennedy died. " + "He leaves a son, Joseph P. Kennedy. " * 4}]}))
    plan = source.plan(JOSEPH)
    assert plan and all(q.params["to"] <= 1963 for q in plan)
    [lead] = source.search(plan[0])
    assert lead.title == "Evening Star, 1929-05-19"
    found = source.fetch(lead, JOSEPH)
    assert found and "leaves a son" in found.text


def test_extra_parameters_keep_the_page_already_in_an_address() -> None:
    asked = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"full_text": "Nobody by that name"})

    source = Newspapers(httpx.MockTransport(handle))
    source.fetch(Lead("1", "Page", "https://www.loc.gov/resource/1/?sp=3&q=x"), JOSEPH)
    assert asked == [{"sp": "3", "q": "x", "fo": "json"}]


def test_wikitree() -> None:
    profile = {"Name": "Kennedy-1", "FirstName": "Joseph", "MiddleName": "Patrick", "LastNameAtBirth": "Kennedy",
               "Gender": "Male", "BirthDate": "1888-09-06", "BirthLocation": "Boston", "Father": 2, "Mother": 3}
    father = {"FirstName": "Patrick", "LastNameAtBirth": "Kennedy", "Gender": "Male", "BirthDate": "1858-01-00"}
    source = WikiTree(serve(
        [{"status": 0, "matches": [profile, {"Id": 9}, {**profile, "Name": "Kennedy-2", "IsLiving": 1}]}],
        [{"status": 0, "items": [{"person": {**profile, "Parents": {"2": father}, "Spouses": []}}]}]))
    [lead] = source.search(source.plan(JOSEPH)[0])
    found = source.fetch(lead, JOSEPH)
    assert found and found.reading
    reading = Reading.model_validate(found.reading)
    assert reading.people[1].birth_date == "1858-01" and reading.relations[0].quote in reading.transcription
    assert wikitree_date("0000-00-00") == ""


def test_1950_census_finds_a_child_listed_without_a_surname() -> None:
    assert household_score(["Doe John", "Mary", "Delores"], "Delores Ann", "Cabral") == 0
    assert household_score(["Cabral manual", "Hild", "Delores A"], "Delores Ann", "Cabral") == 1
    assert household_score(["DELORES CABRAL"], "Delores Ann", "Cabral") == 2
    child = Known(2, "Delores Ann", "Cabral", "F", [], (1944, 1944), True, (1999, 1999), ["Fall River, Massachusetts"])
    page = {"scheduleId": "7", "county": "Bristol", "state": "Massachusetts", "ed": "18-73",
            "image": "1950census/1-Massachusetts/1-Massachusetts-2/1-Massachusetts-2-0004.jpg",
            "names": [{"name": "Cabral manual"}, {"name": "Delores"}]}
    source = Census1950(serve({"results": [{**page, "scheduleId": "6", "names": [{"name": "Doe John"}]}, page]},
                              httpx.Response(200, content=b"image")))
    [query] = source.plan(child)
    assert query.params["state"] == "MA" and not source.plan(replace(JOSEPH, death=(1949, 1949)))
    [lead] = source.search(query)
    assert lead.external_id == "7" and lead.title.endswith("district 18-73, page 4")
    found = source.fetch(lead, child)
    assert found and found.file == b"image"


def test_1940_census_page_by_sheet() -> None:
    base = "population-schedules/vt/addison-county/ed"
    index = {"x": [f"{base}/1-1/m-t0627-1-0000{n}.jpg" for n in (4, 2, 1, 3)] + [f"{base}/1-11/m-t0627-1-00009.jpg"]}
    title, url = page_1940("Vermont", "1-1", "2a", serve(index))
    assert url.endswith("1-00003.jpg") and title == "1940 census, Addison County, VT, district 1-1, sheet 2A"
    assert page_1940("vt", "1-1", "4", serve(index))[1].endswith("1-00004.jpg")
    for state, district, sheet in (("Vermont", "1-1", "61A"), ("Vermont", "9-9", "1A"), ("Atlantis", "1-1", "1A"),
                                   ("Vermont", "1-1", "0"), ("Vermont", "../1", "1A")):
        with pytest.raises(SourceError):
            page_1940(state, district, sheet, serve(index))


def test_archive_and_catalog() -> None:
    archive = InternetArchive(serve({"response": {"docs": [{"identifier": "kennedys", "title": "The Kennedys"}]}},
                                    {"files": [{"name": "scan 7_djvu.txt"}]},
                                    httpx.Response(200, text="Nothing about them")))
    [lead] = archive.search(archive.plan(JOSEPH)[0])
    with pytest.raises(SourceError) as problem:
        archive.fetch(lead, JOSEPH)
    assert problem.value.permanent
    record = {"_source": {"record": {"naId": 77, "title": "Kennedy, Joseph P."}}}
    other = {"_source": {"record": {"naId": 78, "title": "Weather reports"}}}
    catalog = NationalArchives(serve({"body": {"hits": {"hits": [record, other]}}}))
    assert [x.external_id for x in catalog.search(catalog.plan(JOSEPH)[0])] == ["77"]


@pytest.mark.parametrize("answer", [httpx.Response(429, headers={"retry-after": "90"}), httpx.Response(503),
                                    httpx.Response(200, text="<html>outage</html>")])
def test_source_failures_are_temporary(answer: httpx.Response) -> None:
    source = Newspapers(serve(answer))
    with pytest.raises(SourceError) as problem:
        source.fetch(Lead("1", "Page", "https://www.loc.gov/resource/1/"), JOSEPH)
    assert not problem.value.permanent
    assert "Kennedy" not in str(problem.value)


def test_an_added_connector_loads_and_a_broken_one_is_reported(world: World, tmp_path: Path) -> None:
    from genealogy_agent.connectors import Registry

    folder = tmp_path / "connectors"
    folder.mkdir()
    (folder / "good.py").write_text(
        "from genealogy_agent.connectors.base import Connector\nclass CONNECTOR(Connector):\n    id = 'town'\n"
        "    name = 'Town records'\n")
    (folder / "bad.py").write_text("raise RuntimeError('oops')")
    registry = Registry(world.settings, world.secrets, folder)
    assert "town" in registry.connectors and "bad.py" in registry.errors[0]


def test_backups_open_and_a_newer_database_is_refused(world: World) -> None:
    world.person("Thomas", "Hawthorne")
    copy = sqlite3.connect(world.db.backup("test"))
    assert copy.execute("SELECT count(*) FROM person").fetchone()[0] == 1
    world.db.conn.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer version"):
        Database(world.db.path)


def test_the_census_is_searched_for_grown_people_too() -> None:
    amos = Known(1, "Amos", "Reed", "M", [("Amos", "Reed")], (1890, 1890), True, (1961, 1961), ["Millbrook, Ohio"],
                 spouses=[("Ada Jane", "Moss")])
    [query] = Census1950().plan(amos)
    assert query.params["name"] == "Reed Amos" and query.params["kin"] == ["Ada"]
    # A wife was counted under her husband's surname, and a girl at home under her father's.
    ada = replace(amos, given="Ada", surname="Moss", sex="F", married=["Reed"], spouses=[("Amos", "Reed")])
    assert [q.params["surname"] for q in Census1950().plan(ada)] == ["Reed", "Moss"]
    assert [q.params["surname"] for q in Census1950().plan(replace(ada, birth=(1935, 1935)))] == ["Moss"]
    assert "surname=Reed" in Census1940().link(ada) and "with whom" in Census1940().applies(amos)
    assert "child" in Census1940().applies(replace(amos, birth=(1930, 1930)))
    for gone in (replace(amos, death=(1949, 1949)), replace(amos, birth=(1840, 1840), death=(None, None)),
                 replace(amos, birth=(1951, 1951)), replace(amos, birth=(None, None))):
        assert not Census1950().plan(gone)


def test_a_household_with_the_right_wife_comes_first() -> None:
    right = ["Doe John", "Reed Amos", "Ada", "Floyd"]
    assert household_score(right, "Amos", "Reed", ["Ada"]) == 4
    assert household_score(["Reed Amos", "Clara"], "Amos", "Reed", ["Ada"]) == 2
    assert household_score(["Reed Amos", *["Doe John"] * 30, "Reed Ada"], "Amos", "Reed", ["Ada"]) == 2
    assert household_score(["Doe Amos", "Ada"], "Amos", "Reed", ["Ada"]) == 0

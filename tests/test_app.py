from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import yaml
from conftest import FakeModel, addresses, certificate
from numbers_client import TestClient

from genealogy_agent.app import create_app, download
from genealogy_agent.artifacts import ArtifactError
from genealogy_agent.db import insert
from genealogy_agent.llm import list_models
from genealogy_agent.reading import Reading, save
from genealogy_agent.settings import Endpoint

HEAD = {"x-genealogy": "1"}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers=HEAD) as c:
        yield c


@pytest.fixture
def inside(client: TestClient) -> TestClient:
    assert client.post("/api/setup", json={"password": "correct horse"}).status_code == 200
    return client


THOMAS = {"given": "Thomas", "surname": "Hawthorne", "sex": "M", "birth_date": "12 Mar 1842",
          "birth_place": "Millbrook, Ohio", "death_date": "1910"}


def start(client: TestClient) -> int:
    r = client.post("/api/trees", json={"person": THOMAS})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def work(client: TestClient) -> None:
    agent = client.app.state.services.agent  # type: ignore[attr-defined]
    for c in agent.registry.connectors.values():
        if c.mode == "automatic":
            c.enabled_by_default = False
    for _ in range(100):
        if not agent.step():
            return


def test_every_private_page_needs_a_login(client: TestClient) -> None:
    checked = 0
    for path, method in addresses(client.app):  # type: ignore[arg-type]
        if not path.startswith("/api/") or path in ("/api/state", "/api/setup", "/api/login", "/api/logout"):
            continue
        url = path.replace("{pid}", "1").replace("{did}", "1").replace("{rid}", "1").replace("{number}", "1")
        url = url.replace("{lid}", "1").replace("{fid}", "1").replace("{tid}", "1").replace("{cid}", "x")
        url = url.replace("{eid}", "1").replace("{kid}", "1").replace("{nid}", "1")
        assert client.request(method, url.replace("{name}", "x")).status_code == 401, (method, path)
        checked += 1
    assert checked > 125


def test_login_rules(inside: TestClient) -> None:
    assert inside.post("/api/setup", json={"password": "another one"}).status_code == 409
    inside.post("/api/logout")
    assert inside.get("/api/home").status_code == 401
    assert inside.post("/api/login", json={"password": "wrong password"}).status_code == 401
    assert inside.post("/api/login", json={"password": "correct horse"}).status_code == 200
    assert inside.get("/api/home").status_code == 200
    inside.post("/api/logout")
    codes = [inside.post("/api/login", json={"password": "wrong password"}).status_code for _ in range(12)]
    assert codes[-1] == 429


def test_changing_the_password_needs_the_current_one(inside: TestClient) -> None:
    def change(current: str, new: str = "battery staple") -> int:
        return inside.post("/api/password", json={"current": current, "password": new}).status_code

    def sign_in(password: str) -> int:
        return inside.post("/api/login", json={"password": password}).status_code

    assert inside.post("/api/password", json={"password": "battery staple"}).status_code == 422
    assert change("wrong password") == 422
    assert sign_in("battery staple") == 401 and sign_in("correct horse") == 200
    assert change("correct horse") == 200
    assert inside.get("/api/home").status_code == 200  # this browser stays signed in
    assert sign_in("correct horse") == 401 and sign_in("battery staple") == 200
    assert [change("wrong password") for _ in range(10)] == [422] * 10
    assert change("battery staple") == 429 and sign_in("battery staple") == 429


def test_forged_and_misdirected_requests_are_refused(inside: TestClient) -> None:
    assert inside.post("/api/agent", json={"paused": True}, headers={"x-genealogy": ""}).status_code == 403
    assert inside.get("/api/state", headers={"host": "evil.example"}).status_code == 400


def test_the_whole_path_from_a_typed_record_to_an_approved_parent(inside: TestClient) -> None:
    tid = start(inside)
    text, reading = certificate()
    r = inside.post("/api/artifacts/typed", json={"title": "Death record", "source": "FamilySearch",
                                                  "reading": {**reading, "transcription": ""}})
    assert r.status_code == 200, r.text
    work(inside)
    c = inside.get("/api/cases").json()[0]
    assert c["pending"] == 1 and c["strength"] == "probable" and c["ruling"] == "insufficient"
    case = inside.get(f"/api/case/{c['person_id']}").json()
    [p] = detail, = case["claims"]
    assert detail["rulings"][0]["judge"] == "The rules of evidence"  # typed records never go to a model
    assert {x["kind"] for x in detail["reasoning"]} == {"deductive", "inductive"}
    assert detail["evidence"][0]["father"]["given"] == "Nathaniel"
    assert inside.post(f"/api/proposal/{p['id']}/approve", json={}).status_code == 200
    links = lambda: [(k["role"], k["status"], k["strength"]) for k in inside.get(f"/api/tree/{tid}").json()["links"]]  # noqa: E731
    assert sorted(links()) == [("father", "confirmed", "probable"), ("mother", "confirmed", "probable")]
    event = next(e for e in inside.get("/api/trail").json()["events"] if e["kind"] == "approve")
    assert event["can_undo"] and inside.post(f"/api/undo/{event['id']}").status_code == 200
    assert {k[1] for k in links()} == {"provisional"}
    home = inside.get("/api/home").json()
    assert home["waiting"]["claims"] == 1 and home["total"] == 30
    doc = inside.get("/api/artifacts").json()[0]
    assert inside.delete(f"/api/artifact/{doc['id']}").status_code == 200
    assert links() == []


def test_sample_import_and_people(inside: TestClient) -> None:
    first = inside.post("/api/trees/sample").json()
    second = inside.post("/api/trees/sample").json()
    assert first["person_id"] == second["person_id"] and first["id"] != second["id"]
    assert inside.get("/api/state").json()["people"] == 3
    shown = inside.get(f"/api/tree/{first['id']}").json()["people"]
    [father] = [p for p in shown if p["name"] == "Joseph Patrick Kennedy"]
    assert father["life"] == "1888–1969"
    pid = father["id"]
    assert inside.get(f"/api/person/{pid}").json()["children"][0]["name"] == "John Fitzgerald Kennedy"
    assert inside.get("/api/people?q=kenn joseph").json()["people"][0]["id"] == pid
    bad = inside.post(f"/api/person/{pid}/facts", json={"type": "birth", "date": "long ago"})
    assert bad.status_code == 422 and "12 Mar 1842" in bad.json()["detail"]
    assert "Kennedy" in inside.get("/api/export").text


def test_uploads_and_pages(inside: TestClient) -> None:
    from genealogy_agent.modeltest import CERTIFICATE, render

    r = inside.post("/api/artifacts", files=[("files", ("death.jpg", render(CERTIFICATE), "image/jpeg")),
                                             ("files", ("virus.exe", b"MZ\0\0", "image/jpeg"))]).json()
    assert len(r["added"]) == 1 and "virus.exe" in r["problems"][0]
    page = inside.get(f"/api/artifact/{r['added'][0]}/page/1")
    assert page.headers["content-type"] == "image/jpeg"
    assert inside.get(f"/api/artifact/{r['added'][0]}/page/2").status_code == 404


def test_settings_and_sources(inside: TestClient) -> None:
    end = {"id": "home", "name": "Home", "base_url": "http://ollama:11434/v1", "model": "m", "hosted": False}
    ok = inside.put("/api/settings", json={"settings": {"endpoints": [end], "reading_endpoint": "home"},
                                           "keys": {"home": "sk-hidden"}})
    assert ok.status_code == 200, ok.text
    shown = inside.get("/api/settings")
    assert shown.json()["keys"] == {"home": True} and "sk-hidden" not in shown.text
    bad = inside.put("/api/settings", json={"settings": {"reading_endpoint": "nowhere"}})
    assert bad.status_code == 422
    catalog = next(s for s in inside.get("/api/sources").json() if s["id"] == "nara-catalog")
    assert catalog["missing"]
    inside.post("/api/source/nara-catalog", json={"credentials": {"api_key": "k-hidden"}, "enabled": False})
    after = inside.get("/api/sources")
    catalog = next(s for s in after.json() if s["id"] == "nara-catalog")
    assert not catalog["missing"] and not catalog["enabled"] and "k-hidden" not in after.text


def test_one_copy_of_the_app_per_data_folder(inside: TestClient, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Another copy"):
        create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False)


@pytest.mark.parametrize("url", ["http://www.loc.gov/x.jpg", "https://localhost/x", "https://evilloc.gov/x",
                                 "https://169.254.169.254/latest", "https://loc.gov.evil.example/x"])
def test_records_are_fetched_only_from_known_archives(url: str) -> None:
    with pytest.raises(ArtifactError, match="only from"):
        download(url)


def test_home_reports_a_misspelled_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOURCES_OFF", "wikitree,wikitee")
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers=HEAD) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        assert [w for w in c.get("/api/home").json()["warnings"] if "SOURCES_OFF" in w] == [
            "SOURCES_OFF in .env names a source that does not exist: wikitee."]


def test_a_restored_backup_gets_its_records_back_at_the_next_start(tmp_path: Path) -> None:
    def open_app() -> TestClient:
        return TestClient(create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key",
                                     run_agent=False, hosts=["testserver"]), headers=HEAD)

    with open_app() as c:
        assert c.post("/api/setup", json={"password": "correct horse"}).status_code == 200
        assert c.post("/api/artifacts", files={"files": ("bible.txt", b"Thomas, born 1842")}).status_code == 200
        made = c.post("/api/backup").json()
        assert made["problem"] == ""
        assert c.get("/api/settings").json()["records"] == {"saved": 1, "total": 1, "problem": ""}
    data = tmp_path / "data"
    shutil.rmtree(data / "library")
    for old in data.glob("genealogy.sqlite3*"):
        old.unlink()
    shutil.copy(data / "backups" / made["name"], data / "genealogy.sqlite3")
    with open_app() as c:
        assert c.post("/api/login", json={"password": "correct horse"}).status_code == 200
        assert c.get("/api/artifact/1/file").content == b"Thomas, born 1842"


def test_appeals_are_filed_and_withdrawn_from_the_cases_screen(inside: TestClient) -> None:
    start(inside)
    s = inside.app.state.services  # type: ignore[attr-defined]
    text, reading = certificate(kind="obituary")
    with s.db.change("you", "artifact", "Added") as c:
        doc, _ = s.library.add(c, text.encode(), "Obituary", kind="newspaper")
        save(c.conn, doc, Reading.model_validate({**reading, "transcription": text}), "model")
        c.conn.execute("UPDATE artifact SET status = 'read' WHERE id = ?", (doc,))
    work(inside)
    [claim] = s.db.all("SELECT * FROM proposal")
    s.db.conn.execute("UPDATE ruling SET edition = 0")
    assert inside.get("/api/appeals").json() == {"older": 1, "waiting": 0}
    assert inside.post("/api/appeals").json() == {"filed": 1}
    assert inside.get("/api/appeals").json() == {"older": 0, "waiting": 1}
    assert inside.get("/api/cases").json()[0]["on_appeal"]
    work(inside)  # no model is set, so it waits and says so
    assert any("second look you asked for is waiting" in b for b in inside.get("/api/home").json()["blockers"])
    assert inside.delete("/api/appeals").json() == {"withdrawn": 1}
    url = f"/api/proposal/{claim['id']}/appeal"
    assert inside.post(url, json={"grounds": "x" * 1001}).status_code == 422
    assert inside.post(url, json={"grounds": "The dates agree."}).status_code == 200
    assert inside.post(url, json={}).status_code == 422
    shown = inside.get(f"/api/case/{claim['child_id']}").json()["claims"][0]
    assert shown["appeal"]["grounds"] == "The dates agree."
    assert inside.delete(url).status_code == 200 and inside.get("/api/appeals").json()["waiting"] == 0
    assert inside.delete("/api/proposal/999/appeal").status_code == 404


OLD_CONFIG = {
    "endpoints": [
        {"id": "ollama", "name": "Ollama", "provider": "openai", "base_url": "http://ollama:11434/v1",
         "model": "library/qwen3:8b", "hosted": False, "price_in": 0, "price_out": 0, "max_tokens": 9000,
         "timeout": 900},
        {"id": "openai", "name": "OpenAI", "provider": "openai", "base_url": "https://api.openai.com/v1",
         "model": "big", "hosted": True, "price_in": 2, "price_out": 8, "max_tokens": 16000, "timeout": 600}],
    "reading_endpoint": "ollama", "reasoning_endpoint": "ollama", "judge_endpoint": "openai", "monthly_limit": 7}


def test_settings_from_before_an_endpoint_had_several_models_carry_over(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "config.yaml").write_text(yaml.safe_dump(OLD_CONFIG))
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers=HEAD) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        app.state.services.secrets.set("endpoint:openai", "sk-old")
        shown = c.get("/api/settings").json()
        s = shown["settings"]
        assert (s["reading_endpoint"], s["judge_endpoint"]) == ("ollama/library/qwen3:8b", "openai/big")
        assert s["endpoints"][0]["models"] == [
            {"name": "library/qwen3:8b", "price_in": 0, "price_out": 0, "max_tokens": 9000}]
        assert s["endpoints"][0]["timeout"] == 900 and s["monthly_limit"] == 7
        judge = app.state.services.model.check("judge")
        assert (judge.model, judge.price_out, judge.endpoint_id) == ("big", 8, "openai")
        assert c.put("/api/endpoint/ollama/model", json={"name": "gemma"}).status_code == 200
        after = c.get("/api/settings").json()
        assert [m["name"] for m in after["settings"]["endpoints"][0]["models"]] == ["library/qwen3:8b", "gemma"]
        assert after["settings"]["reading_endpoint"] == "ollama/library/qwen3:8b" and after["keys"]["openai"]
        assert "model" not in yaml.safe_load((tmp_path / "data" / "config.yaml").read_text())["endpoints"][0]


def test_models_are_enabled_priced_given_jobs_and_turned_off(inside: TestClient) -> None:
    host = {"id": "home", "name": "Home", "base_url": "http://ollama:11434/v1", "hosted": False}
    url = "/api/endpoint/home/model"
    assert inside.put(url, json={"name": "a"}).status_code == 404
    inside.put("/api/settings", json={"settings": {"endpoints": [host]}})
    assert not inside.get("/api/state").json()["has_model"]
    assert inside.put(url, json={"name": "a"}).status_code == 200
    assert inside.put(url, json={"name": "b", "price_in": 1.5}).status_code == 200
    s = inside.get("/api/settings").json()["settings"]
    assert (s["reading_endpoint"], s["reasoning_endpoint"], s["judge_endpoint"]) == ("home/a", "home/a", "")
    assert s["endpoints"][0]["models"][1]["price_in"] == 1.5
    assert inside.put(url, json={"name": "b", "price_in": -1}).status_code == 422
    assert inside.put(url, json={"name": "a", "enabled": False}).status_code == 422  # it has jobs
    jobs = {"reading_endpoint": "home/b", "reasoning_endpoint": "home/b"}
    assert inside.put("/api/settings", json={"settings": jobs}).status_code == 200
    assert inside.put(url, json={"name": "a", "enabled": False}).status_code == 200
    s = inside.get("/api/settings").json()["settings"]
    assert [m["name"] for m in s["endpoints"][0]["models"]] == ["b"]
    assert inside.put("/api/settings", json={"settings": {"judge_endpoint": "home/a"}}).status_code == 422
    assert inside.get("/api/endpoint/nowhere/models").status_code == 404


def test_endpoints_are_asked_which_models_they_offer(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, dict]] = []
    reply = httpx.Response(200)

    def get(url: str, headers: dict, timeout: float) -> httpx.Response:
        sent.append((url, headers))
        return reply

    monkeypatch.setattr("genealogy_agent.llm.httpx.get", get)
    home = Endpoint(id="h", name="Home", base_url="http://ollama:11434/v1")
    claude = Endpoint(id="c", name="Anthropic", provider="anthropic")
    reply = httpx.Response(200, json={"data": [
        {"id": "b", "pricing": {"prompt": "0.0000025", "completion": "-1"}}, {"id": "a"}, {"other": 1}]})
    assert list_models(home, "") == [{"name": "a", "price_in": 0, "price_out": 0},
                                     {"name": "b", "price_in": 2.5, "price_out": 0}]
    assert [m["name"] for m in list_models(claude, "k")] == ["a", "b"]
    assert sent[0] == ("http://ollama:11434/v1/models", {})
    assert sent[1][0] == "https://api.anthropic.com/v1/models?limit=1000" and sent[1][1]["x-api-key"] == "k"
    list_models(Endpoint(id="o", name="OpenRouter", base_url="https://openrouter.ai/api/v1"), "k")
    assert sent[2][0] == "https://openrouter.ai/api/v1/models?output_modalities=text,decisions"
    with pytest.raises(Exception, match="API key"):
        list_models(claude, "")
    reply = httpx.Response(200, json={"data": None})  # Ollama with nothing pulled yet
    assert list_models(home, "") == []
    for reply, why in ((httpx.Response(404), "does not list"), (httpx.Response(401), "refused the key"),  # noqa: B007
                       (httpx.Response(200, text="hello"), "expected format")):
        with pytest.raises(Exception, match=why):
            list_models(home, "")


def test_leads_are_grouped_by_person(inside: TestClient) -> None:
    start(inside)
    other = inside.post("/api/trees", json={"person": {"given": "Ada", "surname": "Moss"}, "activate": False}).json()
    db = inside.app.state.services.db  # type: ignore[attr-defined]
    thomas = db.value("SELECT id FROM person WHERE given = 'Thomas'")
    with db.tx() as conn:
        for n in range(1200):  # nobody's leads may be crowded out by someone else's
            conn.execute("INSERT INTO lead (person_id, source, external_id, title, status) VALUES (?, 'wikitree', ?, "
                         "'Page', ?)", (thomas, str(n), "open" if n < 2 else "fetched"))
        conn.execute("INSERT INTO lead (person_id, source, external_id, title) VALUES (?, 'gone', 'x', 'Old page')",
                     (other["person_id"],))
        insert(conn, "request", person_id=thomas, source="familysearch", title="Parents", why="Why", created_at="")
    [only] = inside.get("/api/leads").json()
    assert (only["person_id"], only["prepared"], only["open"], only["followed"]) == (thomas, 1, 2, 1198)
    assert [p["name"] for p in inside.get("/api/leads?trees=all").json()] == ["Thomas Hawthorne", "Ada Moss"]
    page = inside.get(f"/api/leads/{thomas}").json()
    assert len(page["leads"]) == 1200 and page["requests"][0]["source_name"] == "FamilySearch"
    assert inside.get(f"/api/leads/{other['person_id']}").json()["leads"][0]["source_name"] == "gone"
    assert inside.get("/api/leads/999").status_code == 404


def test_the_action_log_can_be_filtered_and_paged(inside: TestClient) -> None:
    start(inside)
    s = inside.app.state.services  # type: ignore[attr-defined]
    for n in range(5):
        with s.actions.run("Discovery", f"Search {n}", 1):
            with s.actions.run("Request", f"GET https://example.org/100%_{n}") as request:
                if n == 1:
                    request.fail("down")
    with s.actions.run("Ruling", "The parents") as action:
        action.detail = "Justified"

    def ask(query: str) -> dict:
        return inside.get("/api/actions?" + query).json()

    first = ask("limit=2")
    assert [x["label"] for x in first["steps"]] == ["The parents", "Search 4"] and first["more"]
    assert first["counts"] == {"running": 0, "failed": 1, "success": 6, "all": 6}
    rest = ask(f"before={first['steps'][-1]['id']}")
    assert [x["label"] for x in rest["steps"]] == ["Search 3", "Search 2", "Search 1", "Search 0"] and not rest["more"]
    [failed] = ask("status=failed")["steps"]
    assert failed["label"] == "Search 1" and failed["requests"][0]["detail"] == "down"
    assert failed["person"] == "Thomas Hawthorne"
    assert [x["label"] for x in ask("q=100%25_3")["steps"]] == ["Search 3"]
    with pytest.raises(OSError), s.actions.run("Discovery", "Search 5"), s.actions.run("Request", "GET x"):
        raise OSError("down")
    assert ask("")["counts"]["success"] == 6  # a step that failed is never listed as a success
    assert ask("q=100x")["steps"] == [] and len(ask("person_id=1")["steps"]) == 5
    assert [x["label"] for x in ask("phase=Ruling&q=justif")["steps"]] == ["The parents"]
    choices = inside.get("/api/actions/choices").json()
    assert choices["phases"] == ["Discovery", "Request", "Ruling"]
    assert choices["people"][0]["name"] == "Thomas Hawthorne"


def test_home_charts_every_place_in_the_ancestry(inside: TestClient) -> None:
    assert inside.get("/api/home").json()["chart"] == []  # before there is a tree
    start(inside)
    thomas = inside.get("/api/people").json()["people"][0]
    made = inside.post(f"/api/person/{thomas['id']}/parent",
                       json={"role": "father", "given": "Nathaniel", "surname": "Hawthorne"})
    assert made.status_code == 200, made.text
    home = inside.get("/api/home").json()
    me, father, mother = home["chart"][:3]
    assert [x["number"] for x in home["chart"]] == list(range(1, home["total"] + 2))
    assert me["name"] == "Thomas Hawthorne" and me["personId"] == thomas["personId"]
    assert father["name"] == "Nathaniel Hawthorne" and not father["claimed"]
    assert mother["state"] == "missing" and mother["child_id"] == thomas["id"] and not mother["personId"]


def test_the_menu_counts_are_those_of_the_home_page(inside: TestClient) -> None:
    def same() -> dict[str, int]:
        waiting = inside.get("/api/counts").json()["waiting"]
        assert waiting == inside.get("/api/home").json()["waiting"]
        return waiting

    assert set(same().values()) == {0}  # before there is a tree
    start(inside)
    text, reading = certificate()
    s = inside.app.state.services  # type: ignore[attr-defined]
    s.agent.model = FakeModel()
    with s.db.change("you", "artifact", "Added") as c:
        doc, _ = s.library.add(c, text.encode(), "Death record", kind="record")
        save(c.conn, doc, Reading.model_validate({"transcription": text, **reading}), "test")
        c.conn.execute("UPDATE artifact SET status = 'read', pages_read = 1 WHERE id = ?", (doc,))
    work(inside)
    waiting = same()
    assert waiting["claims"] == 1 and waiting["readings"] == 1
    inside.post("/api/logout")
    assert inside.get("/api/counts").status_code == 401


def test_the_page_can_load_its_own_fonts(client: TestClient) -> None:
    css = client.get("/style.css").text
    fonts = re.findall(r"url\((fonts/[^)]+)\)", css)
    assert fonts and all(client.get("/" + f).status_code == 200 for f in fonts)


def test_a_question_for_the_family_is_asked_until_answered(inside: TestClient) -> None:
    r = inside.post("/api/trees", json={"person": {"given": "Ada", "surname": "Reed", "sex": "F"}})
    assert r.status_code == 200
    question = inside.get("/api/ask").json()["question"]
    assert question["kind"] == "died"
    inside.patch(f"/api/person/{question['person_id']}", json={"living": "no"})
    question = inside.get("/api/ask").json()["question"]
    assert question["kind"] == "birth"
    assert inside.post("/api/ask/skip", json={"key": question["key"]}).json() == {"question": None}


def test_a_doubt_about_approved_parents_is_shown_and_answered(inside: TestClient) -> None:
    pid = start(inside)
    model = FakeModel()
    s = inside.app.state.services  # type: ignore[attr-defined]
    s.agent.model = model
    for kind, father in (("baptism", "Nathaniel Hawthorne"), ("marriage", "Silas Hawthorne")):
        text, reading = certificate(kind=kind, made="1842" if kind == "baptism" else "1865", father=father)
        with s.db.change("you", "artifact", kind) as c:
            doc, _ = s.library.add(c, text.encode(), kind, kind="record")
            save(c.conn, doc, Reading.model_validate({"transcription": text, **reading}), "test")
            c.conn.execute("UPDATE artifact SET status = 'read', pages_read = 1 WHERE id = ?", (doc,))
        work(inside)
        if kind == "baptism":
            assert inside.post("/api/proposal/1/approve", json={}).status_code == 200
    assert inside.get("/api/cases").json()[0]["doubted"]
    shown = {x["id"]: x["doubt"] for x in inside.get(f"/api/case/{pid}").json()["claims"]}
    assert "Silas Hawthorne" in shown[1]["reasons"][0] and shown[2] is None
    assert inside.get("/api/home").json()["waiting"]["doubts"] == 0  # the open claim counts for the same case
    assert inside.post("/api/proposal/1/keep").status_code == 200
    assert inside.post("/api/proposal/1/reopen").status_code == 422
    assert not inside.get("/api/cases").json()[0]["doubted"]


def test_the_other_details_of_a_record_are_shown_kept_and_used(inside: TestClient) -> None:
    start(inside)
    text, reading = certificate()
    lines = "Buried at Oak Hill, 6 May 1910\nThe mill burned"
    more = [{"about": "p1", "type": "burial", "label": "Burial", "date": "6 May 1910", "place": "Oak Hill",
             "quote": "Buried at Oak Hill, 6 May 1910"}, {"type": "event", "value": "The mill burned"}]
    doc = inside.post("/api/artifacts/typed", json={"title": "Certificate", "source": "Family papers", "reading": {
        **reading, "transcription": f"{text}\n{lines}", "details": more}}).json()["id"]
    r = inside.get(f"/api/artifact/{doc}").json()["readings"][0]
    burial, mill = r["details"]
    assert burial["about"] == r["people"][0]["id"] and mill["about"] == "" and burial["for"] == ""
    assert inside.post(f"/api/artifact/{doc}/detail/{burial['id']}").status_code == 422  # nobody in the tree yet
    thomas = inside.get("/api/people").json()["people"][0]
    inside.post(f"/api/artifact/{doc}/people/{r['people'][0]['id']}", json={"person_id": thomas["id"]})
    burial = inside.get(f"/api/artifact/{doc}").json()["readings"][0]["details"][0]
    assert burial["for"] == "Thomas Hawthorne" and not burial["held"]
    assert inside.post(f"/api/artifact/{doc}/detail/{mill['id']}").status_code == 422
    assert inside.post(f"/api/artifact/{doc}/detail/{burial['id']}").json() == {"name": "Thomas Hawthorne"}
    assert inside.post(f"/api/artifact/{doc}/detail/{burial['id']}").status_code == 409
    assert inside.get(f"/api/artifact/{doc}").json()["readings"][0]["details"][0]["held"]
    facts = inside.get(f"/api/person/{thomas['personId']}").json()["facts"]
    assert [(f["date"], f["place"]) for f in facts if f["type"] == "burial"] == [("6 May 1910", "Oak Hill")]


def test_older_depositions_are_read_again_only_when_asked(inside: TestClient) -> None:
    start(inside)
    text, reading = certificate()
    db = inside.app.state.services.db
    library = inside.app.state.services.library
    with db.change("agent", "artifact", "Added") as c:
        doc, _ = library.add(c, text.encode(), "Certificate")
        save(c.conn, doc, Reading.model_validate({**reading, "transcription": text}), "a model")
        c.conn.execute("UPDATE reading SET extent = ''")
    assert inside.get("/api/artifacts/older").json() == {"count": 1, "requests": 1, "dollars": 0, "waiting": 0}
    assert inside.get(f"/api/artifact/{doc}").json()["older"] == 1
    assert inside.post("/api/artifacts/older").json() == {"count": 1}
    assert inside.get("/api/artifacts/older").json()["waiting"] == 1

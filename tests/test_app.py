from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import certificate
from fastapi.testclient import TestClient

from genealogy_agent.app import create_app, download
from genealogy_agent.documents import DocumentError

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
    for route in client.app.routes:  # type: ignore[attr-defined]
        path = getattr(route, "path", "")
        if not path.startswith("/api/") or path in ("/api/state", "/api/setup", "/api/login", "/api/logout"):
            continue
        for method in route.methods:
            url = path.replace("{pid}", "1").replace("{did}", "1").replace("{rid}", "1").replace("{number}", "1")
            url = url.replace("{lid}", "1").replace("{fid}", "1").replace("{eid}", "1").replace("{cid}", "x")
            assert client.request(method, url.replace("{name}", "x")).status_code == 401, (method, path)
            checked += 1
    assert checked > 35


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


def test_forged_and_misdirected_requests_are_refused(inside: TestClient) -> None:
    assert inside.post("/api/agent", json={"paused": True}, headers={"x-genealogy": ""}).status_code == 403
    assert inside.get("/api/state", headers={"host": "evil.example"}).status_code == 400


def test_the_whole_path_from_a_typed_record_to_an_approved_parent(inside: TestClient) -> None:
    inside.post("/api/start", json={"given": "Thomas", "surname": "Hawthorne", "sex": "M", "birth_date": "12 Mar 1842",
                                    "birth_place": "Millbrook, Ohio", "death_date": "1910"})
    text, reading = certificate()
    r = inside.post("/api/documents/typed", json={"title": "Death record", "source": "FamilySearch",
                                                  "reading": {**reading, "transcription": ""}})
    assert r.status_code == 200, r.text
    work(inside)
    [p] = inside.get("/api/proposals").json()
    assert p["strength"] == "proven"
    detail = inside.get(f"/api/proposal/{p['id']}").json()
    assert detail["evidence"][0]["father"]["given"] == "Nathaniel"
    assert inside.post(f"/api/proposal/{p['id']}/approve", json={}).status_code == 200
    assert [s["state"] for s in inside.get("/api/tree").json()["slots"][:3]] == ["proven"] * 3
    event = next(e for e in inside.get("/api/trail").json()["events"] if e["kind"] == "approve")
    assert event["can_undo"] and inside.post(f"/api/undo/{event['id']}").status_code == 200
    assert inside.get("/api/tree").json()["slots"][1]["state"] == "unproven"
    home = inside.get("/api/home").json()
    assert home["waiting"]["proposals"] == 1 and home["total"] == 30
    doc = inside.get("/api/documents").json()[0]
    assert inside.delete(f"/api/document/{doc['id']}").status_code == 200
    assert inside.get("/api/tree").json()["slots"][1]["state"] == "missing"


def test_sample_import_and_people(inside: TestClient) -> None:
    assert inside.post("/api/sample").status_code == 200
    assert inside.post("/api/sample").status_code == 409
    assert inside.post("/api/sample?replace=true").status_code == 200
    slots = inside.get("/api/tree").json()["slots"]
    assert slots[1]["name"] == "Joseph Patrick Kennedy" and slots[1]["life"] == "1888–1969"
    pid = slots[1]["person_id"]
    assert inside.get(f"/api/person/{pid}").json()["children"][0]["name"] == "John Fitzgerald Kennedy"
    assert inside.get("/api/people?q=kenn joseph").json()["people"][0]["id"] == pid
    bad = inside.post(f"/api/person/{pid}/facts", json={"type": "birth", "date": "long ago"})
    assert bad.status_code == 422 and "12 Mar 1842" in bad.json()["detail"]
    assert "Kennedy" in inside.get("/api/export").text


def test_uploads_and_pages(inside: TestClient) -> None:
    from genealogy_agent.modeltest import CERTIFICATE, render

    r = inside.post("/api/documents", files=[("files", ("death.jpg", render(CERTIFICATE), "image/jpeg")),
                                             ("files", ("virus.exe", b"MZ\0\0", "image/jpeg"))]).json()
    assert len(r["added"]) == 1 and "virus.exe" in r["problems"][0]
    page = inside.get(f"/api/document/{r['added'][0]}/page/1")
    assert page.headers["content-type"] == "image/jpeg"
    assert inside.get(f"/api/document/{r['added'][0]}/page/2").status_code == 404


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
    with pytest.raises(DocumentError, match="only from"):
        download(url)

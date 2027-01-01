from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import World
from numbers_client import TestClient

from genealogy_agent import logs
from genealogy_agent.app import create_app

log = logging.getLogger("genealogy_agent.inbox")
PASSWORD = "correct horse"


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[logs.Journal]:
    made = logs.start(tmp_path / "logs")
    yield made
    logs.stop()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False),
                    base_url="http://localhost", headers={"X-Genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": PASSWORD})
        yield c
    logs.stop()


def texts(journal: logs.Journal, **asked: Any) -> list[str]:
    return [x["text"] for x in journal.page(**asked)["entries"]]


def test_entries_come_newest_first_by_level_part_and_words(journal: logs.Journal) -> None:
    log.debug("A detail")
    log.info("Took in %s", "a census")
    logging.getLogger("genealogy_agent.agent.core").warning("A census source is down")
    assert texts(journal) == ["A census source is down", "Took in a census", "A detail"]
    assert texts(journal, level="normal") == ["A census source is down", "Took in a census"]
    assert texts(journal, area="Records", text="CENSUS") == ["Took in a census"]
    first = journal.page(limit=2)
    assert first["more"] and texts(journal, before=first["entries"][-1]["id"]) == ["A detail"]
    assert texts(journal, after=first["entries"][1]["id"]) == ["A census source is down"]


def test_an_error_shows_where_it_went_wrong(journal: logs.Journal) -> None:
    try:
        raise ValueError("no such page")
    except ValueError:
        log.exception("Could not read it")
    (entry,) = journal.page(level="error")["entries"]
    assert "test_an_error_shows" in entry["trace"] and entry["trace"].endswith("ValueError: no such page")
    assert "no such page" in journal.as_text()


def test_the_log_outlives_a_restart_and_a_damaged_line(tmp_path: Path, journal: logs.Journal) -> None:
    log.info("Before")
    with (tmp_path / "logs" / "app.log").open("a") as file:
        file.write('{"id": 2, "text": "cut sh\n[]\n')
    again = logs.start(tmp_path / "logs")
    log.info("After")
    assert texts(again) == ["After", "Before"]
    ids = [x["id"] for x in again.page()["entries"]]
    assert ids == sorted(set(ids), reverse=True)


def test_the_files_stay_small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logs, "FILE_BYTES", 2000)
    logs.start(tmp_path)
    for n in range(200):
        log.info("Line %d", n)
    logs.stop()
    files = list(tmp_path.iterdir())
    assert len(files) == logs.OLD_FILES + 1 and all(x.stat().st_size <= 2000 for x in files)


def test_keys_are_taken_out_everywhere(tmp_path: Path, journal: logs.Journal, world: World,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    key = "s3cret/key+value"
    world.secrets.set("source:trove:api_key", key)
    try:
        raise ValueError(f"https://example.org/?key={key}")
    except ValueError:
        log.exception("Failed with %s and s3cret%%2Fkey%%2Bvalue", key)
    for kept in (journal.as_text(), (tmp_path / "logs" / "app.log").read_text(), capsys.readouterr().err):
        assert "s3cret" not in kept
    assert "•••" in journal.as_text()


def test_libraries_do_not_log_addresses(journal: logs.Journal) -> None:
    logging.getLogger("httpx").info("HTTP Request: GET https://example.org/?key=abc")
    assert texts(journal) == []


def test_work_shows_in_the_log(journal: logs.Journal, world: World) -> None:
    with pytest.raises(RuntimeError), world.agent.actions.run("Discovery", "Search the archive"):
        raise RuntimeError("it is closed")
    world.person("Thomas", "Hawthorne", root=True)
    world.run()
    said = "\n".join(texts(journal))
    assert "Failed Discovery: Search the archive" in said and "it is closed" in said
    assert "History, you, edit: Added Thomas" in said
    assert "Now: " in said


def test_a_change_taken_back_is_not_logged_as_history(journal: logs.Journal, world: World) -> None:
    with pytest.raises(RuntimeError), world.db.change("you", "edit", "Never happened"):
        raise RuntimeError("stop")
    assert not any("Never happened" in x for x in texts(journal))


def test_the_page_needs_a_login_and_never_holds_a_password(client: TestClient) -> None:
    assert client.post("/api/login", json={"password": "wrong password"}).status_code == 401
    client.post("/api/password", json={"current": PASSWORD, "password": "short"})
    page = client.get("/api/logs").json()
    said = client.get("/api/logs/file").text
    assert any("A wrong password was entered" in x["text"] for x in page["entries"])
    assert "POST /api/login answered with 401" in said and "body.password" in said
    assert PASSWORD not in said and "wrong password\"" not in said and "short\"" not in said
    client.cookies.clear()
    assert client.get("/api/logs").status_code == 401 and client.get("/api/logs/file").status_code == 401


def test_what_pages_ask_for_all_the_time_is_left_out(client: TestClient) -> None:
    for _ in range(3):
        client.get("/api/logs")
        client.get("/api/actions")
    client.get("/api/trees")
    said = client.get("/api/logs/file").text
    assert "GET /api/trees" in said and "GET /api/actions" not in said and "GET /api/logs " not in said

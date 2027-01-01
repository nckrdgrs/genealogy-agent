"""The optional browser container, for pages that are empty until their scripts run."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World
from numbers_client import TestClient
from test_app import client, inside, start  # noqa: F401
from test_reach import PAGE, THOMAS, names, site  # noqa: F401

from genealogy_agent import scripts
from genealogy_agent.connectors import pages
from genealogy_agent.connectors.assisted import Ancestry
from genealogy_agent.connectors.base import USER_AGENT, Http, Lead, SourceError
from genealogy_agent.connectors.browser import Browser, BrowserDown
from genealogy_agent.connectors.web import WebSearch
from genealogy_agent.connectors.world import PublicLibrary
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.settings import Settings, SettingsFile

EMPTY = "<body><div id=root></div><script src=/app.js></script></body>"
ON = Settings(browser=True)


class Container:
    """Stands in for the container: gives these answers in turn, each a page or the address one leads to."""

    def __init__(self, *answers: str | httpx.Response, settings: Settings = ON) -> None:
        self.answers = list(answers)
        self.asked: list[dict[str, str]] = []
        self.browser = Browser(lambda: settings, httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://web-scrape:8090/render"
        self.asked.append(json.loads(request.content))
        answer = self.answers.pop(0)
        if isinstance(answer, httpx.Response):
            return answer
        moved = answer if answer.startswith("http") else ""
        return httpx.Response(200, json={"html": "" if moved else answer, "moved": moved})


def read(container: Container | None, routes: dict[str, Any], asked: list[str] | None = None,
         lacks: Any = lambda p: "Hawthorne" not in p.text) -> pages.Page:
    http = Http("Web", site({"robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /barred"), **routes},
                            asked))
    http.browser = container.browser if container else None
    robots = pages.Robots(http)

    def allowed(url: str) -> None:
        pages.public(url)
        robots.check(url)
    return pages.open_page(http, "https://family.example/h", allowed, lacks)


# The settings and the client -------------------------------------------------------------


def test_the_switch_is_off_until_it_is_turned_on(tmp_path: Path) -> None:
    def file(**env: str) -> SettingsFile:
        return SettingsFile(tmp_path / "a.yaml", env=env)
    s = file().get()
    assert not s.browser and s.browser_address == "http://web-scrape:8090"
    s = file(BROWSER="true", BROWSER_URL="http://localhost:8090/").get()
    assert s.browser and s.browser_address == "http://localhost:8090"
    assert "BROWSER_URL" in file(BROWSER_URL="localhost").env.errors[0]
    assert Browser(lambda: ON).on and not Browser(Settings).on
    assert not Browser(lambda: Settings(browser=True, browser_address="")).on


def test_every_source_has_the_browser_and_the_switch_works_at_once(world: World) -> None:
    world.settings.update({"own_sources": [{"id": "own-site-a", "name": "A", "website": "https://a.example/"}]})
    world.registry.load_own()
    assert "own-site-a" in world.registry.connectors
    assert all(c.http.browser is world.registry.browser for c in world.registry.connectors.values())
    for on in (False, True, False):
        world.settings.update({"browser": on})
        assert world.registry.browser.on is on


@pytest.mark.parametrize(("answer", "why"), [
    (httpx.Response(502, json={"error": "The page took too long."}), "took too long"),
    (httpx.Response(500, text="oops"), "error 500"), (httpx.Response(200, text="<html>"), "Check the address"),
    (httpx.Response(200, json=[]), "Check the address"), (httpx.Response(200, json={"html": 5}), "Check the address")])
def test_trouble_with_the_container_is_explained(answer: httpx.Response, why: str) -> None:
    with pytest.raises(BrowserDown, match=why):
        Container(answer).browser.render("https://a.example/", "", "me")


def test_a_container_that_is_not_there() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no")
    with pytest.raises(BrowserDown, match="could not be reached"):
        Browser(lambda: ON, httpx.MockTransport(refuse)).test("me")


# Opening a page ---------------------------------------------------------------------------


def test_scripts_are_run_when_something_is_lacking() -> None:
    c = Container(PAGE)
    page = read(c, {"/h": EMPTY})
    assert "son of Nathaniel Hawthorne" in page.text and page.title == "The Hawthornes"
    assert page.url == "https://family.example/h" and page.links[0][0] == "https://family.example/person/7"
    assert c.asked == [{"url": "https://family.example/h", "html": EMPTY, "user_agent": USER_AGENT}]


def test_the_browser_is_left_alone_when_it_is_not_needed() -> None:
    c, off = Container(), Container(settings=Settings())
    read(off, {"/h": EMPTY})
    read(Container(settings=Settings(browser=True, browser_address="")), {"/h": EMPTY})
    read(None, {"/h": EMPTY})
    read(c, {"/h": EMPTY}, lacks=None)
    read(c, {"/h": "<p>Nothing</p>"})  # no scripts
    read(c, {"/h": PAGE + "<script></script>"})  # nothing is lacking
    read(c, {"/h": httpx.Response(200, text="<script>", headers={"content-type": "text/plain"})}, lacks=None)
    with pytest.raises(SourceError):
        read(c, {"/h": httpx.Response(403, html=EMPTY)})
    assert not c.asked and not off.asked


def test_a_container_that_fails_leaves_the_page_as_it_was() -> None:
    page = read(Container(httpx.Response(502, json={"error": "No."})), {"/h": EMPTY.replace("<div", "Hello<div")})
    assert page.text == "Hello"


def test_where_scripts_lead_is_checked_like_any_address() -> None:
    asked: list[str] = []
    for bad in ("http://192.168.1.1/admin", "https://family.example/barred", "http://inside.example/"):
        c = Container(bad)
        assert read(c, {"/h": EMPTY}, asked).url == "https://family.example/h" and len(c.asked) == 1
    assert not any("192.168" in a or "inside" in a or "/barred" in a for a in asked)


def test_where_scripts_lead_is_opened() -> None:
    c = Container("https://other.example/new")
    assert read(c, {"/h": EMPTY, "/new": PAGE}).url == "https://other.example/new" and len(c.asked) == 1
    c = Container("https://other.example/new", PAGE)
    assert "Hawthorne" in read(c, {"/h": EMPTY, "/new": EMPTY}).text
    assert [x["url"] for x in c.asked] == ["https://family.example/h", "https://other.example/new"]


def test_scripts_cannot_lead_round_in_circles() -> None:
    c = Container("https://family.example/h#top")
    assert read(c, {"/h": EMPTY}).url == "https://family.example/h" and len(c.asked) == 1
    c = Container(*(f"https://family.example/n{n}" for n in range(9)))
    read(c, {"/h": EMPTY, "/n": EMPTY})
    assert len(c.asked) == 3


@pytest.mark.parametrize("answer", ["https://family.example/login?next=h",
                                    "<html><head><title>Just a moment...</title></head></html>"])
def test_sign_in_pages_and_puzzles_still_stop_the_app(answer: str) -> None:
    with pytest.raises(pages.TurnedAway):
        read(Container(answer), {"/h": EMPTY})


# The places that open pages ------------------------------------------------------------------


def test_web_search_uses_it() -> None:
    web = WebSearch(site({"robots.txt": httpx.Response(404), "/h": EMPTY}))
    lead = Lead("x", "Thomas", "https://family.example/h")
    with pytest.raises(SourceError, match="not named"):
        web.fetch(lead, THOMAS)
    web.http.browser = Container(PAGE).browser
    found = web.fetch(lead, THOMAS)
    assert found and "son of Nathaniel Hawthorne" in found.text


def test_an_overridden_source_uses_it() -> None:
    source = Ancestry(site({"ancestry.com": EMPTY}))
    source.overridden = True
    [query] = source.plan(THOMAS)
    with pytest.raises(SourceError, match="without a browser or a sign-in"):
        source.search(query)
    source.http.browser = Container(EMPTY).browser
    with pytest.raises(SourceError, match="without a sign-in"):
        source.search(query)
    result = "<a href='https://www.ancestry.com/r/1'>Thomas Hawthorne 1842</a>"
    source.http.browser = Container(result, PAGE).browser
    [lead] = source.search(query)
    found = source.fetch(lead, THOMAS)
    assert found and found.kind == "clue" and "Hannah Pell" in found.text


def test_the_pages_of_libraries_use_it() -> None:
    library = PublicLibrary(site({"robots.txt": httpx.Response(404), "lib.example": EMPTY}))
    container = Container(PAGE)
    library.http.browser = container.browser
    assert library._shown("https://lib.example/1", None) == (b"", "") and not container.asked
    assert "Hannah Pell" in library._shown("https://lib.example/1", THOMAS)[1]


def test_a_link_uses_it_and_the_container_can_be_tested(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    s = inside.app.state.services  # type: ignore[attr-defined]
    thomas = inside.get("/api/people").json()["people"][0]["id"]
    s.registry.connectors["web-search"].http.transport = site({"robots.txt": httpx.Response(404), "/h": EMPTY})
    record = "<table>" + "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in (
        ("Name", "Thomas Hawthorne"), ("Birth Date", "12 Mar 1842"), ("Birthplace", "Millbrook, Ohio"),
        ("Father's Name", "Nathaniel Hawthorne"), ("Mother's Name", "Hannah Pell"))) + "</table>"
    container = Container(PAGE, record, "<body>It works</body>", "<body></body>")
    s.registry.browser.transport = container.browser.transport

    def link() -> Any:
        return inside.post("/api/artifacts/link", json={"url": "https://a.example/h", "person_id": thomas}).json()
    assert "could not find Thomas" in link()["copy"] and not container.asked
    assert inside.put("/api/settings", json={"settings": {"browser": True}}).status_code == 200
    doc = inside.get(f"/api/artifact/{link()['id']}").json()
    assert doc["kind"] == "clue"
    assert link()["draft"]["reading"]["people"][0]["given"] == "Thomas"
    inside.put("/api/settings", json={"settings": {"browser": False}})  # the test does not need the switch
    assert inside.post("/api/browser/test").json()["message"].startswith("Connected")
    r = inside.post("/api/browser/test")
    assert r.status_code == 422 and "did not run" in r.json()["detail"]
    inside.put("/api/settings", json={"settings": {"browser_address": ""}})
    assert "address first" in inside.post("/api/browser/test").json()["detail"]


def test_both_requests_need_a_sign_in(client: TestClient) -> None:  # noqa: F811
    assert client.post("/api/browser/test").status_code == client.post("/api/browser/retry").status_code == 401


# Counting, and trying failed pages again -------------------------------------------------------


def outcome(*answers: str | httpx.Response, settings: Settings = ON, **routes: Any) -> list[tuple[str, str]]:
    c, noted = Container(*answers, settings=settings), []  # type: ignore[var-annotated]
    c.browser.note = lambda host, what: noted.append((host, what))
    try:
        read(c, {"/h": EMPTY, **{f"/{k}": v for k, v in routes.items()}})
    except pages.TurnedAway:
        noted.append(("", "raised"))
    return noted


def test_what_came_of_each_page_is_told_once() -> None:
    here, other = "family.example", "https://other.example/new"
    assert outcome(PAGE) == [(here, "helped")]
    for answer in (EMPTY, "https://family.example/h", "http://192.168.1.1/"):
        assert outcome(answer) == [(here, "lacking")]
    assert outcome(httpx.Response(502)) == [(here, "down")]
    assert outcome("https://family.example/login") == [(here, "stopped"), ("", "raised")]
    assert outcome(other, new=PAGE) == outcome(other, PAGE, new=EMPTY) == [(here, "helped")]
    assert outcome(other, new="<p>Nothing</p>") == [(here, "lacking")]
    assert outcome(other, httpx.Response(502), new=EMPTY) == [(here, "down")]
    assert outcome(settings=Settings()) == outcome(h=PAGE) == []


def test_counting_never_loses_a_page() -> None:
    c = Container(PAGE)
    c.browser.note = lambda host, what: 1 / 0  # type: ignore[assignment, return-value]
    assert "Hawthorne" in read(c, {"/h": EMPTY}).text


def failing(world: World, page: Any) -> dict[str, Any]:
    """A world where web search finds one page for Thomas, which is this one."""
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", "1910", root=True)
    routes = {"/search": {"results": [{"url": "https://family.example/h", "title": "Thomas Hawthorne"}]},
              "robots.txt": httpx.Response(404), "family.example/h": page}
    world.registry.connectors["web-search"].http.transport = site(routes)
    world.settings.update({"web_address": "http://searxng:8080", "sources": {"web-search": {"enabled": True}}})
    return routes


def lead(world: World) -> tuple[str, int]:
    [row] = world.db.all("SELECT status, unrun FROM lead")
    return row["status"], row["unrun"]


@pytest.mark.parametrize(("page", "answer", "unrun"), [
    (EMPTY, None, 1), (EMPTY, EMPTY, 0), (EMPTY, httpx.Response(502), 1), ("<p>Nothing</p>", None, 0),
    (httpx.Response(403, html=EMPTY), None, 0), (EMPTY, "https://family.example/login", 0)])
def test_a_failed_page_says_whether_its_scripts_might_help(world: World, page: Any, answer: Any, unrun: int) -> None:
    failing(world, page)
    if answer is not None:
        world.settings.update({"browser": True})
        world.registry.browser.transport = Container(answer).browser.transport
    world.run()
    assert lead(world) == ("failed", unrun) and scripts.waiting(world.db) == unrun


def test_failed_pages_are_opened_again_when_asked(world: World) -> None:
    failing(world, EMPTY)
    world.run()
    world.settings.update({"browser": True})
    container = Container(PAGE)
    world.registry.browser.transport = container.browser.transport
    world.run()
    assert lead(world) == ("failed", 1) and not container.asked  # not by itself
    assert scripts.retry(world.db) == 1 and scripts.retry(world.db) == 0
    assert len(world.db.all("SELECT 1 FROM event WHERE message LIKE 'Asked the agent to open 1 web page again,%'")) == 1
    world.model.readings.append({"transcription": "x"})
    world.run()
    assert lead(world) == ("fetched", 0) and len(container.asked) == 1


def test_the_numbers(world: World) -> None:
    nothing = scripts.summary(world.db)
    assert nothing == {"pages": 0, "helped": 0, "lacking": 0, "stopped": 0, "down": 0, "since": "", "waiting": 0,
                       "sites": []}
    for host, what in (("b.example", "helped"), ("b.example", "lacking"), ("b.example", "down"),
                       ("a.example", "stopped"), ("a.example", "helped"), ("c.example", "down")):
        scripts.note(world.db, host, what)
    found = scripts.summary(world.db)
    assert (found["pages"], found["helped"], found["lacking"], found["stopped"], found["down"]) == (4, 2, 1, 1, 2)
    assert found["since"] and [(x["host"], x["pages"]) for x in found["sites"]] == [
        ("a.example", 2), ("b.example", 2), ("c.example", 0)]


def test_the_button_needs_both_switches(inside: TestClient) -> None:  # noqa: F811
    db = inside.app.state.services.db  # type: ignore[attr-defined]
    start(inside)
    with db.tx() as conn:
        conn.execute("INSERT INTO lead (person_id, source, external_id, title, status, unrun) "
                     "VALUES (1, 'web-search', 'x', 'Thomas', 'failed', 1)")
    assert inside.get("/api/settings").json()["scripts"]["waiting"] == 1

    def retry() -> Any:
        return inside.post("/api/browser/retry")
    assert "browser container first" in retry().json()["detail"]
    inside.put("/api/settings", json={"settings": {"browser": True}})
    assert retry().status_code == 422 and "web search first" in retry().json()["detail"]
    inside.post("/api/source/web-search", json={"enabled": True})
    assert retry().json() == {"pages": 1} and retry().json() == {"pages": 0}
    assert db.value("SELECT status FROM lead") == "new"


def test_the_app_keeps_count(inside: TestClient) -> None:  # noqa: F811
    inside.app.state.services.registry.browser.noted("a.example", "helped")  # type: ignore[attr-defined]
    assert inside.get("/api/settings").json()["scripts"]["helped"] == 1


def test_older_failures_can_be_tried_again(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.row_factory = sqlite3.Row
    old.executescript(SCHEMA)
    for number, upgrade in MIGRATIONS:
        if number < 37:
            upgrade(old)
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', '')")
    absent = "The person is not named on this page."
    for n, (source, why) in enumerate((("web-search", absent), ("web-search", "a.example turned the agent away."),
                                       ("dpla", absent))):
        old.execute("INSERT INTO lead (person_id, source, external_id, title, status) VALUES (1, ?, ?, ?, 'failed')",
                    (source, str(n), f"Page {n}"))
        old.execute("INSERT INTO event (at, actor, kind, message, person_id) VALUES ('', 'agent', 'source', ?, 1)",
                    (f"Could not use Page {n}: {why}",))
    old.execute("PRAGMA user_version = 36")
    old.close()
    assert [r["unrun"] for r in Database(path).all("SELECT unrun FROM lead ORDER BY id")] == [1, 0, 0]

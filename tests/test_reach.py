"""Web search, the newer sources, and the two overrides: a source's usage rules and a person who may be living."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World, certificate

from genealogy_agent.atlas import abroad as countries
from genealogy_agent.connectors import Registry, pages, unlocks
from genealogy_agent.connectors.assisted import Ancestry, FindAGrave, FreeReg
from genealogy_agent.connectors.base import Http, Lead, SourceError
from genealogy_agent.connectors.open_sources import NationalArchives
from genealogy_agent.connectors.web import WebSearch
from genealogy_agent.connectors.world import OpenArchives, PublicLibrary, Trove, UkArchives, Wikidata
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.reading import Reading
from genealogy_agent.settings import Secrets, SettingsFile
from genealogy_agent.tree import Known, maybe_living, off_limits

THOMAS = Known(1, "Thomas", "Hawthorne", "M", [("Thomas", "Hawthorne")], (1842, 1842), True, (1910, 1910),
               ["Millbrook, Ohio"], spouses=[("Mary", "Vane")])
JAN = Known(2, "Jan", "de Vries", "M", [("Jan", "de Vries")], (1850, 1850), True, (None, None), ["Leiden, Netherlands"])
PAGE = ("<html><head><title>The Hawthornes</title><style>x{}</style></head><body><nav>Menu</nav><p>Thomas Hawthorne, "
        "born 1842 at Millbrook, was a son of Nathaniel Hawthorne and Hannah Pell of that place.</p>"
        "<a href='/person/7'>Thomas Hawthorne 1842-1910</a></body></html>")


@pytest.fixture(autouse=True)
def names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every ordinary name resolves to a public address, without a network."""
    real = pages.socket.getaddrinfo

    def resolve(host: str, port: int, **kw: Any) -> Any:
        return real(host, port, **kw) if host[0].isdigit() or ":" in host or host == "localhost" else [
            (2, 1, 6, "", ("10.0.0.5" if host.startswith("inside.") else "93.184.216.34", port))]
    monkeypatch.setattr(pages.socket, "getaddrinfo", resolve)


def site(routes: dict[str, Any], asked: list[str] | None = None) -> httpx.MockTransport:
    """A small internet: the first route found in an address answers it, and anything else is missing."""
    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if asked is not None:
            asked.append(url)
        for part, answer in routes.items():
            if part in url:
                if isinstance(answer, httpx.Response):
                    return httpx.Response(answer.status_code, headers=answer.headers, content=answer.content)
                return httpx.Response(200, html=answer) if isinstance(answer, str) else httpx.Response(200, json=answer)
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def hit(url: str, title: str = "Thomas Hawthorne family") -> dict[str, str]:
    return {"url": url, "title": title, "content": "Hawthorne genealogy"}


def searx(transport: httpx.MockTransport) -> WebSearch:
    web = WebSearch(transport)
    web.address = "http://host.docker.internal:8888"
    return web


# Web search ---------------------------------------------------------------------------


def test_web_search_reads_a_page_and_keeps_only_a_clue() -> None:
    asked: list[str] = []
    web = searx(site({"/search": {"results": [
        hit("https://family.example/h#top"), hit("https://family.example/h"), hit("https://www.spokeo.com/t-hawthorne"),
        hit("https://facebook.com/t"), hit("ftp://family.example/h"),
        {"url": "https://other.example", "title": "Boats"},
    ]}, "family.example/h": PAGE}, asked))
    plan = web.plan(THOMAS)
    assert any("obituary 1910" in q.params["q"] for q in plan) and any("Mary Vane" in q.params["q"] for q in plan)
    [lead] = web.search(plan[0])
    assert "format=json" in asked[0]
    found = web.fetch(lead, THOMAS)
    assert found and "son of Nathaniel Hawthorne" in found.text and "x{}" not in found.text
    assert web.kind == "clue"
    assert not web.plan(Known(3, "Thomas", "Hawthorne", "M", [], (None, None), False, (None, None), []))


def test_searxng_problems_are_explained_and_never_taken_for_a_dead_end() -> None:
    query = WebSearch().plan(THOMAS)[0]
    with pytest.raises(SourceError, match="add json"):
        searx(site({"/search": httpx.Response(403)})).search(query)
    with pytest.raises(SourceError, match="not answering") as problem:
        searx(site({"/search": {"results": [], "unresponsive_engines": [["google", "CAPTCHA"]]}})).search(query)
    assert not problem.value.permanent
    assert searx(site({"/search": {"results": [], "unresponsive_engines": []}})).search(query) == []
    one_down = {"q=family": {"results": [hit("https://a.example/")]},
                "/search": {"results": [], "unresponsive_engines": [["google", "CAPTCHA"]]}}
    assert searx(site(one_down)).search(query) == []


def test_searxng_may_ask_for_a_key() -> None:
    query = WebSearch().plan(THOMAS)[0]
    sent: list[str | None] = []

    def proxy(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("x-api-key"))
        return httpx.Response(200, json={"results": [hit("https://family.example/h")]}) if sent[-1] == "right" else (
            httpx.Response(401))
    web = searx(httpx.MockTransport(proxy))
    assert web.missing(lambda name: False) == []
    with pytest.raises(SourceError, match="asks for an API key") as problem:
        web.search(query)
    assert not problem.value.permanent
    web.secrets = {"searxng_key": "wrong"}
    with pytest.raises(SourceError, match="refused the API key"):
        web.search(query)
    web.secrets = {"searxng_key": "right"}
    assert len(web.search(query)) == 1 and sent == [None, "wrong", "right"]
    # The pages it finds, and a site it sends us on to, never see the key.
    seen: dict[str, str | None] = {}

    def elsewhere(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request.headers.get("x-api-key")
        if request.url.path == "/search" and request.url.host != "other.example":
            return httpx.Response(302, headers={"location": "https://other.example/search"})
        return httpx.Response(200, json={"results": []}) if request.url.path == "/search" else httpx.Response(
            404) if request.url.path == "/robots.txt" else httpx.Response(200, html=PAGE)
    web.http.transport = httpx.MockTransport(elsewhere)
    web.search(query)
    web.fetch(Lead("x", "Thomas", "https://family.example/h"), THOMAS)
    assert seen == {"host.docker.internal": "right", "other.example": None, "family.example": None}


def test_brave_is_the_other_choice() -> None:
    web = WebSearch(site({"api.search.brave.com": {"web": {"results": [
        {"url": "https://family.example/h", "title": "Hawthorne", "description": ""}]}}}))
    web.provider = "brave"
    assert web.missing(lambda name: False) == ["Brave Search API key"]
    assert len(web.search(web.plan(THOMAS)[0])) == 1


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://192.168.1.1/", "http://localhost/", "http://[::1]/",
                                 "http://169.254.169.254/latest", "https://inside.example/", "http://family.example:8080/",
                                 "file:///etc/passwd", "http://[::ffff:10.0.0.1]/"])
def test_a_search_result_cannot_reach_the_home_network(url: str) -> None:
    asked: list[str] = []
    web = searx(site({"http": PAGE}, asked))
    with pytest.raises(SourceError) as problem:
        web.fetch(Lead(url, "Thomas Hawthorne", url), THOMAS)
    assert problem.value.permanent and asked == []


def test_a_redirect_to_the_home_network_is_refused() -> None:
    asked: list[str] = []
    web = searx(site({"robots.txt": httpx.Response(404), "family.example": httpx.Response(
        302, headers={"location": "http://192.168.1.1/admin"})}, asked))
    with pytest.raises(SourceError, match="private network"):
        web.fetch(Lead("x", "Thomas", "https://family.example/h"), THOMAS)
    assert not any("192.168" in a for a in asked)


def test_robots_and_refusals_are_respected() -> None:
    lead = Lead("x", "Thomas", "https://family.example/h")
    rules = httpx.Response(200, text="User-agent: *\nDisallow: /h")
    with pytest.raises(SourceError, match="asks programs not to"):
        searx(site({"robots.txt": rules, "/h": PAGE})).fetch(lead, THOMAS)
    for answer in (httpx.Response(403), httpx.Response(200, html="<title>Just a moment...</title>"),
                   httpx.Response(302, headers={"location": "/login?next=h"})):
        with pytest.raises(pages.TurnedAway):
            searx(site({"robots.txt": httpx.Response(404), "/h": answer})).fetch(lead, THOMAS)


def test_page_text() -> None:
    page = pages.parse(pages.Page("https://a.example/b/", "text/html", (
        b"<title>T</title><p>One<br>two</p><script>no</script><table><tr><td>a</td><td>b</td></tr></table>"
        b"<a href='c'>See <b>this</b></a><a href='javascript:x'>bad</a>")))
    assert page.text.splitlines()[:3] == ["One", "two", "a b"] and "no" not in page.text.split()
    assert page.links == [("https://a.example/b/c", "See this")] and page.title == "T"


def test_web_search_leaves_a_barred_site_to_you_until_its_rules_are_overridden(world: World) -> None:
    web: Any = world.registry.connectors["web-search"]
    url = "https://www.ancestry.co.uk/genealogy/thomas"
    assert world.registry.barred(url) and not world.registry.barred("https://family.example/")
    assert web.fetch(Lead(url, "Thomas", url), THOMAS) is None
    world.settings.update({"sources": {"ancestry": {"override": True}}})
    assert not world.registry.barred(url)
    assert not world.registry.enabled(world.registry.connectors["ancestry"])  # an override alone turns nothing on


def test_web_search_settings(world: World, tmp_path: Path) -> None:
    web = world.registry.connectors["web-search"]
    web.enabled_by_default = False
    assert not world.registry.enabled(web) and world.registry.missing(web) == ["SearXNG address"]
    world.settings.update({"web_address": "http://host.docker.internal:8888/search/",
                           "sources": {"web-search": {"enabled": True}}})
    assert web in world.registry.ready("automatic") and world.settings.get().web_address.endswith(":8888")
    with pytest.raises(ValueError):
        world.settings.update({"web_address": "searx"})
    env = SettingsFile(tmp_path / "other.yaml", env={
        "WEB_SEARCH": "true", "SEARXNG_URL": "http://searxng:8080", "SOURCES_OVERRIDE": "familysearch,ancestry"})
    registry = Registry(env, Secrets(world.db, tmp_path / "secrets" / "key", env={"TROVE_API_KEY": "k"}))
    ready = registry.ready("automatic")
    assert registry.connectors["web-search"] in ready and registry.connectors["trove"] in ready
    assert registry.connectors["familysearch"] in ready and registry.connectors["ancestry"] not in ready
    assert registry.ready("assisted")[-1].cost != "paid"
    assert SettingsFile(tmp_path / "third.yaml", env={"WEB_SEARCH": "maybe"}).env.errors


# Newer sources ------------------------------------------------------------------------


def test_countries_come_from_the_end_of_a_place() -> None:
    assert countries(["Cork, Ireland", "New Holland, Pennsylvania", "Leiden, The Netherlands"]) == [
        "ireland", "netherlands"]


def person(pid: str, first: str, last: str, prefix: str = "", **more: Any) -> dict[str, Any]:
    return {"@pid": pid, "PersonName": {"PersonNameFirstName": first, "PersonNamePrefixLastName": prefix,
                                        "PersonNameLastName": last}, **more}


def test_open_archives_records_name_both_parents() -> None:
    source = OpenArchives(site({"search.json": {"response": {"number_found": 3, "docs": [
        {"archive_code": "elo", "identifier": "u-1", "personname": "Jan de Vries", "relationtype": "Kind",
         "eventtype": "Geboorte", "eventdate": {"year": 1850}, "eventplace": ["Leiden"]},
        {"archive_code": "elo", "identifier": "u-2", "personname": "Jan de Vries", "relationtype": "Getuige"},
        {"archive_code": "elo", "identifier": "u-3", "personname": "Piet Bakker", "relationtype": "Kind"}]}},
        "show.json": {
            "Person": [person("p1", "Jan", "Vries", "de"), person("p2", "Kees", "Vries", "de"),
                       person("p3", "Maria", "Bakker")],
            "Event": {"@eid": "e1", "EventType": "Geboorte", "EventDate": {"Year": "1850", "Month": "3", "Day": "4"},
                      "EventPlace": {"Place": "Leiden"}},
            "RelationEP": [{"PersonKeyRef": "p1", "RelationType": "Kind"},
                           {"PersonKeyRef": "p2", "RelationType": "Vader"},
                           {"PersonKeyRef": "p3", "RelationType": "Moeder"}]}}))
    assert not source.plan(THOMAS)
    [lead] = source.search(source.plan(JAN)[0])
    found = source.fetch(lead, JAN)
    assert found and found.reading
    reading = Reading.model_validate(found.reading)
    assert (reading.record_type, reading.record_date) == ("birth", "1850-03-04")
    assert [(p.surname, p.sex) for p in reading.people] == [("de Vries", ""), ("de Vries", "M"), ("Bakker", "F")]
    assert {(r.a, r.b) for r in reading.relations} == {("p2", "p1"), ("p3", "p1")}
    assert all(r.quote in reading.transcription for r in reading.relations)


def test_open_archives_puts_the_likely_record_first_and_drops_namesakes() -> None:
    def doc(number: str, event: str, year: int) -> dict[str, Any]:
        role = "Overledene" if event == "Overlijden" else "Bruidegom" if event == "Huwelijk" else "Kind"
        return {"archive_code": "elo", "identifier": number, "personname": "Jan de Vries", "relationtype": role,
                "eventtype": event, "eventdate": {"year": year}}

    born = JAN.birth_year
    assert born
    source = OpenArchives(site({"search.json": {"response": {"docs": [
        doc("later", "Geboorte", born + 30), doc("wedding", "Huwelijk", born + 25),
        doc("near", "Geboorte", born + 1), doc("exact", "Geboorte", born)]}}}))
    assert [x.data["number"] for x in source.search(source.plan(JAN)[0])] == ["exact", "near", "wedding"]


def test_open_archives_keeps_the_two_families_of_a_marriage_apart() -> None:
    roles = {"p1": "Bruidegom", "p2": "Bruid", "p3": "Vader van de bruidegom", "p4": "Moeder van de bruid"}
    source = OpenArchives(site({"show.json": {
        "Person": [person("p1", "Jan", "Vries", "de"), person("p2", "Anna", "Smit"),
                   person("p3", "Kees", "Vries", "de"),
                   person("p4", "Trijn", "Mol")],
        "Event": {"EventType": "Huwelijk", "EventDate": {"Year": "1875"}, "EventPlace": {"Place": "Leiden"}},
        "RelationEP": [{"PersonKeyRef": k, "RelationType": v} for k, v in roles.items()]}}))
    found = source.fetch(Lead("x", "Marriage", data={"archive": "elo", "number": "u"}), JAN)
    assert found and found.reading
    assert {(r["a"], r["b"]) for r in found.reading["relations"]} == {("p3", "p1"), ("p4", "p2")}


def test_trove_uk_and_dpla() -> None:
    bruce = Known(4, "Bruce", "Hale", "M", [("Bruce", "Hale")], (1870, 1870), True, (1930, 1930), ["Hobart, Tasmania"])
    trove = Trove(site({"/v3/result": {"category": [{"code": "newspaper", "records": {"total": 1, "article": [
        {"id": "55", "heading": "Deaths", "title": {"title": "Mercury"}, "date": "1930-02-01"}]}}]},
        "/v3/newspaper/55": {"id": "55", "articleText": "<p><span>HALE.</span> Bruce Hale, son of the late Amos Hale "
                                                       "of Hobart, passed away peacefully at home yesterday.</p>"}}))
    [lead] = trove.search(trove.plan(bruce)[0])
    found = trove.fetch(lead, bruce)
    assert found and "son of the late Amos Hale" in found.text and not trove.plan(THOMAS)
    uk = UkArchives(site({"API/search/records": {"records": [
        {"id": "C1", "description": "Will of <span>Ann Hale</span>", "coveringDates": "1850"}, {"id": "C2"}]}}))
    ann = Known(5, "Ann", "Hale", "F", [], (1800, 1800), True, (1850, 1850), ["Leeds, England"])
    assert [x.external_id for x in uk.search(uk.plan(ann)[0])] == ["C1"] and not uk.can_open()
    dpla = PublicLibrary(site({"api.dp.la": {"docs": [
        {"id": "a", "isShownAt": "https://lib.example/1", "sourceResource": {"title": ["Hawthorne family Bible"]}},
        {"id": "b", "isShownAt": "https://lib.example/2", "sourceResource": {"title": "Boats"}}]}}))
    assert [x.external_id for x in dpla.search(dpla.plan(THOMAS)[0])] == ["a"] and not dpla.plan(ann)
    assert "parish" in FreeReg.about and FreeReg().applies(ann) and not FreeReg().applies(THOMAS)


def test_wikidata() -> None:
    def item(label: str, born: str, **links: str) -> dict[str, Any]:
        claims = {"P569": [{"mainsnak": {"datavalue": {"value": {"time": f"+{born}T00:00:00Z", "precision": 11}}}}]}
        claims |= {p: [{"mainsnak": {"datavalue": {"value": {"id": q}}}}] for p, q in links.items()}
        return {"labels": {"en": {"value": label}}, "claims": claims}

    source = Wikidata(site({
        "list=search": {"query": {"search": [{"title": "Q1"}, {"title": "Q2"}]}},
        "ids=Q1%7CQ2": {"entities": {"Q1": item("Thomas Hawthorne", "1842-03-12", P22="Q3"),
                                     "Q2": item("Thomas Hawthorne", "1790-01-01", P22="Q9")}},
        "ids=Q1": {"entities": {"Q1": item("Thomas Hawthorne", "1842-03-12", P22="Q3")}},
        "ids=Q3": {"entities": {"Q3": item("Nathaniel Hawthorne", "1810-01-01")}}}))
    [lead] = source.search(source.plan(THOMAS)[0])
    found = source.fetch(lead, THOMAS)
    assert found and found.reading and source.kind == "clue"
    assert found.reading["people"][1]["surname"] == "Hawthorne" and found.reading["relations"][0]["a"] == "father"


def test_a_country_source_is_not_asked_for_a_record_from_elsewhere(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    father = world.person("Nathaniel", "Hawthorne", "M", "1810")
    sister = world.person("Abigail", "Hawthorne", "F", "1845", "Millbrook, Ohio", death="1920")
    for child in (pid, sister):
        world.parent(child, father, "father")
    for source in ("irish-genealogy", "freebmd", "geneteka", "old-fulton", "ellis-island"):
        world.registry.connectors[source].enabled_by_default = True
    world.run()
    assert not world.db.one("SELECT 1 FROM request")


# Overriding a source's usage rules --------------------------------------------------------


def test_every_source_with_rules_says_what_overriding_them_does(world: World) -> None:
    ruled = {c.id for c in world.registry.connectors.values() if c.rules}
    assert ruled >= {"familysearch", "find-a-grave", "ancestry", "newspapers-com", "myheritage", "nara-catalog",
                     "matricula", "freereg", "freebmd", "geneanet"}
    assert ruled == {c.id for c in world.registry.connectors.values() if c.policy and "barred" in (
        c.policy.ai, c.policy.programs)} | {"nara-catalog"}
    assert all(all(unlocks(c).values()) and unlocks(c) for c in world.registry.connectors.values() if c.rules)
    assert {c.id for c in world.registry.connectors.values() if not c.ai_allowed} <= ruled


def test_an_overridden_source_is_opened_by_the_agent_and_gives_clues(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    grave = world.registry.connectors["find-a-grave"]
    asked: list[str] = []
    grave.http.transport = site({"memorial/search": PAGE, "person/7": PAGE}, asked)
    grave.enabled_by_default = True
    world.run()
    assert asked == [] and world.db.value("SELECT count(*) FROM request WHERE source = 'find-a-grave'") == 1
    world.db.conn.execute("DELETE FROM request")
    world.settings.update({"sources": {"find-a-grave": {"override": True}}})
    _, reading = certificate()
    world.model.readings.append(reading)
    world.run()
    assert len(asked) == 2
    doc = world.db.one("SELECT * FROM artifact")
    assert doc["kind"] == "clue" and doc["ai_allowed"] == 1
    assert not world.db.one("SELECT 1 FROM request WHERE person_id = ?", pid)  # already done, so not asked of the user


def test_a_site_that_turns_the_agent_away_is_left_to_the_user(world: World) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    grave = world.registry.connectors["find-a-grave"]
    asked: list[str] = []
    grave.http.transport = site({"findagrave": httpx.Response(403)}, asked)
    grave.enabled_by_default = True
    world.settings.update({"sources": {"find-a-grave": {"override": True}}})
    world.run()
    assert len(asked) == 1  # refused once, and not tried again
    assert world.db.one("SELECT 1 FROM request WHERE source = 'find-a-grave'")
    assert world.db.one("SELECT 1 FROM event WHERE message LIKE '%turned the agent away%'")


def test_an_overridden_source_never_leaves_its_own_site() -> None:
    source = Ancestry(site({"ancestry.com": httpx.Response(302, headers={"location": "https://elsewhere.example/"})}))
    source.overridden = True
    with pytest.raises(SourceError, match="not part of"):
        source.search(source.plan(THOMAS)[0])
    assert not FindAGrave().plan(THOMAS)


def test_catalog_scans_are_downloaded_only_when_overridden() -> None:
    record = {"naId": 7, "title": "Hawthorne, Thomas", "digitalObjects": [
        {"objectUrl": "https://s3.amazonaws.com/NARAprodstorage/a.jpg"},
        {"objectUrl": "https://elsewhere.example/b.pdf"}]}
    source = NationalArchives(site({"records/search": {"body": {"hits": {"hits": [{"_source": {"record": record}}]}}},
                                    "a.jpg": httpx.Response(200, content=b"scan")}))
    lead = Lead("7", "Hawthorne, Thomas")
    assert not source.can_open() and source.fetch(lead, THOMAS) is None
    source.overridden = True
    found = source.fetch(lead, THOMAS)
    assert source.can_open() and found and found.file == b"scan"


# Someone not known to have died ------------------------------------------------------------


def allow(world: World, pid: int, yes: bool = True) -> None:
    with world.db.change("you", "edit", "Allowed") as c:
        c.update("person", pid, research_living=int(yes))


def test_a_living_person_is_researched_as_widely_as_anyone_once_allowed(world: World) -> None:
    living = world.person("Avery", "Hawthorne", "M", "12 Mar 1990", "Millbrook, Ohio", root=True)
    asked: list[str] = []
    web: Any = world.registry.connectors["web-search"]
    web.http.transport = site({"/search": {"results": [hit("https://family.example/h", "Avery Hawthorne")]},
                               "robots.txt": httpx.Response(404),
                               "family.example/h": PAGE.replace("Thomas", "Avery").replace("1842", "1990")}, asked)
    world.settings.update({"web_address": "http://searxng:8080", "sources": {
        x: {"enabled": True} for x in ("web-search", "familysearch", "find-a-grave", "own-papers")}})
    world.run()
    assert asked == [] and off_limits(world.db, living)
    assert {r["source"] for r in world.db.all("SELECT source FROM request")} == {"own-papers"}
    allow(world, living)
    _, reading = certificate("Avery", born="12 March 1990")
    world.model.readings.append(reading)
    world.run()
    assert asked and {r["source"] for r in world.db.all("SELECT source FROM request")} >= {"own-papers", "familysearch"}
    # Being searched for does not make them any less private.
    assert maybe_living(world.db, living)
    assert world.db.one("SELECT * FROM artifact WHERE source = 'Web search'")["mentions_living"] == 1
    assert all(private for purpose, _, private in world.model.prompts if purpose == "read")


def test_allowing_one_person_allows_no_one_else(world: World) -> None:
    child = world.person("Avery", "Hawthorne", "M", "1990", root=True)
    father = world.person("Blake", "Hawthorne", "M", "1960")
    world.parent(child, father, "father")
    allow(world, child)
    assert not off_limits(world.db, child) and off_limits(world.db, father)
    allow(world, child, False)
    assert off_limits(world.db, child)


def test_the_switch_and_the_override_in_the_app(tmp_path: Path) -> None:
    from numbers_client import TestClient

    from genealogy_agent.app import create_app

    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        pid = c.post("/api/trees", json={"person": {"given": "Avery", "surname": "Hawthorne"}}).json()["person_id"]
        assert c.get(f"/api/person/{pid}").json()["off_limits"]
        assert c.patch(f"/api/person/{pid}", json={"research_living": True}).status_code == 200
        shown = c.get(f"/api/person/{pid}").json()
        assert shown["maybe_living"] and not shown["off_limits"]
        event = next(e for e in c.get("/api/trail").json()["events"] if e["message"].startswith("Allowed research"))
        assert c.post(f"/api/undo/{event['id']}").status_code == 200
        assert c.get(f"/api/person/{pid}").json()["off_limits"]

        def source(sid: str) -> dict[str, Any]:
            return next(x for x in c.get("/api/sources").json() if x["id"] == sid)

        typed = {"title": "Death", "source": "FamilySearch", "reading": certificate()[1]}
        assert not source("familysearch")["ai_allowed"]
        first = c.post("/api/artifacts/typed", json=typed).json()["id"]
        assert c.post("/api/source/familysearch", json={"override_ai": True}).status_code == 200
        assert source("familysearch")["ai_allowed"] and source("familysearch")["enabled"]
        second = c.post("/api/artifacts/typed", json=typed | {"title": "Death 2"}).json()["id"]
        assert [c.get(f"/api/artifact/{i}").json()["ai_allowed"] for i in (first, second)] == [0, 1]
        c.post("/api/source/familysearch", json={"enabled": False})
        assert source("familysearch")["set_aside"] == ["ai"]  # the two switches do not disturb each other
        assert c.post("/api/source/wikitree", json={"override_ai": True}).status_code == 422
        assert c.get("/api/settings").json()["web"] == {"enabled": False, "fixed": "", "key": False, "key_fixed": "",
                                                   "searxng_key": False, "searxng_key_fixed": ""}


def test_older_data_gets_the_switch_turned_off(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for _, upgrade in MIGRATIONS[:4]:
        upgrade(old)
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Avery', 'confirmed', 'you', '')")
    old.execute("PRAGMA user_version = 5")
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    assert db.value("SELECT research_living FROM person") == 0 and off_limits(db, 1)


def test_a_page_that_fails_does_not_stop_the_source() -> None:
    with pytest.raises(SourceError) as problem:
        pages.open_page(Http("Web"), "https://family.example/", lambda url: (_ for _ in ()).throw(
            SourceError("no", permanent=True)))
    assert problem.value.permanent


def test_the_address_connected_to_is_checked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """A site may answer the first lookup with a public address and the next with one on this computer."""
    answers: list[str] = []
    monkeypatch.setattr(pages.socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", (answers.pop(0), port))])
    monkeypatch.setattr(pages, "getproxies", dict)
    monkeypatch.setattr(pages.httpcore.SyncBackend, "connect_tcp",
                        lambda self, host, *a: pytest.fail(f"connected to {host}"))
    for read in (lambda: pages.open_page(Http("Web"), "http://family.example/", pages.public),
                 lambda: pages.Robots(Http("Web")).check("http://family.example/")):
        answers[:] = ["93.184.216.34", "127.0.0.1"]
        with pytest.raises(SourceError, match="private network"):
            read()
        assert not answers


def test_a_connection_goes_to_the_address_that_was_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    tried: list[str] = []

    def connect(self: Any, host: str, *_: Any) -> Any:
        tried.append(host)
        if len(tried) == 1:
            raise pages.httpcore.ConnectError("unreachable")
        return pages.httpcore.MockStream([b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 5\r\n\r\n",
                                          b"hello"])

    monkeypatch.setattr(pages.socket, "getaddrinfo", lambda host, port, **kw: [
        (10, 1, 6, "", ("2606:2800:220:1::1", port, 0, 0)), (2, 1, 6, "", ("93.184.216.34", port))])
    monkeypatch.setattr(pages, "getproxies", dict)
    monkeypatch.setattr(pages.httpcore.SyncBackend, "connect_tcp", connect)
    assert pages.open_page(Http("Web"), "http://family.example/", pages.public).text == "hello"
    assert tried == ["2606:2800:220:1::1", "93.184.216.34"]


def test_a_huge_robots_file_is_cut_off() -> None:
    sent = 0

    def endless() -> Any:
        nonlocal sent
        yield b"User-agent: *\nDisallow: /private\n"
        for _ in range(5 * 1024):
            sent += 1024
            yield b"Disallow: /" + b"x" * 1012 + b"\n"

    robots = pages.Robots(Http("Web", httpx.MockTransport(lambda r: httpx.Response(200, content=endless()))))
    robots.check("https://family.example/open")  # the rule cut in half is not read as one that bars everything
    with pytest.raises(SourceError, match="asks programs not to"):
        robots.check("https://family.example/private/a")
    assert sent < 600 * 1024

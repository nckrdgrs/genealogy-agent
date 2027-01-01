"""Where a source's rules and reach apply: which site a page is on, which country a place is in, and what it holds."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from conftest import World

from genealogy_agent import coverage
from genealogy_agent.atlas import abroad
from genealogy_agent.connectors.assisted import IrishGenealogy
from genealogy_agent.connectors.base import Connector, Found, Lead, Query, on_site
from genealogy_agent.connectors.own import OwnSite
from genealogy_agent.connectors.world import Trove, UkArchives
from genealogy_agent.court import Wanted
from genealogy_agent.settings import OwnSource
from genealogy_agent.tree import Known, known


def someone(place: str, born: int = 1880, died: int = 1950) -> Known:
    return Known(1, "Ada", "Reed", "F", [("Ada", "Reed")], (born, born), True, (died, died), [place])


def death(place: str, who: str = "person") -> Wanted:
    return Wanted("death", who, "Ada", "Reed", 1950, 1950, place, "")


def test_a_page_found_on_a_site_that_bars_ai_is_kept_from_models(world: World) -> None:
    world.registry.connectors["own-site-x"] = OwnSite(OwnSource(
        id="own-site-x", name="X", website="https://records.example.org/", ai="barred", programs="silent"))
    web = world.registry.connectors["web-search"]
    kept = {}
    for url in ("https://records.example.org/1", "https://other.example.net/1"):
        with world.db.change("agent", "artifact", "Found") as c:
            doc, _ = world.agent.keep(c, web, Found("A page", url, text=f"Ada Reed {url}"), False)
        kept[url] = world.db.value("SELECT ai_allowed FROM artifact WHERE id = ?", doc)
    assert list(kept.values()) == [0, 1]


@pytest.mark.parametrize(("url", "sites", "on"), [
    ("https://www.newspapers.com/image/1", ("newspapers",), True),
    ("https://newspapers.lib.utah.edu/details?id=1", ("newspapers",), False),
    ("https://newspapers.library.in.gov/", ("newspapers",), False),
    ("https://search.ancestry.co.uk/x", ("ancestry",), True),
    ("https://www.ancestry.com.au/x", ("ancestry",), True),
    ("https://data.matricula-online.eu/en/", ("matricula-online",), True),
    ("https://catalog.archives.gov/id/1", ("catalog.archives.gov",), True),
    ("https://1950census.archives.gov/", ("catalog.archives.gov",), False),
    ("https://notcatalog.archives.gov/", ("catalog.archives.gov",), False),
    ("https://[broken", ("ancestry",), False), ("", ("ancestry",), False)])
def test_which_site_a_page_is_on(url: str, sites: tuple[str, ...], on: bool) -> None:
    assert on_site(url, sites) is on


def test_the_national_archives_catalog_is_left_alone_until_overridden(world: World) -> None:
    url = "https://catalog.archives.gov/id/1"
    assert world.registry.barred(url)
    world.registry.overridden = lambda c, settings=None: c.id == "nara-catalog"  # type: ignore[method-assign]
    assert not world.registry.barred(url)


@pytest.mark.parametrize(("place", "country"), [
    ("Leith, Scotland, United Kingdom", "scotland"), ("Cardiff, Wales, UK", "wales"),
    ("Belfast, Northern Ireland, United Kingdom", "ireland"), ("Leith, Scotland, Great Britain, UK", "scotland"),
    ("Leeds, England, United Kingdom", "england"), ("Leeds, United Kingdom", "england"),
    ("United Kingdom", "england")])
def test_a_country_within_the_united_kingdom(place: str, country: str) -> None:
    assert abroad([place]) == [country]


def test_belfast_gets_irish_records() -> None:
    belfast = "Belfast, Northern Ireland, United Kingdom"
    assert IrishGenealogy().covers(someone(belfast)) and coverage.told([belfast])[0].startswith("Ireland")


def test_american_sources_are_not_asked_for_records_of_a_life_abroad(world: World) -> None:
    there, here = someone("Utrecht, Netherlands"), someone("Akron, Ohio")
    there.death_place = "Utrecht, Netherlands"
    papers = world.registry.connectors["loc-newspapers"]
    for who in ("person", "father"):
        assert not world.agent._follow(papers, there, [death("Utrecht, Netherlands", who)])
        assert not world.agent._follow(papers, there, [death("", who)])
    assert world.agent._follow(papers, here, [death("Akron, Ohio")])
    assert world.agent._follow(papers, there, [death("Akron, Ohio", "father")])


def test_the_censuses_count_as_sources_of_census_records(world: World) -> None:
    for cid in ("census-1940", "census-1950", "familysearch"):
        world.registry.connectors[cid].enabled_by_default = True
    child = world.person("Ada", "Reed", "F", "1938", "Akron, Ohio", "2000", root=True)
    person = known(world.db, child)
    [census] = [n for n in coverage.needs(person, world.registry) if n.record == "census"]
    assert census.agent == ["1950 census"] and "1940 census" in census.you

    def asked(year: int) -> str:
        wanted = Wanted("census", "person", "Ada", "Reed", year, year, "", "")
        ask = world.agent._ask_for(person, [wanted], {}, "", True)
        return ask.connector.id if ask else ""

    assert asked(1940) == "census-1940" and asked(1950) == "familysearch"


class Broken(Connector):
    id, name, order = "broken", "Broken", 1

    def plan(self, person: Known) -> list[Query]:
        raise KeyError("x")

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        raise KeyError("x")


class BrokenLink(Connector):
    id, name, order, mode = "broken-link", "Broken link", 1, "assisted"

    def applies(self, person: Known) -> str:
        raise KeyError("x")


class Working(Connector):
    id, name, order = "working", "Working", 2

    def plan(self, person: Known) -> list[Query]:
        return [Query("a", "Ada", {})]

    def search(self, query: Query) -> list[Lead]:
        return []


def test_an_add_on_that_fails_does_not_stop_the_others(world: World) -> None:
    for source in (Broken(), BrokenLink(), Working()):
        world.registry.add(source)
    world.person("Ada", "Reed", "F", "1880", "Akron, Ohio", "1950", root=True)
    world.run()
    assert world.db.value("SELECT count(*) FROM search WHERE source = 'working'") == 1
    for name in ("Broken", "Broken link"):
        assert world.db.value("SELECT count(*) FROM event WHERE source = ? AND message LIKE '%its code fails%'",
                              name) == 1
    assert "KeyError" in world.registry.connectors["broken"].fault


def test_finds_left_for_the_user_do_not_count_against_a_source(world: World) -> None:
    person = world.person("Ada", "Reed", "F", "1880", "Leeds, England", "1950", root=True)

    def score(status: str) -> float:
        with world.db.tx() as conn:
            conn.execute("DELETE FROM lead")
            conn.execute("DELETE FROM search")
            for n in range(20):
                search = conn.execute(
                    "INSERT INTO search (person_id, source, key, description, results, searched_at, outcome) VALUES "
                    "(?, 'uk-archives', ?, '', ?, '2026-01-01T00:00:00+00:00', ?)",
                    (person, str(n), n % 2, "found" if n % 2 else "nothing")).lastrowid
                if n % 2:
                    conn.execute("INSERT INTO lead (person_id, search_id, source, external_id, title, status) VALUES "
                                 "(?, ?, 'uk-archives', ?, 'A', ?)", (person, search, str(n), status))
        world.time += timedelta(hours=1)
        return world.agent.payoff.scores(known(world.db, person))["uk-archives"]

    assert score("open") > 0.06 > score("dismissed")


def test_trove_and_uk_archives_give_further_pages() -> None:
    asked: list[dict[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        p: dict[str, Any] = dict(request.url.params)
        asked.append(p)
        if "trove" in request.url.host:
            rows = [{"id": str(n), "heading": "Deaths"} for n in range(min(int(p["n"]), 14))]
            return httpx.Response(200, json={"category": [{"code": "newspaper", "records": {"article": rows}}]})
        first = 10 * (int(p.get("sps.page", 1)) - 1)
        return httpx.Response(200, json={"records": [{"id": str(n), "title": "Will of Ada Reed"}
                                                     for n in range(first, min(first + 10, 14))]})

    for source, place in ((Trove, "Hobart, Tasmania"), (UkArchives, "Leeds, England")):
        c = source(httpx.MockTransport(answer))
        first = c.plan(someone(place))[0]
        found = [x.external_id for x in c.search(first)]
        second = first.next_page()
        found += [x.external_id for x in c.search(second)]
        assert found == [str(n) for n in range(14)] and first.more and not second.more
    assert [p.get("n") or p.get("sps.page") for p in asked] == ["10", "20", None, "2"]

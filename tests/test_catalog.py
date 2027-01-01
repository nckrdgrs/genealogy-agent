"""The sites listed in files, when they are used, and setting a source's rule on AI or on programs aside."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World

from genealogy_agent import sourcebook
from genealogy_agent.atlas import world as countries
from genealogy_agent.connectors import unlocks
from genealogy_agent.connectors.listed import catalog
from genealogy_agent.connectors.own import OwnSite
from genealogy_agent.court import RECORDS
from genealogy_agent.places import STATES
from genealogy_agent.settings import Overrides, OwnSource, Settings
from genealogy_agent.tree import known


def allow(world: World, source: str, **uses: bool) -> None:
    world.settings.update({"sources": {source: {"enabled": True} | {f"override_{k}": v for k, v in uses.items()}}})


def test_the_catalog_makes_sense(world: World) -> None:
    lands = set(countries()) | set(STATES)
    for site in catalog():
        assert set(site.records) <= set(RECORDS) and set(site.records) | set(site.holds) <= set(sourcebook.GOOD_FOR)
        assert (site.records or site.holds) and set(site.places) <= lands, site.id
        assert site.note or "barred" not in (site.ai, site.programs), site.id
        assert world.registry.connectors[site.id].website == site.website


def prepared(world: World) -> dict[str, str]:
    return {r["source"]: r["key"].split("|")[0] for r in world.db.all("SELECT source, key FROM request")}


def test_a_listed_site_is_asked_only_for_a_record_it_may_hold(world: World) -> None:
    for c in world.registry.connectors.values():
        c.enabled_by_default = not c.general
    world.person("Ada", "Reed", "F", "1880", "Joplin, Missouri", "1930", root=True)
    world.run()
    assert prepared(world).get("missouri-deaths") == "death"
    assert not {"illinois-archives", "utah-archives", "riksarkivet", "geni", "sanborn"} & set(prepared(world))
    assert world.db.value("SELECT count(*) FROM request") <= 2


def test_a_record_that_was_found_is_not_asked_for_again(world: World) -> None:
    world.registry.connectors["missouri-deaths"].enabled_by_default = True
    person = known(world.db, world.person("Ada", "Reed", "F", "1880", "Joplin, Missouri", "1930", root=True))
    assert "death" in {w.record for w in world.agent._expected(person)}
    doc = world.record("x", {})
    with world.db.tx() as conn:
        reading = conn.execute("INSERT INTO reading (artifact_id, reader, record_type, created_at) "
                               "VALUES (?, 'm', 'death', '')", (doc,)).lastrowid
        conn.execute("INSERT INTO comparison (reading_id, person_id, outcome) VALUES (?, ?, 'match')",
                     (reading, person.id))
    assert "death" not in {w.record for w in world.agent._expected(person)}


def test_other_sites_are_offered_with_the_name_filled_in(world: World) -> None:
    for c in world.registry.connectors.values():
        c.enabled_by_default = True
    person = known(world.db, world.person("Ada", "Reed", "F", "1880", "Toronto, Ontario, Canada", "1930", root=True))
    found = {x["id"]: x for x in sourcebook.elsewhere(world.registry, world.settings.get(), person)}
    assert found["canadiana"]["filled"] and "%22Ada+Reed%22" in found["canadiana"]["url"]
    assert not found["cwgc"]["filled"] and {"geni", "hathitrust"} <= set(found)
    assert not {"missouri-deaths", "own-papers", "wikitree", "gnis"} & set(found)


@pytest.mark.parametrize(("source", "uses"), [
    ("familysearch", ["ai", "programs"]), ("find-a-grave", ["programs"]), ("freebmd", ["programs"]),
    ("geneanet", ["programs"]), ("geni", ["ai", "programs"]), ("nara-catalog", ["programs"]), ("wikitree", []),
    ("riksarkivet", [])])
def test_each_barred_use_has_its_own_switch(world: World, source: str, uses: list[str]) -> None:
    c = world.registry.connectors[source]
    assert list(unlocks(c)) == uses and all(unlocks(c).values()) and bool(c.rules) is bool(uses)
    allow(world, source, ai=True, programs=True)
    assert world.registry.set_aside(c) == uses


def test_one_rule_can_be_set_aside_without_the_other(world: World) -> None:
    registry, c = world.registry, world.registry.connectors["myheritage"]
    url = "https://www.myheritage.com/x"
    allow(world, "myheritage", ai=True)
    assert registry.ai_allowed(c) and registry.page_ai_allowed(url) and registry.barred(url)
    allow(world, "myheritage", ai=False, programs=True)
    assert not registry.ai_allowed(c) and not registry.page_ai_allowed(url) and not registry.barred(url)


def test_the_rules_of_a_site_you_added_can_be_overridden(world: World) -> None:
    world.settings.update({"own_sources": [OwnSource(
        id="own-site-x", name="X", website="https://www.records.example.org/", ai="barred",
        search="https://www.records.example.org/?q={name}").model_dump()]})
    world.registry.load_own()
    c, url = world.registry.connectors["own-site-x"], "https://records.example.org/1"
    assert isinstance(c, OwnSite) and c.bars == ("ai",) and "AI" in c.rules
    assert not world.registry.page_ai_allowed(url) and not world.registry.barred(url)
    allow(world, "own-site-x", ai=True)
    assert world.registry.page_ai_allowed(url)


def test_an_overridden_site_still_has_its_robots_txt_followed(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("genealogy_agent.connectors.pages._addresses", lambda host, port: ["93.184.216.34"])
    world.person("Ada", "Reed", "F", "1880", "Akron, Ohio", "1930", root=True)
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /search")

    world.registry.connectors["geni"].http.transport = httpx.MockTransport(answer)
    allow(world, "geni", programs=True)
    world.run()
    assert set(asked) == {"/robots.txt"}


def test_the_older_switch_and_env_stand_for_both() -> None:
    old = Settings.model_validate({"sources": {"geni": {"override": True}, "dar": {"override": False}}}).sources
    assert old["geni"].override_ai and old["geni"].override_programs and not old["dar"].override_ai
    env = Overrides({"SOURCES_OVERRIDE": "geni, dar:ai, geneanet:cats"})
    new = env.over(Settings()).sources
    assert new["geni"].override_programs and new["dar"].override_ai and not new["dar"].override_programs
    assert "geneanet" not in new and len(env.errors) == 1


def test_the_app_offers_the_switches_and_the_links(tmp_path: Path) -> None:
    from numbers_client import TestClient

    from genealogy_agent.app import create_app

    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": "correct horse"})

        def source(sid: str) -> dict[str, Any]:
            return next(x for x in c.get("/api/sources").json() if x["id"] == sid)

        assert list(source("geni")["unlocks"]) == ["ai", "programs"] and source("geni")["set_aside"] == []
        assert c.post("/api/source/geni", json={"override_programs": True}).status_code == 200
        assert source("geni")["set_aside"] == ["programs"] and not source("geni")["ai_allowed"]
        assert c.post("/api/source/geneanet", json={"override_ai": True}).status_code == 422
        people = {}
        for living, died in (("unknown", ""), ("no", "1930")):
            tree = {"person": {"given": "Ada", "surname": "Reed", "living": living, "death_date": died}}
            pid = c.post("/api/trees", json=tree).json()["person_id"]
            people[living] = c.get(f"/api/person/{pid}/elsewhere").json()
        assert people["unknown"] == [] and people["no"]

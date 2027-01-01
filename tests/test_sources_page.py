"""The Sources page: tags, status, sets, order, limits, fit to the tree, gaps, and sites the user adds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import World
from numbers_client import TestClient
from test_app import client, inside, start  # noqa: F401

from genealogy_agent import limits, sourcebook
from genealogy_agent.connectors.base import Connector, Lead, Query
from genealogy_agent.connectors.policies import POLICIES
from genealogy_agent.settings import SourceConfig
from genealogy_agent.tree import known


class Archive(Connector):
    id = "archive"
    name = "Test archive"
    records = ("birth",)
    calls = 0

    def plan(self, person: object) -> list[Query]:
        return [Query(f"{n}", f"Search {n}", {}) for n in range(5)]

    def search(self, query: Query) -> list[Lead]:
        type(self).calls += 1
        return []


def by_id(c: TestClient) -> dict[str, dict]:
    return {s["id"]: s for s in c.get("/api/sources").json()}


def labels(source: dict) -> set[str]:
    return {t["label"] for t in source["usage"]}


# Tags -----------------------------------------------------------------------------------


def test_each_source_has_its_access_usage_and_records(inside: TestClient) -> None:  # noqa: F811
    found = by_id(inside)
    setup = inside.get("/api/sources/setup").json()
    assert found["familysearch"]["access"] == "account"
    assert found["trove"]["access"] == "key"
    assert found["ancestry"]["access"] == "paid"
    assert found["wikidata"]["access"] == "open"
    assert {"AI not allowed", "Prepared searches only"} <= labels(found["familysearch"])
    assert found["own-papers"]["usage"] == []
    for s in found.values():
        assert s["access"] in setup["access"]
        assert set(s["good_for"]) <= set(setup["good_for"])
        assert s["where"]
    assert "death" in found["find-a-grave"]["good_for"] or "burial" in found["find-a-grave"]["good_for"]


def test_a_claim_about_terms_names_the_page_it_was_read_on(world: World) -> None:
    for cid, policy in POLICIES.items():
        assert cid in world.registry.connectors, cid
        assert policy.url.startswith("https://") and policy.note and policy.read, cid
    others = [c for c in world.registry.connectors.values() if c.id not in POLICIES and c.id != "own-papers"]
    listed = [c for c in others if c.policy and c.policy.checked]
    assert listed and all("from a list" in c.policy.note and not c.policy.read for c in listed if c.policy)
    unread = [c for c in others if c not in listed]
    assert unread
    for c in unread:
        assert "Terms not checked" in {t["label"] for t in sourcebook.usage(c, False)}


def test_each_source_says_how_it_is_used(world: World) -> None:
    found = {c.id: sourcebook.how(c, False) for c in world.registry.connectors.values()}
    assert set(found.values()) == set(sourcebook.HOW)
    assert [found[x] for x in ("wikitree", "familysearch", "missouri-deaths", "geni")] == [
        "agent", "prepared", "needed", "browse"]
    assert sourcebook.how(world.registry.connectors["geni"], True) == "agent"


def test_a_source_that_bars_ai_never_reaches_a_model(world: World) -> None:
    for c in world.registry.connectors.values():
        if c.policy and c.policy.ai == "barred":
            assert not c.ai_allowed, c.id


# Status ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("state", "expected"), [
    ({}, "untried"), ({"worked_at": "2026-01-01T00:00:00+00:00", "seconds": 1}, "working"),
    ({"worked_at": "2026-01-01T00:00:00+00:00", "seconds": 40}, "slow"),
    ({"code": 403, "failures": 1, "error": "No"}, "blocked"), ({"code": 429, "failures": 1}, "limit"),
    ({"failures": 2, "error": "Timed out"}, "trouble")])
def test_status_says_how_a_source_is_doing(world: World, state: dict, expected: str) -> None:
    c = Archive()
    world.registry.connectors["archive"] = c
    with world.db.tx() as conn:
        conn.execute("INSERT INTO source_state (source) VALUES ('archive')")
        for column, value in state.items():
            conn.execute(f"UPDATE source_state SET {column} = ? WHERE source = 'archive'", (value,))
    assert sourcebook.status(world.db, world.registry, world.settings.get(), c, world.time)["id"] == expected


def test_a_source_without_its_key_says_so(inside: TestClient) -> None:  # noqa: F811
    inside.post("/api/source/trove", json={"enabled": True})
    assert by_id(inside)["trove"]["status"]["id"] == "key"


# Limits ---------------------------------------------------------------------------------


def test_the_agent_stops_at_the_limit_and_goes_on_the_next_day(world: World) -> None:
    Archive.calls = 0
    world.registry.connectors["archive"] = Archive()
    world.settings.update({"sources": {"archive": {"per_day": 2}}, "timezone": "UTC"})
    world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", "1910", root=True)
    log = lambda: world.db.all("SELECT at FROM visit WHERE source = 'archive'")  # noqa: E731

    def visit(until: datetime) -> None:
        while world.time < until:
            before = Archive.calls
            world.agent.step()
            if Archive.calls > before and len(log()) < Archive.calls:
                # Nothing here goes over the network, so the request is noted by hand.
                with world.db.tx() as conn:
                    conn.execute("INSERT INTO visit (source, at) VALUES ('archive', ?)",
                                 (world.time.isoformat(timespec="seconds"),))
            world.time += timedelta(minutes=20)

    visit(datetime(2026, 1, 1, 20, tzinfo=UTC))
    assert Archive.calls == 2
    visit(datetime(2026, 1, 2, 12, tzinfo=UTC))
    assert Archive.calls == 4


def test_hours_may_run_past_midnight(world: World) -> None:
    world.settings.update({"timezone": "UTC", "sources": {"loc-newspapers": {"work_from": 22, "work_to": 6}}})
    s, held = world.settings.get(), limits.held
    day = datetime(2026, 1, 1, tzinfo=UTC)
    assert held(world.db, s, "loc-newspapers", day + timedelta(hours=23)) is None
    assert held(world.db, s, "loc-newspapers", day + timedelta(hours=5)) is None
    until, why = held(world.db, s, "loc-newspapers", day + timedelta(hours=6))  # type: ignore[misc]
    assert until == day + timedelta(hours=22) and "hours" in why


def test_a_source_can_be_kept_for_one_person_or_branch(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "1842", root=True)
    father, other = world.person("Nathaniel", "Hawthorne", "M"), world.person("Hannah", "Pell", "F")
    world.parent(child, father, "father")
    def allowed(who: str) -> list[int]:
        config = SourceConfig(who=who, who_id=child)  # type: ignore[arg-type]
        return [p for p in (child, father, other) if limits.for_whom(world.db, config, p)]
    assert allowed("everyone") == [child, father, other]
    assert allowed("branch") == [child, father]
    assert allowed("person") == [child]


def test_the_searxng_key_is_optional_and_can_be_removed(inside: TestClient) -> None:  # noqa: F811
    def web() -> dict[str, Any]:
        r = inside.get("/api/settings")
        assert "hunter2" not in r.text
        return r.json()["web"]
    inside.put("/api/settings", json={"settings": {"web_address": "https://search.example"}})
    assert web()["searxng_key"] is False and not by_id(inside)["web-search"]["missing"]
    for key, saved in (("hunter2", True), ("", False)):
        assert inside.post("/api/source/web-search", json={"credentials": {"searxng_key": key}}).status_code == 200
        assert web()["searxng_key"] is saved
    inside.put("/api/settings", json={"settings": {"web_provider": "brave"}})
    assert by_id(inside)["web-search"]["missing"] == ["Brave Search API key"]


def test_limits_are_saved_and_checked(inside: TestClient) -> None:  # noqa: F811
    person = start(inside) and inside.get("/api/people").json()["people"][0]["id"]
    ok = {"per_day": 5, "work_from": 1, "work_to": 24, "who": "person", "who_id": person}
    assert inside.post("/api/source/wikidata", json={"limits": ok}).status_code == 200
    saved = by_id(inside)["wikidata"]["limits"]
    assert saved["per_day"] == 5 and saved["who_name"] == "Thomas Hawthorne"
    for bad in ({**ok, "who_id": 999}, {**ok, "work_to": None}, {**ok, "work_from": 5, "work_to": 5},
                {**ok, "per_day": -1}, {**ok, "work_from": 30}):
        assert inside.post("/api/source/wikidata", json={"limits": bad}).status_code in (400, 404, 422), bad
    assert by_id(inside)["wikidata"]["limits"]["per_day"] == 5


# Sets, switches and order ---------------------------------------------------------------


def test_sets_turn_on_what_they_say(inside: TestClient) -> None:  # noqa: F811
    inside.post("/api/source/ancestry", json={"enabled": True})
    def sets() -> dict:
        return {p["id"]: p for p in inside.get("/api/sources/setup").json()["profiles"]}
    free, ai = sets()["free"], sets()["ai"]
    assert "ancestry" in free["off"] and "familysearch" in ai["off"] and "web-search" not in free["on"]
    r = inside.post("/api/sources/switch", json={"on": free["on"], "off": free["off"], "why": "Free only"})
    assert r.json()["changed"] == len(free["on"]) + len(free["off"])
    after = by_id(inside)
    assert all(s["enabled"] == (s["access"] != "paid") for s in after.values() if s["id"] != "web-search")
    assert sets()["free"]["on"] == sets()["free"]["off"] == []


def test_paid_sources_count_as_reachable_once_you_say_so(inside: TestClient) -> None:  # noqa: F811
    def access() -> dict:
        return next(p for p in inside.get("/api/sources/setup").json()["profiles"] if p["id"] == "access")
    assert "ancestry" not in access()["on"]
    inside.post("/api/source/ancestry", json={"account": True})
    assert "ancestry" in access()["on"]


def test_your_own_order_is_followed(inside: TestClient) -> None:  # noqa: F811
    ids = [s["id"] for s in inside.get("/api/sources").json()]
    wanted = [ids[-1], *ids[:-1]]
    assert inside.post("/api/sources/order", json={"ids": wanted, "by": "mine"}).status_code == 200
    assert [s["id"] for s in inside.get("/api/sources").json()] == wanted
    assert inside.get("/api/sources/setup").json()["order"] == "mine"
    inside.post("/api/sources/order", json={"ids": [], "by": "track record"})
    assert [s["id"] for s in inside.get("/api/sources").json()] == ids


# The tree -------------------------------------------------------------------------------


def test_sources_are_matched_to_the_tree(inside: TestClient) -> None:  # noqa: F811
    assert inside.get("/api/sources/tree").status_code == 200  # before there is a tree
    start(inside)
    tree = inside.get("/api/sources/tree").json()
    (who,) = tree["names"]
    assert tree["people"] == 1 and tree["names"][who]["personId"]
    assert int(who) in tree["fit"]["familysearch"]
    assert tree["fit"]["trove"] == [] and tree["fit"]["geneteka"] == []


def test_a_gap_names_the_sources_that_could_fill_it(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", "1910", root=True)
    def gaps() -> dict:
        found = sourcebook.against(world.db, world.registry, world.settings.get(), [pid])["gaps"]
        return {g["record"]: g for g in found}
    marriage = gaps()["marriage"]
    assert "marriage records in Ohio" in marriage["text"]
    assert "familysearch" in marriage["could"] and "freebmd" not in marriage["could"]
    assert "newspapers-com" not in marriage["could"] and marriage["people"] == [pid]
    world.settings.update({"sources": {"familysearch": {"enabled": True}}})
    assert "marriage" not in gaps()
    world.settings.update({"sources": {"familysearch": {"enabled": True, "who": "person", "who_id": pid + 1}}})
    assert "marriage" in gaps()


def test_someone_who_may_be_living_is_only_counted(world: World) -> None:
    pid = world.person("Alice", "Moore", "F", "1990", "Ohio", root=True)
    found = sourcebook.against(world.db, world.registry, world.settings.get(), [pid])
    assert found["living"] == 1 and found["names"] == {} and found["gaps"] == []


# A site of your own ---------------------------------------------------------------------

SITE = {"name": "Ohio county deaths", "website": "https://records.example.org/", "about": "Deaths by county",
        "search": "https://records.example.org/?q={given}+{surname}&y={death_year}", "records": ["death"],
        "places": ["Ohio"], "first": 1867, "last": 1950, "cost": "open", "ai": "barred"}


def test_a_site_you_add_gets_prepared_searches(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    cid = inside.post("/api/sources/own", json=SITE).json()["id"]
    added = by_id(inside)[cid]
    assert added["own"] and added["enabled"] and added["good_for"] == ["death"] and added["where"] == ["Ohio"]
    assert "AI not allowed" in labels(added) and not added["ai_allowed"]
    s = inside.app.state.services  # type: ignore[attr-defined]
    site = s.registry.connectors[cid]
    person = known(s.db, inside.get("/api/people").json()["people"][0]["id"])
    assert site.applies(person)
    assert site.link(person) == "https://records.example.org/?q=Thomas+Hawthorne&y=1910"
    tree = inside.get("/api/sources/tree").json()
    assert len(tree["fit"][cid]) == 1

    assert inside.post("/api/sources/own", json={**SITE, "id": cid, "places": ["Texas"]}).json()["id"] == cid
    assert by_id(inside)[cid]["where"] == ["Texas"]
    assert inside.get("/api/sources/tree").json()["fit"][cid] == []
    assert inside.delete(f"/api/sources/own/{cid}").status_code == 200
    assert cid not in by_id(inside)


def test_removing_your_site_keeps_what_you_found_there(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    cid = inside.post("/api/sources/own", json=SITE).json()["id"]
    s = inside.app.state.services  # type: ignore[attr-defined]
    db = s.db
    with db.change("you", "artifact", "Uploaded a death") as c:
        s.library.add(c, b"A death in Ohio", "A death", kind="record")
        c.conn.execute("UPDATE artifact SET source = ?", (SITE["name"],))
    assert by_id(inside)[cid]["record"]["found"] == 1
    assert inside.delete(f"/api/sources/own/{cid}").status_code == 200
    assert db.value("SELECT count(*) FROM artifact WHERE source = ?", SITE["name"]) == 1


@pytest.mark.parametrize("bad", [
    {"website": "javascript:alert(1)"}, {"name": ""}, {"search": "ftp://x/{name}"}, {"records": ["gossip"]},
    {"first": 1950, "last": 1800}, {"search": "https://records.example.org/?q={password}"}])
def test_a_site_that_makes_no_sense_is_refused(inside: TestClient, bad: dict) -> None:  # noqa: F811
    assert inside.post("/api/sources/own", json={**SITE, **bad}).status_code in (400, 422)
    assert not [s for s in by_id(inside).values() if s["own"]]


def test_only_your_own_sites_can_be_removed(inside: TestClient) -> None:  # noqa: F811
    assert inside.delete("/api/sources/own/familysearch").status_code == 404
    assert "familysearch" in by_id(inside)

"""Nothing is searched for, prepared or named as worth finding that cannot exist for the person."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from conftest import World, certificate
from fastapi.testclient import TestClient

from genealogy_agent import asking, fitting, questions, strategy
from genealogy_agent.app import create_app
from genealogy_agent.connectors import BUILT_IN
from genealogy_agent.connectors.assisted import (
    FamilySearch,
    FindAGrave,
    FreeBmd,
    IrishCensus,
    OwnPapers,
    PassengerLists,
)
from genealogy_agent.connectors.census import Census1950
from genealogy_agent.connectors.open_sources import Newspapers, WikiTree
from genealogy_agent.connectors.world import OpenArchives
from genealogy_agent.court import Wanted
from genealogy_agent.db import now
from genealogy_agent.tree import Known, known

THOMAS = Known(1, "Thomas", "Hawthorne", "M", [("Thomas", "Hawthorne")], (1842, 1842), True, (1910, 1910),
               ["Millbrook, Ohio"])
AVERY = Known(2, "Avery", "Hawthorne", "", [("Avery", "Hawthorne")], (1990, 1990), True, (None, None),
              ["Millbrook, Ohio"], living="yes")
CHILD = replace(THOMAS, birth=(1870, 1870), death=(1874, 1874))


def turn_on(world: World, *names: str) -> None:
    for name in names:
        world.registry.connectors[name].enabled_by_default = True


def edit(world: World, pid: int, **values: object) -> None:
    with world.db.change("you", "edit", "Edited") as c:
        c.update("person", pid, **values)


def sources(world: World) -> set[str]:
    return {r["source"] for r in world.db.all("SELECT source FROM request WHERE status = 'open'")}


@pytest.mark.parametrize(("record", "person", "years", "can"), [
    ("burial", AVERY, (None, None), False), ("death", AVERY, (None, None), False),
    ("obituary", AVERY, (None, None), False), ("probate", AVERY, (None, None), False),
    ("birth", AVERY, (None, None), True), ("marriage", AVERY, (None, None), True),
    ("burial", replace(AVERY, living="unknown"), (None, None), True),  # they may have died
    ("census", AVERY, (None, None), False),  # none since 1950 is open
    ("census", replace(AVERY, birth=(1944, 1944)), (None, None), True),
    ("census", THOMAS, (1920, 1920), False), ("census", THOMAS, (1910, 1910), True),
    ("birth", THOMAS, (1900, 1905), True),  # registered late
    ("death", THOMAS, (1800, 1830), False), ("probate", THOMAS, (1910, 1940), True),
    ("marriage", CHILD, (None, None), False), ("military", CHILD, (None, None), False),
    ("burial", CHILD, (None, None), True),
    ("census", replace(THOMAS, deaths=[(1910, 1910), (1921, 1921)]), (1920, 1920), True),  # would settle which
    ("census", Known(3, "Ann", "", "F", [], (None, None), False, (None, None), []), (1850, 1850), True),
])
def test_a_record_must_fit_the_life(record: str, person: Known, years: tuple[int | None, int | None],
                                    can: bool) -> None:
    assert (fitting.span(record, person, *years) is not None) is can


def test_a_source_must_be_able_to_hold_something_on_them() -> None:
    assert not fitting.fits(FindAGrave(), AVERY) and fitting.fits(FindAGrave(), THOMAS)
    assert not fitting.fits(WikiTree(), AVERY)  # it hides living people
    assert fitting.fits(FamilySearch(), AVERY) and "death" not in FamilySearch().applies(AVERY)
    assert "census" not in FamilySearch().applies(AVERY) and "death" not in OwnPapers().applies(AVERY)
    assert all(fitting.fits(c(), replace(THOMAS, places=[], death_place="")) for c in BUILT_IN
               if c.years[0] <= 1910 and c.id != "irish-census")
    # Someone who lived and died in Ireland is not in American papers or passenger lists.
    stayed = replace(THOMAS, places=["Cork, Ireland"], death_place="Cork, Ireland")
    assert not fitting.fits(Newspapers(), stayed) and not PassengerLists().applies(stayed)
    assert fitting.fits(Newspapers(), replace(stayed, death_place="")) and fitting.fits(FindAGrave(), stayed)


def test_sources_go_by_the_years_people_lived() -> None:
    born_1945 = replace(THOMAS, birth=(1945, 1945), death=(1948, 1948))
    assert Census1950().plan(replace(born_1945, death=(None, None))) and not Census1950().plan(born_1945)
    assert not any("marriage" in q.description for q in Newspapers().plan(CHILD))
    assert any("1892–1905 " in q.description or "1892–1905," in q.description
               for q in Newspapers().plan(replace(THOMAS, birth=(1874, 1874), death=(1905, 1905))))
    dutch = replace(THOMAS, birth=(1960, 1960), death=(None, None), places=["Leiden, Netherlands"], living="yes")
    assert not OpenArchives().plan(dutch) and OpenArchives().plan(replace(dutch, birth=(1900, 1900)))
    # A register of deaths may hold someone born before it began.
    older = replace(THOMAS, birth=(1800, 1800), death=(1870, 1870), places=["Leeds, England"])
    assert not FreeBmd().applies(older) and FreeBmd().covers(older) and fitting.fits(FreeBmd(), older, ("death",))
    assert not fitting.fits(FreeBmd(), older, ("birth",), 1800, 1800)
    irish = replace(THOMAS, birth=(1870, 1870), death=(1920, 1920), places=["Cork, Ireland"])
    assert not IrishCensus().applies(irish) and fitting.fits(IrishCensus(), irish, ("census",), 1901, 1901)


def test_no_grave_is_suggested_for_the_living_and_waiting_ones_go(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "12 Mar 1990", "Millbrook, Ohio", root=True)
    turn_on(world, "find-a-grave", "own-papers")
    edit(world, pid, research_living=1)
    world.run()
    assert sources(world) == {"find-a-grave", "own-papers"}  # nobody said whether they are living
    asked = asking.choose(world.db, world.agent.targets())
    assert asked and asked.kind == "died" and "graves" in asked.why
    edit(world, pid, living="yes")
    world.run()
    assert sources(world) == {"own-papers"}
    assert "death" not in world.db.value("SELECT why FROM request")
    said = world.db.one("SELECT message FROM event WHERE message LIKE 'Removed the prepared search%'")["message"]
    assert "Find a Grave" in said and said.endswith("because they are living")
    edit(world, pid, living="no")
    world.run()
    assert "find-a-grave" in sources(world)  # it was never marked as searched


def test_waiting_searches_go_when_research_on_the_living_stops(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "12 Mar 1990", "Millbrook, Ohio", root=True)
    turn_on(world, "familysearch", "own-papers")
    edit(world, pid, research_living=1, living="yes")
    world.run()
    assert sources(world) == {"familysearch", "own-papers"}
    edit(world, pid, research_living=0)
    world.run()
    assert sources(world) == {"own-papers"}


def test_what_fits_is_left_alone(world: World) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    turn_on(world, "familysearch", "own-papers", "find-a-grave", "ancestry", "newspapers-com")
    world.settings.update({"open_requests": 10})
    for _ in range(8):  # through the general searches and those that answer questions
        world.run()
        with world.db.tx() as conn:
            conn.execute("UPDATE request SET status = 'nothing' WHERE id IN "
                         "(SELECT min(id) FROM request WHERE status = 'open')")
    assert world.db.value("SELECT count(*) FROM request") > 5
    assert not world.db.one("SELECT 1 FROM event WHERE message LIKE 'Removed%'")


def test_searches_for_a_record_go_once_it_cannot_exist(world: World) -> None:
    son = world.person("Avery", "Hawthorne", "M", "1960", "Millbrook, Ohio", root=True)
    mother = world.person("Joan", "Pell", "F", "1935")
    world.parent(son, mother, "mother")
    edit(world, son, research_living=1)
    edit(world, mother, research_living=1)
    with world.db.tx() as conn:
        for key in ("death|mother joan|1990-2000", "marriage|mother joan|1955-1960", "death|father carl|1990-2000"):
            conn.execute("INSERT INTO request (person_id, source, key, title, why, created_at) VALUES (?,?,?,?,?,?)",
                         (son, "familysearch", key, key, "", now()))

    def keys() -> set[str]:
        return {r["key"].split("|")[1] + " " + r["key"].split("|")[0] for r in world.db.all("SELECT * FROM request")}

    fitting.tidy(world.db, world.registry)
    assert len(keys()) == 3
    edit(world, mother, living="yes")
    fitting.tidy(world.db, world.registry)
    assert keys() == {"mother joan marriage", "father carl death"}
    person = known(world.db, son)
    assert not fitting.possible(world.db, person, Wanted("death", "mother", "Joan", "Pell", None, None, "", ""))
    assert fitting.possible(world.db, person, Wanted("death", "mother", "Ruth", "Vane", None, None, "", ""))
    assert not fitting.possible(world.db, person, Wanted("census", "father", "Carl", "Hawthorne", 1860, 1870, "", ""))


def test_finds_that_cannot_be_theirs_go_and_may_come_back(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "1990", root=True)
    edit(world, pid, research_living=1)
    with world.db.tx() as conn:
        for source in ("find-a-grave", "nara-catalog"):
            conn.execute("INSERT INTO search (person_id, source, key, description, results, searched_at) "
                         "VALUES (?,?,'k','d',1,?)", (pid, source, now()))
            conn.execute("INSERT INTO lead (person_id, search_id, source, external_id, title, status) VALUES "
                         "(?, last_insert_rowid(), ?, 'x', 'A stone', 'open')", (pid, source))
    fitting.tidy(world.db, world.registry)
    assert world.db.value("SELECT count(*) FROM lead") == 2
    edit(world, pid, living="yes")
    fitting.tidy(world.db, world.registry)
    assert [r["source"] for r in world.db.all("SELECT source FROM lead")] == ["nara-catalog"]
    assert [r["source"] for r in world.db.all("SELECT source FROM search")] == ["nara-catalog"]


def test_questions_and_reviews_name_only_what_can_exist(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "1990", "Millbrook, Ohio", root=True)
    edit(world, pid, living="yes", research_living=1)
    found = {w.record for q in questions.of(world.db, pid) for w in q.looking}
    assert found and not found & {"death", "burial", "obituary", "probate", "census"}
    review = strategy.parse(world.db, known(world.db, pid), {"assessment": "x", "searches": [
        {"record": r, "who": "person", "given": "Avery", "surname": "Hawthorne"} for r in ("burial", "marriage")]})
    assert [x["record"] for x in review["searches"]] == ["marriage"]


def test_the_judge_cannot_send_anyone_after_a_grave_of_the_living(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "12 March 1990", "Millbrook, Ohio", root=True)
    edit(world, pid, living="yes", research_living=1)
    turn_on(world, "find-a-grave", "familysearch")
    world.model.ruling = {"ruling": "insufficient", "relies_on": [], "missing": "", "justification": "Too thin.",
                          "leads": [{"record": r, "who": "person"} for r in ("burial", "death", "birth")]}
    world.record(*certificate("Avery", born="12 March 1990", kind="birth", made="1990"))
    world.run()
    assert world.db.one("SELECT 1 FROM ruling WHERE leads LIKE '%burial%'")
    keys = [r["key"] for r in world.db.all("SELECT key FROM request")]
    assert any(k.startswith("birth|") for k in keys) and not any(k.startswith(("burial", "death")) for k in keys)


def test_marking_someone_living_takes_effect_at_once(tmp_path: Path) -> None:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False, hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        c.post("/api/trees", json={"person": {"given": "Avery", "surname": "Hawthorne", "birth_date": "1990"}})
        db = app.state.services.db
        pid = db.value("SELECT id FROM person")
        c.patch(f"/api/person/{pid}", json={"research_living": True})
        for source in ("find-a-grave", "familysearch"):
            with db.tx() as conn:
                conn.execute("INSERT INTO request (person_id, source, key, title, why, created_at) VALUES "
                             "(?,?,'','Parents of Avery Hawthorne','',?)", (pid, source, now()))
        assert len(c.get(f"/api/leads/{pid}").json()["requests"]) == 2
        assert c.patch(f"/api/person/{pid}", json={"living": "yes"}).status_code == 200  # the agent is not running
        assert [r["source"] for r in c.get(f"/api/leads/{pid}").json()["requests"]] == ["familysearch"]

"""One person is researched as far as possible before the next."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import World
from test_queue import Shelf, done, labels

from genealogy_agent.agent import Agent
from genealogy_agent.connectors.base import Found, Lead, SourceError
from genealogy_agent.llm import ModelError

EMPTY = {"transcription": "Nothing", "people": [], "relations": []}


def family(world: World) -> tuple[int, int, int]:
    """Ada, her father Ben and his father Cal, all long dead."""
    ada = world.person("Ada", "Moss", "F", "1880", "Ohio", death="1950", root=True)
    ben = world.person("Ben", "Moss", "M", "1850", "Ohio", death="1920")
    cal = world.person("Cal", "Moss", "M", "1820", "Ohio", death="1890")
    world.parent(ada, ben, "father")
    world.parent(ben, cal, "father")
    return ada, ben, cal


def search(world: World) -> bool:
    """One step of the worker that searches, while the one that reads is busy."""
    return world.agent.step([world.agent._research_one])


class Records(Shelf):
    """Every first search finds a record that must be read."""

    def search(self, query):
        return [Lead(query.key, f"About {query.key}")] if query.key.endswith("0") else []

    def fetch(self, lead, person):
        return Found(lead.title, text=f"Page {lead.external_id}")


def test_nearest_first_and_each_to_the_end(world: World) -> None:
    family(world)
    world.registry.add(Shelf())
    world.run()
    assert done(world) == [f"Search Shelf for {name} {n}" for name in ("Ada", "Ben", "Cal") for n in range(2)]


def test_a_source_that_pauses_is_waited_for(world: World) -> None:
    family(world)
    shelf = Shelf()
    shelf.interval = 60.0
    world.registry.add(shelf)
    assert search(world) and not search(world)
    assert world.agent.activity["text"] == "Waiting for a source to be ready again, to go on with Ada Moss."
    world.time += timedelta(minutes=2)
    assert search(world)
    assert done(world) == ["Search Shelf for Ada 0", "Search Shelf for Ada 1"]


def test_a_source_that_is_down_for_long_does_not_hold_up_the_rest(world: World) -> None:
    ada, ben, _ = family(world)

    class Down(Shelf):
        def search(self, query):
            raise SourceError("Down.", retry_after=6 * 3600)

    world.registry.add(Down())
    world.registry.add(Shelf("Attic", 2))
    world.run()
    assert [x for x in done(world) if "Attic" in x][:3] == [
        "Search Attic for Ada 0", "Search Attic for Ada 1", "Search Attic for Ben 0"]
    assert labels(world)[0].startswith("Search Shelf for ")
    assert {ada, ben} <= {x["person_id"] for x in world.agent.queue()}


def test_what_was_found_is_read_before_the_next_person(world: World) -> None:
    family(world)
    world.registry.add(Records())
    world.settings.update({"reads_per_search": 0})
    world.model.readings = [dict(EMPTY) for _ in range(20)]
    for _ in range(12):
        search(world)
        world.time += timedelta(seconds=10)
    assert not [x for x in done(world) if "Ben" in x]
    assert "What was found for Ada Moss" in world.agent.activity["text"]
    world.run()
    assert [x for x in done(world) if "Cal" in x]


def test_a_model_that_is_down_does_not_hold_up_the_rest(world: World) -> None:
    family(world)
    world.registry.add(Records())
    world.settings.update({"reads_per_search": 0})
    world.model.error = ModelError("Down.", temporary=True)
    world.run()
    assert [x for x in done(world) if "Cal" in x]


def test_waiting_for_reading_that_never_comes_ends(world: World) -> None:
    family(world)
    world.registry.add(Records())
    world.settings.update({"reads_per_search": 0})
    for _ in range(12):
        search(world)
        world.time += timedelta(seconds=10)
    world.time += timedelta(hours=3)
    assert search(world) and "Ben" in done(world)[-1]


def test_it_stays_with_the_same_person_when_someone_nearer_gets_work(world: World) -> None:
    ada, ben, cal = family(world)
    world.db.set("focus", cal)
    assert world.agent._order([ada, ben, cal], []) == [cal, ada, ben]
    assert world.agent._order([ada, ben], []) == [ada, ben]  # nothing left to do for Cal


@pytest.mark.parametrize("missed", [True, False])
def test_repeats_wait_until_everyone_had_a_turn(world: World, missed: bool) -> None:
    ada, ben, cal = family(world)
    world.registry.add(Shelf())
    with world.db.tx() as conn:
        for name, pid in (("Ada", ada), ("Ben", ben))[:2 if missed else 1]:
            for n in range(2):
                conn.execute("INSERT INTO search (person_id, source, key, description, results, searched_at) VALUES "
                             "(?, 'shelf', ?, '', 0, ?)",
                             (pid, f"{name}-{n}", (world.time - timedelta(days=100)).isoformat()))
    world.db.set("focus", ada)
    expected = labels(world)
    assert expected[0] == f"Search Shelf for {'Cal' if missed else 'Ben'} 0"
    assert expected[-1] == f"Search Shelf for {'Ben' if missed else 'Ada'} 1"
    world.run()
    assert done(world) == expected


def test_a_restart_goes_on_with_the_same_person(world: World) -> None:
    _, ben, _ = family(world)
    world.registry.add(Shelf())
    while "Search Shelf for Ben 0" not in done(world):
        search(world)
        world.time += timedelta(seconds=10)
    again = Agent(world.db, world.settings, world.library, world.registry, world.model, clock=lambda: world.time)
    assert world.db.get("focus") == ben and again.queue()[0]["label"] == "Search Shelf for Ben 1"


def test_records_of_the_person_under_way_are_read_first(world: World) -> None:
    ada, ben, _ = family(world)
    world.model.readings = [dict(EMPTY) for _ in range(2)]
    ids = {}
    for name, pid in (("Ada", ada), ("Ben", ben)):
        with world.db.change("agent", "artifact", f"Found {name}") as c:
            ids[pid], _ = world.library.add(c, name.encode(), name)
            c.conn.execute("INSERT INTO lead (person_id, source, external_id, title, status, artifact_id) "
                           "VALUES (?, 'shelf', ?, ?, 'fetched', ?)", (pid, name, name, ids[pid]))
    world.db.set("focus", ben)
    assert world.agent.step([world.agent._read_one])
    assert world.db.value("SELECT status FROM artifact WHERE id = ?", ids[ben]) == "read"
    assert world.db.value("SELECT status FROM artifact WHERE id = ?", ids[ada]) == "new"

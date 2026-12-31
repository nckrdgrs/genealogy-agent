"""The queue: the searches and leads still waiting, worked out from the jobs the agent picks from."""

from __future__ import annotations

from datetime import timedelta

from conftest import World
from numbers_client import TestClient
from test_app import client, inside, start  # noqa: F401

from genealogy_agent.connectors.base import Connector, Found, Lead, Query, SourceError


class Shelf(Connector):
    interval = 1.0

    def __init__(self, name: str = "Shelf", order: int = 1) -> None:
        self.id, self.name, self.order = name.lower(), name, order
        super().__init__()
        self.down = False
        self.leads: list[Lead] = []
        self.during = lambda: None  # called while a search is under way

    def plan(self, person):
        return [Query(f"{person.given}-{n}", f"{person.given} {n}", {}) for n in range(2)]

    def search(self, query):
        self.during()
        if self.down:
            raise SourceError(f"{self.name} is down.")
        found, self.leads = self.leads, []
        return found

    def fetch(self, lead, person):
        return Found(lead.title, text="Nothing of use.", kind="clue")


def labels(world: World) -> list[str]:
    return [x["label"] for x in world.agent.queue()]


def done(world: World) -> list[str]:
    return [r["label"] for r in world.db.all("SELECT label FROM action WHERE phase = 'Discovery' ORDER BY id")]


def family(world: World) -> None:
    child = world.person("Ada", "Moss", "F", "1880", "Ohio", death="1950", root=True)
    world.parent(child, world.person("Ben", "Moss", "M", "1850", "Ohio", death="1920"), "father")


def test_the_queue_is_what_the_agent_then_does_in_that_order(world: World) -> None:
    family(world)
    for shelf in (Shelf(), Shelf("Attic", 2)):
        world.registry.add(shelf)
    expected = labels(world)
    assert len(expected) == 8 and expected[:3] == [
        "Search Shelf for Ada 0", "Search Shelf for Ada 1", "Search Attic for Ada 0"]
    assert done(world) == []  # looking at the queue starts nothing
    world.run()
    assert done(world) == expected
    assert world.agent.queue() == []


def test_a_search_under_way_is_not_queued_and_its_leads_are(world: World) -> None:
    world.person("Ada", "Moss", "F", "1880", "Ohio", death="1950", root=True)
    shelf = Shelf()
    shelf.leads = [Lead("1", "A letter")]
    world.registry.add(shelf)
    seen: list[list[str]] = []
    shelf.during = lambda: seen.append(labels(world))
    world.agent.step()
    assert seen == [["Search Shelf for Ada 1"]]
    assert labels(world) == ["Open A letter on Shelf", "Search Shelf for Ada 1"]


def test_what_a_resting_source_holds_up_comes_last_and_says_why(world: World) -> None:
    world.person("Ada", "Moss", "F", "1880", "Ohio", death="1950", root=True)
    shelf = Shelf()
    shelf.down = True
    world.registry.add(shelf)
    world.registry.add(Shelf("Attic", 2))
    world.agent.step()
    queue = world.agent.queue()
    # The search that failed gives way to the source's other one.
    assert [x["label"] for x in queue] == ["Search Attic for Ada 0", "Search Attic for Ada 1",
                                           "Search Shelf for Ada 1", "Search Shelf for Ada 0"]
    assert not queue[0]["resting_until"] and queue[2]["resting_until"] and queue[2]["error"] == "Shelf is down."
    world.time += timedelta(hours=1)
    assert labels(world)[0] == "Search Shelf for Ada 1"


def test_nobody_who_may_be_living_is_queued(world: World) -> None:
    child = world.person("Ada", "Moss", "F", root=True)
    world.registry.add(Shelf())
    assert world.agent.queue() == []
    with world.db.tx() as conn:
        conn.execute("UPDATE person SET research_living = 1 WHERE id = ?", (child,))
    assert len(world.agent.queue()) == 2


def test_the_queue_can_be_filtered(inside: TestClient) -> None:  # noqa: F811
    assert inside.get("/api/queue").json() == {"jobs": [], "total": 0, "held": ""}
    start(inside)
    registry = inside.app.state.services.agent.registry  # type: ignore[attr-defined]
    for connector in registry.connectors.values():
        connector.enabled_by_default = False
    registry.add(Shelf())
    page = inside.get("/api/queue?limit=1").json()
    assert page["total"] == 2 and [x["label"] for x in page["jobs"]] == ["Search Shelf for Thomas 0"]
    assert page["jobs"][0]["person"] == "Thomas Hawthorne"
    assert inside.get("/api/queue?q=thomas 1").json()["total"] == 1
    person = page["jobs"][0]["person_id"]
    assert inside.get(f"/api/queue?person_id={person}").json()["total"] == 2
    other = inside.post("/api/trees", json={"person": {"given": "Ada"}, "activate": False}).json()["person_id"]
    assert inside.get(f"/api/queue?person_id={other}").json()["total"] == 0

"""Reading and searching in step: three records read for each new search, and a limit on the pile of unread ones."""

from __future__ import annotations

import io

import pytest
from conftest import World, certificate
from numbers_client import TestClient
from PIL import Image
from test_app import client, inside, start  # noqa: F401

from genealogy_agent.artifacts import PAGES_PER_READ
from genealogy_agent.balance import Balance, Hold
from genealogy_agent.connectors.base import Connector, Found, Lead, Query
from genealogy_agent.llm import ModelError
from genealogy_agent.settings import Overrides, Settings


class Archive(Connector):
    """Every search finds as many records as it is told to, each of them new."""

    id, name, order, interval = "archive", "Archive", 1, 0.0

    def __init__(self, finds: int = 5, searches: int = 30) -> None:
        super().__init__()
        self.finds, self.searches = finds, searches

    def plan(self, person):
        return [Query(f"q{n}", f"{person.given} {n}", {}) for n in range(self.searches)]

    def search(self, query):
        return [Lead(f"{query.key}-{n}", f"Ada Moss {query.key}-{n}") for n in range(self.finds)]

    def fetch(self, lead, person):
        return Found(lead.title, text=f"Page {lead.external_id}")


def begin(world: World, archive: Archive, **settings: int) -> None:
    world.person("Ada", "Moss", "F", "1880", "Ohio", death="1950", root=True)
    world.registry.add(archive)
    world.settings.update(settings)
    world.model.readings = [{"transcription": "Nothing", "people": [], "relations": []} for _ in range(2000)]


def unread(world: World) -> int:
    return world.db.value("SELECT count(*) FROM artifact WHERE status = 'new'")


def searches(world: World) -> int:
    return world.db.value("SELECT count(*) FROM search")


def search(world: World, times: int = 400) -> None:
    """Let only the searches run, as when the model is busy with one record."""
    for _ in range(times):
        world.agent.step([world.agent._research_one])


def read(world: World, times: int = 1) -> None:
    for _ in range(times):
        assert world.agent.step([world.agent._read_one])


def test_three_are_read_for_each_search(world: World) -> None:
    begin(world, Archive())
    search(world)
    assert (searches(world), unread(world)) == (1, 5)  # what the search found is opened, but nothing new is searched
    read(world, 2)
    search(world)
    assert searches(world) == 1
    read(world)
    search(world)
    assert (searches(world), unread(world)) == (2, 7)


def test_searches_are_free_once_nothing_waits(world: World) -> None:
    begin(world, Archive(finds=1, searches=6))
    search(world)
    assert searches(world) == 1
    read(world)
    search(world)
    assert searches(world) == 2


def test_the_pile_stops_downloads_until_half_is_read(world: World) -> None:
    begin(world, Archive(finds=30), unread_limit=20)
    search(world)
    assert (searches(world), unread(world)) == (1, 20)
    assert "20 records are waiting to be read" in world.agent.activity["text"]
    read(world, 9)
    search(world)
    assert unread(world) == 11
    read(world)
    search(world)
    assert (searches(world), unread(world)) == (1, 20)  # the other ten the search found


@pytest.mark.parametrize("why", ["down", "set aside", "spent"])
def test_when_reading_stops_searches_go_on_up_to_the_limit(world: World, monkeypatch, why: str) -> None:
    begin(world, Archive(finds=4), unread_limit=10)
    if why == "spent":
        monkeypatch.setattr(world.model, "share_spent", lambda endpoint: "The limit is reached.")
    search(world, 5)
    if why == "down":
        world.model.error = ModelError("Down.", temporary=True)
        assert not world.agent.step([world.agent._read_one])
    if why == "set aside":
        for r in world.db.all("SELECT id FROM artifact"):
            world.agent.health.set_aside(("read", r["id"]))
    search(world, 6)
    assert searches(world) > 1
    if why != "set aside":  # there, the records found next can be read again
        search(world)
        assert unread(world) == 10
        assert not world.agent.step([world.agent._research_one])


def test_what_the_user_adds_is_never_held_back_and_is_read_first(world: World) -> None:
    begin(world, Archive(finds=5), unread_limit=5)
    search(world)
    text, reading = certificate()
    world.model.readings.clear()
    mine = world.record(text, reading, title="My own")
    with world.db.tx() as conn:
        conn.execute("UPDATE event SET artifact_id = ? WHERE message = 'Uploaded My own'", (mine,))
    assert unread(world) == 6
    read(world)
    assert world.db.value("SELECT status FROM artifact WHERE id = ?", mine) == "read"


def test_a_record_that_cannot_be_read_leaves_the_pile_and_counts(world: World) -> None:
    begin(world, Archive())
    search(world)
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET status = 'read' WHERE id != 1")
    world.model.error = ModelError("It makes no sense.")
    for _ in range(6):
        world.agent.step([world.agent._read_one])
    assert unread(world) == 0 and world.agent.balance._read == 1


def test_a_long_file_counts_by_its_parts(world: World) -> None:
    begin(world, Archive())
    out = io.BytesIO()
    pages = [Image.new("RGB", (60, 80), "white") for _ in range(PAGES_PER_READ * 3 + 1)]
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:])
    with world.db.change("you", "artifact", "Uploaded a book") as c:
        world.library.add(c, out.getvalue(), "A book")
    search(world, 3)
    assert searches(world) == 0
    while world.agent.balance._read < 3:
        read(world)
    search(world, 3)
    assert (searches(world), world.db.value("SELECT status FROM artifact WHERE id = 1")) == (1, "new")


def test_everything_is_searched_and_read_in_the_end(world: World) -> None:
    begin(world, Archive(finds=3, searches=5), unread_limit=4)
    world.run(400)
    assert (searches(world), unread(world)) == (5, 0)
    assert world.db.value("SELECT count(*) FROM artifact WHERE status = 'read'") == 15


def test_the_rules_alone() -> None:
    b = Balance()
    assert b.hold(0, True, 3, 50) is Hold.NONE
    assert b.hold(1, True, 3, 50) is Hold.SEARCHES
    assert b.hold(1, False, 3, 50) is Hold.NONE
    assert b.hold(1, True, 0, 50) is Hold.NONE  # no balance wanted
    assert b.hold(900, False, 3, 0) is Hold.NONE  # no limit wanted
    assert b.hold(50, False, 3, 50) is Hold.ALL
    assert b.hold(26, False, 3, 50) is Hold.ALL
    assert b.hold(26, False, 3, 100) is Hold.NONE  # a raised limit counts at once
    assert b.hold(50, False, 3, 50) is Hold.ALL
    assert b.hold(25, False, 3, 50) is Hold.NONE
    assert b.hold(49, False, 3, 50) is Hold.NONE


def test_the_limit_comes_from_the_environment() -> None:
    assert (Settings().reads_per_search, Settings().unread_limit) == (3, 50)
    env = Overrides({"UNREAD_LIMIT": "80", "READS_PER_SEARCH": "4"})
    assert env.values == {"unread_limit": 80, "reads_per_search": 4} and env.fixed["unread_limit"] == "UNREAD_LIMIT"
    bad = Overrides({"UNREAD_LIMIT": "many"})
    assert not bad.values and bad.errors
    assert env.over(Settings(unread_limit=10)).unread_limit == 80


def test_the_log_says_why_searches_wait(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    agent = inside.app.state.services.agent  # type: ignore[attr-defined]
    for connector in agent.registry.connectors.values():
        connector.enabled_by_default = False
    agent.registry.add(Archive())
    assert inside.get("/api/queue").json()["held"] == ""
    inside.put("/api/settings", json={"settings": {"unread_limit": 1}, "keys": {}})
    inside.post("/api/artifacts", files={"files": ("a.txt", b"A letter", "text/plain")})
    assert inside.get("/api/queue").json()["held"] == (
        "1 record is waiting to be read, so searches and downloads wait until none are left.")

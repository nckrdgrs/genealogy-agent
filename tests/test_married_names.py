"""Women are searched for under their married name first, and shown with both surnames."""

from __future__ import annotations

from pathlib import Path

from conftest import World, certificate
from fastapi.testclient import TestClient

from genealogy_agent.app import create_app
from genealogy_agent.connectors.base import Connector, Query
from genealogy_agent.proposals import filed_under
from genealogy_agent.tree import add_couple, known


class Shelf(Connector):
    """Notes the name it is asked to plan for."""

    interval = 1.0

    def __init__(self, id: str, *, birth_name: bool = False) -> None:
        self.id = self.name = id
        super().__init__()
        self.birth_name = birth_name

    def plan(self, person):
        return [Query(person.name, person.name, {})]

    def search(self, query):
        return []


def wed(world: World, a: int, b: int, date: str = "") -> None:
    with world.db.change("you", "edit", "Married") as c:
        add_couple(world.db, c, a, b, date)


def also(world: World, person: int, surname: str, kind: str) -> None:
    with world.db.change("you", "edit", "Named") as c:
        c.insert("person_name", person_id=person, given="Hannah", surname=surname, kind=kind)


def hannah(world: World, surname: str = "Pell") -> int:
    """A married woman who starts the tree."""
    wife = world.person("Hannah", surname, "F", "1845", "Millbrook, Ohio", death="1910", root=True)
    wed(world, wife, world.person("Thomas", "Hawthorne", "M"))
    return wife


def surnames(world: World, person: int) -> list[str]:
    return [p.surname for p in known(world.db, person).by_surname()]


def test_a_womans_married_name_comes_before_her_maiden_name(world: World) -> None:
    wife = hannah(world)
    assert surnames(world, wife) == ["Hawthorne", "Pell"]
    assert known(world.db, wife).name == "Hannah Pell"  # who she is does not change, only how she is looked for
    husband = world.db.value("SELECT id FROM person WHERE given = 'Thomas'")
    assert surnames(world, husband) == ["Hawthorne"]
    wed(world, wife, world.person("Amos", "Reed", "M"), "1880")
    assert surnames(world, wife) == ["Reed", "Hawthorne", "Pell"]


def test_one_known_surname_is_searched_once(world: World) -> None:
    assert surnames(world, hannah(world, "")) == ["Hawthorne"]
    assert surnames(world, world.person("Ada", "Moss", "F")) == ["Moss"]
    cousin = world.person("Ruth", "Hawthorne", "F")
    wed(world, cousin, world.person("Caleb", "Hawthorne", "M"))
    assert surnames(world, cousin) == ["Hawthorne"]


def test_a_married_name_can_come_from_her_other_names(world: World) -> None:
    ada = world.person("Hannah", "Pell", "F")
    also(world, ada, "Pel", "as recorded")
    assert surnames(world, ada) == ["Pell"]  # only another spelling
    also(world, ada, "Vane", "as recorded")
    assert surnames(world, ada) == ["Vane", "Pell"]
    also(world, ada, "Moss", "married")
    assert surnames(world, ada) == ["Moss", "Pell"]


def test_every_source_is_searched_under_the_married_name_first(world: World) -> None:
    wife = hannah(world)
    for shelf in (Shelf("a"), Shelf("b"), Shelf("births", birth_name=True)):
        world.registry.add(shelf)
    world.run()
    done = [(r["source"], r["key"]) for r in world.db.all("SELECT * FROM search WHERE person_id = ? ORDER BY id", wife)]
    assert sorted(done[:3]) == [("a", "Hannah Hawthorne"), ("b", "Hannah Hawthorne"), ("births", "Hannah Pell")]
    assert sorted(done[3:]) == [("a", "Hannah Pell"), ("b", "Hannah Pell")]


def test_a_prepared_search_tries_the_maiden_name_once_the_married_one_finds_nothing(world: World) -> None:
    wife = hannah(world)
    world.registry.connectors["familysearch"].enabled_by_default = True

    def asked() -> list:
        return world.db.all("SELECT * FROM request WHERE person_id = ? ORDER BY id", wife)

    world.run()
    [first] = asked()
    assert first["title"] == "Parents of Hannah Pell, searched as Hannah Hawthorne"
    assert "q.surname=Hawthorne" in first["url"]
    assert first["terms"].startswith("Name: Hannah Hawthorne\nSurname at birth: Pell\n")
    with world.db.tx() as conn:
        conn.execute("UPDATE request SET status = 'nothing'")
    world.run()
    assert len(asked()) == 2
    second = asked()[1]
    assert second["title"] == "Parents of Hannah Pell" and "q.surname=Pell" in second["url"]
    assert "Married name: Hawthorne" in second["terms"]
    with world.db.tx() as conn:
        conn.execute("UPDATE request SET status = 'nothing'")
    world.run()
    assert len(asked()) == 2


def test_a_married_name_that_found_something_ends_the_prepared_search(world: World) -> None:
    hannah(world)
    world.registry.connectors["familysearch"].enabled_by_default = True
    world.run()
    with world.db.tx() as conn:
        conn.execute("UPDATE request SET status = 'done'")
    world.run()
    assert world.db.value("SELECT count(*) FROM request") == 1


def test_records_from_before_the_wedding_keep_her_maiden_name(world: World) -> None:
    person = known(world.db, hannah(world))
    names = {record: filed_under(person, None, "person", record)[1] for record in ("birth", "marriage", "death")}
    assert names == {"birth": "Pell", "marriage": "Pell", "death": "Hawthorne"}


def test_a_claimed_mother_is_looked_for_under_her_married_name_first(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    text, reading = certificate()
    world.record(text, reading)
    world.run()
    mothers = [s for given, s, _ in world.agent._hints(child) if given == "Hannah"]
    assert mothers == ["Hawthorne", "Pell"]


def test_the_tree_gives_both_surnames_only_when_both_are_known(tmp_path: Path) -> None:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False, hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        pid = c.post("/api/trees", json={"person": {"given": "Thomas", "surname": "Hawthorne", "sex": "M"}}
                     ).json()["person_id"]
        for given, surname, kind in (("Hannah", "Pell", "spouse_of"), ("Ruth", "", "spouse_of"),
                                     ("Clara", "Hawthorne", "sibling_of")):
            r = c.post("/api/people", json={"person": {"given": given, "surname": surname, "sex": "F"},
                                            "relations": [{"type": kind, "person_id": pid}]})
            assert r.status_code == 200, r.text
        people = {p["name"]: p["married"] for p in c.get("/api/tree/1").json()["people"]}
    assert people == {"Thomas Hawthorne": "", "Hannah Pell": "Hannah Hawthorne", "Ruth": "", "Clara Hawthorne": ""}

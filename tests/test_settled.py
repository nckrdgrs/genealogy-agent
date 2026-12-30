"""What the user put in the tree is known. It is not searched for, asked about or proven, unless they want that."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate
from fastapi.testclient import TestClient
from test_app import client, inside, start, work  # noqa: F401

from genealogy_agent import asking, conflicts, proposals, questions
from genealogy_agent.connectors.base import Connector, Lead, Query
from genealogy_agent.db import now
from genealogy_agent.settings import Overrides
from genealogy_agent.tree import known, origin, parents, slots, sought

THIN = {"ruling": "insufficient", "relies_on": [], "missing": "", "justification": "Too thin.",
        "leads": [{"record": "death", "who": "father"}, {"record": "birth", "who": "mother"}]}


class Register(Connector):
    id, name, interval = "register", "Register", 1.0

    def plan(self, person: Any) -> list[Query]:
        aim = "parents" if person.seeking else "anything"
        return [Query(f"{person.given} {aim}", f"{person.name} for {aim}", {})]

    def follow(self, person: Any, wanted: Any) -> list[Query]:
        return [Query(wanted.key, f"{wanted.title} (to settle a question)", {})]

    def search(self, query: Query) -> list[Lead]:
        return []


def family(world: World, *roles: str, status: str = "confirmed") -> int:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    for role, given, surname, sex in (("father", "Nathaniel", "Hawthorne", "M"), ("mother", "Hannah", "Pell", "F")):
        if role in roles:
            world.parent(child, world.person(given, surname, sex, "1812", "Ohio", death="1880"), role, status)
    return child


def requests(world: World, person: int) -> list[str]:
    return [r["title"] for r in world.db.all(
        "SELECT title FROM request WHERE person_id = ? AND status = 'open' ORDER BY id", person)]


def turn_on(world: World, *names: str) -> None:
    for name in names:
        world.registry.connectors[name].enabled_by_default = True


def close_all(world: World, person: int) -> None:
    for q in questions.of(world.db, person):
        if q.status != "answered":
            questions.close(world.db, person, q.kind)


@pytest.mark.parametrize("status", ["confirmed", "imported"])
def test_entered_parents_are_not_searched_for(world: World, status: str) -> None:
    child = family(world, "father", "mother", status=status)
    world.registry.add(Register())
    turn_on(world, "familysearch", "own-papers")
    labels = [x["label"] for x in world.agent.queue() if x["person_id"] == child]
    assert labels and not any("parents" in x for x in labels)  # only for the questions still open about them
    world.run()
    assert requests(world, child) and not any(x.startswith("Parents of") for x in requests(world, child))
    assert world.db.value("SELECT state FROM research WHERE person_id = ?", child) == "settled"
    father = parents(world.db, child)["father"]["parent_id"]
    assert any("parents" in x["label"] for x in world.agent.queue()) or world.db.one(
        "SELECT 1 FROM search WHERE person_id = ? AND key LIKE '%parents'", father)  # the line goes on above them
    assert [x.state for x in slots(world.db, 1)] == ["settled"] * 3


def test_with_nothing_open_nothing_is_searched(world: World) -> None:
    child = family(world, "father", "mother")
    close_all(world, child)
    world.registry.add(Register())
    turn_on(world, "familysearch")
    world.run()
    assert not requests(world, child) and not world.db.one("SELECT 1 FROM search WHERE person_id = ?", child)


def test_with_one_parent_entered_only_the_other_is_sought(world: World) -> None:
    child = family(world, "father")
    turn_on(world, "familysearch")
    assert sought(world.db, child) == ["mother"]
    world.run()
    assert "Mother of Thomas Hawthorne" in requests(world, child)
    world.record(*certificate())
    world.model.ruling = THIN
    world.run()
    [claim] = proposals.open_claims(world.db, child)
    assert claim["mother_given"] == "Hannah"  # it names the one who is missing
    assert {w.who for w in proposals.wanted(world.db, known(world.db, child))} == {"mother"}


def test_a_record_that_agrees_asks_nothing(world: World) -> None:
    child = family(world, "father", "mother")
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    assert "agrees" in proposals.moot(world.db, claim) and not proposals.open_claims(world.db, child)
    assert not world.db.one("SELECT 1 FROM ruling") and not conflicts.find(world.db, None)
    assert origin(world.db, parents(world.db, child)["father"]) == "you"


def test_a_maiden_name_the_tree_lacks_is_news(world: World) -> None:
    child = family(world, "father", "mother")
    mother = parents(world.db, child)["mother"]["parent_id"]
    with world.db.change("you", "edit", "Edited") as c:
        c.update("person", mother, surname="")
    world.record(*certificate())
    world.run()
    [claim] = proposals.open_claims(world.db, child)
    proposals.approve(world.db, claim["id"])
    assert world.db.value("SELECT surname FROM person WHERE id = ?", mother) == "Pell"
    assert parents(world.db, child)["mother"]["parent_id"] == mother


def test_a_record_that_names_other_parents_is_a_conflict(world: World) -> None:
    child = family(world, "father", "mother")
    world.model.ruling = THIN
    world.record(*certificate(father="Josiah Hawthorne", mother="Ruth Dale"))
    world.run()
    [claim] = proposals.open_claims(world.db, child)
    [clash] = [x for x in conflicts.find(world.db, None) if x.kind == "claims"]
    assert "Nathaniel Hawthorne as the father" in clash.detail
    assert proposals.wanted(world.db, known(world.db, child)) == []  # nobody is sent to look into it
    assert origin(world.db, parents(world.db, child)["father"]) == "you" and not claim["placed"]


def test_a_family_tree_online_does_not_dispute_what_you_entered(world: World) -> None:
    child = family(world, "father", "mother")
    world.record(*certificate(father="Josiah Hawthorne", mother="Ruth Dale"), kind="clue")
    world.run()
    assert world.proposals() and not proposals.open_claims(world.db, child)
    assert not conflicts.find(world.db, None)


def test_what_waits_goes_when_parents_are_entered(world: World) -> None:
    child = family(world)
    turn_on(world, "familysearch")
    world.run()
    assert requests(world, child)[0] == "Parents of Thomas Hawthorne"
    with world.db.tx() as conn:
        for key in ("death|father nathaniel|1870-1890", "sibling|x", "marriage|person thomas|1860-1880",
                    "birth|person thomas|1842-1842"):
            conn.execute("INSERT INTO request (person_id, source, key, title, why, created_at) VALUES (?,?,?,?,?,?)",
                         (child, "familysearch", key, key, "", now()))
        conn.execute("INSERT INTO search (person_id, source, key, description, results, searched_at) VALUES "
                     "(?, 'nara-catalog', 'sibling|x|k', 'd', 1, ?)", (child, now()))
        conn.execute("INSERT INTO lead (person_id, search_id, source, external_id, title, status, sibling) VALUES "
                     "(?, last_insert_rowid(), 'nara-catalog', 'x', 'A notice', 'open', 'x')", (child,))
    for given, role in (("Nathaniel", "father"), ("Hannah", "mother")):
        world.parent(child, world.person(given, "Hawthorne"), role, "confirmed")
    world.agent.tidy()
    left = {r["key"].split("|")[0] for r in world.db.all("SELECT key FROM request WHERE person_id = ?", child)}
    assert "marriage" in left and not left & {"", "sibling", "birth"}  # who they married is not known yet
    assert not world.db.one("SELECT 1 FROM request WHERE key LIKE '%|father%'")
    assert not world.db.one("SELECT 1 FROM lead") and not world.db.one("SELECT 1 FROM search")
    assert world.db.one("SELECT 1 FROM event WHERE message LIKE '%their parents are already in your tree'")
    world.run()
    before = world.db.value("SELECT count(*) FROM event WHERE message LIKE 'Removed%'")
    world.run()
    assert world.db.value("SELECT count(*) FROM event WHERE message LIKE 'Removed%'") == before


def test_the_family_is_not_asked_for_what_is_known(world: World) -> None:
    child = family(world, "father", "mother")
    with world.db.change("you", "edit", "Unknown") as c:
        c.conn.execute("DELETE FROM fact WHERE person_id = ?", (child,))
    asked = asking.choose(world.db, [x for x in world.agent.targets() if x.person_id == child])
    assert asked is None


def test_the_old_way_is_a_setting(world: World) -> None:
    child = family(world, "father", "mother")
    turn_on(world, "familysearch")
    world.settings.save(world.settings.get().model_copy(update={"check_known": True}))
    world.run()
    assert requests(world, child)[0] == "Parents of Thomas Hawthorne"
    world.record(*certificate())
    world.run()
    assert world.db.one("SELECT 1 FROM ruling") and proposals.open_claims(world.db, child, True)
    assert Overrides({"CHECK_KNOWN": "true"}).values == {"check_known": True}


def test_a_known_birth_is_asked_about_only_when_a_record_disputes_it(world: World) -> None:
    child = family(world, "father", "mother")
    world.record(*certificate(born="12 March 1842"))
    world.run()

    def birth() -> questions.Question:
        return next(q for q in questions.of(world.db, child) if q.kind == "birth")

    assert birth().status == "answered" and not birth().looking
    world.record(*certificate(born="12 March 1843"), title="Another certificate")
    world.run()
    q = birth()
    assert q.status == "decide" and q.answers[0].differs == ["Born 12 Mar 1842, Millbrook, Ohio"] and not q.looking


def test_a_brother_of_a_known_father_is_put_to_you(world: World) -> None:
    child = family(world, "father", "mother")
    father = parents(world.db, child)["father"]["parent_id"]
    text = "1880 will\nNathaniel Hawthorne, born 1812 in Ohio, brother of Silas Hawthorne"
    world.record(text, {"record_type": "obituary", "record_date": "1880", "record_place": "Ohio", "people": [
        {"id": "a", "given": "Nathaniel", "surname": "Hawthorne", "sex": "M", "birth_date": "1812",
         "birth_place": "Ohio", "death_date": "1880", "quote": "Nathaniel Hawthorne"},
        {"id": "b", "given": "Silas", "surname": "Hawthorne", "sex": "M", "quote": "Silas Hawthorne"}],
        "relations": [{"a": "a", "type": "sibling_of", "b": "b", "stated": True,
                       "quote": "brother of Silas Hawthorne"}]})
    world.run()
    q = next(q for q in questions.of(world.db, father) if q.kind == "siblings")
    assert [a.text for a in q.answers] == ["Silas Hawthorne"]


def test_the_pages_say_where_a_parent_comes_from(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    pid = inside.app.state.services.db.value("SELECT id FROM person")  # type: ignore[attr-defined]
    for role, given, surname in (("father", "Nathaniel", "Hawthorne"), ("mother", "Hannah", "Pell")):
        inside.post(f"/api/person/{pid}/parent", json={"role": role, "given": given, "surname": surname})
    work(inside)
    assert [(k["origin"], k["settled"]) for k in inside.get(f"/api/person/{pid}").json()["parents"]] == [
        ("you", True)] * 2
    case = inside.get(f"/api/case/{pid}").json()
    assert case["sought"] == [] and len(case["parents"]) == 2
    home = inside.get("/api/home").json()
    assert home["slots"]["settled"] == 2 and home["waiting"]["claims"] == 0
    assert next(c for c in inside.get("/api/cases").json() if c["person_id"] == pid)["settled"]
    assert not any(r["title"].startswith("Parents of Thomas") for r in
                   inside.get(f"/api/leads/{pid}").json()["requests"])

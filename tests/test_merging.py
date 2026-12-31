"""Two entries for one person become one, and can come apart again."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from numbers_client import TestClient

from genealogy_agent import families, merging, proposals, questions
from genealogy_agent.app import create_app
from genealogy_agent.conflicts import find
from genealogy_agent.proposals import DecisionError
from genealogy_agent.tree import maybe_living

TABLES = ("person", "person_name", "fact", "parent_link", "other_parent", "couple", "kin", "question", "photo")


def rows(world: World) -> dict[str, list[dict[str, Any]]]:
    return {t: [dict(r) for r in world.db.all(f"SELECT * FROM {t} ORDER BY id")] for t in TABLES}


def merge(world: World, keep: int, drop: int) -> int:
    with world.db.change("you", "edit", "Merged") as c:
        merging.merge(world.db, c, keep, drop)
    return c.event_id


def two(world: World) -> tuple[int, int, int, int]:
    """Amos Reed twice: once with a father, once with a wife, a child and another year of birth."""
    keep = world.person("Amos", "Reed", "M", "1870", "Millbrook, Ohio", root=True)
    drop = world.person("Amos T.", "Reed", "", "1871", "Millbrook, Ohio", death="1931")
    father, child = world.person("Daniel", "Reed", "M", "1840"), world.person("Floyd", "Reed", "M", "1900")
    world.parent(keep, father, "father")
    world.parent(child, drop, "father")
    return keep, drop, father, child


def test_everything_known_of_both_is_kept_and_it_can_be_undone(world: World) -> None:
    keep, drop, father, child = two(world)
    wife = world.person("Ada", "Moss", "F", "1875")
    with world.db.change("you", "edit", "More") as c:
        c.insert("couple", a_id=keep, b_id=wife, date="1895")
        c.insert("couple", a_id=drop, b_id=wife, date="1896", place="Ohio")
        c.insert("person_name", person_id=drop, given="Famous", surname="Reed", kind="nickname")
        c.insert("fact", person_id=drop, type="birth", date="1870", place="Millbrook, Ohio", status="confirmed")
        c.update("person", drop, living="no", notes="Had a mill")
    before = rows(world)
    event = merge(world, keep, drop)
    assert world.db.one("SELECT 1 FROM person WHERE id = ?", drop) is None
    births = [f["date"] for f in world.db.all("SELECT date FROM fact WHERE person_id = ? AND type = 'birth'", keep)]
    assert births == ["1870", "1871"]  # the one said twice is there once, and the other is left for you to settle
    assert any(x.fact == "birth" for x in find(world.db, None))
    amos = world.db.need("SELECT * FROM person WHERE id = ?", keep)
    assert (amos["living"], amos["notes"], amos["given"]) == ("no", "Had a mill", "Amos")
    assert {n["given"] for n in world.db.all("SELECT * FROM person_name WHERE person_id = ?", keep)} == {
        "Amos T.", "Famous"}
    [pair] = world.db.all("SELECT * FROM couple WHERE ? IN (a_id, b_id)", keep)
    assert (pair["date"], pair["place"], pair["note"]) == ("1895", "Ohio", "The other entry said 1896.")
    assert {(k["child_id"], k["parent_id"]) for k in world.db.all("SELECT * FROM parent_link")} == {
        (keep, father), (child, keep)}
    world.db.undo(event)
    assert rows(world) == before


def test_a_tree_that_began_with_the_one_who_goes_begins_with_the_other(world: World) -> None:
    keep, drop, *_ = two(world)
    merge(world, drop, keep)
    assert world.db.value("SELECT root_id FROM tree") == drop


def test_what_cannot_be_one_person_says_why(world: World) -> None:
    keep, drop, father, child = two(world)
    other = world.person("Silas", "Reed", "M")
    for a, b, why in ((keep, keep, "someone else"), (keep, father, "ancestor"), (child, drop, "ancestor"),
                      (keep, world.person("Amy", "Reed", "F"), "male")):
        assert why in merging.problem(world.db, a, b)
    world.parent(drop, other, "father")
    assert "different father" in merging.problem(world.db, keep, drop)
    with pytest.raises(DecisionError, match="merge them first"):
        merge(world, keep, drop)
    merge(world, father, other)  # from the top down
    merge(world, keep, drop)
    assert world.db.value("SELECT count(*) FROM parent_link WHERE child_id = ?", keep) == 1


def test_answers_and_decisions_come_along(world: World) -> None:
    keep = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    proposals.approve(world.db, claim["id"])
    twin = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio")
    questions.close(world.db, keep, "siblings", "None known")
    merge(world, twin, keep)
    assert world.proposals("approved")[0]["child_id"] == twin
    assert world.db.value("SELECT count(*) FROM parent_link WHERE child_id = ? AND strength != ''", twin) == 2
    assert world.db.value("SELECT person_id FROM question") == twin
    world.run()
    assert not world.proposals()  # nothing is asked again


def test_a_suggested_parent_is_decided_first(world: World) -> None:
    keep = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    twin = world.person("Thomas", "Hawthorne", "M", "1842")
    world.record(*certificate())
    world.run()
    assert "suggests a father" in merging.problem(world.db, twin, keep)


def test_likely_twins_are_offered_until_you_say_they_are_two(world: World) -> None:
    keep, drop, *_ = two(world)
    world.person("Amos", "Reed", "M")  # no years, so it could be anyone
    world.person("Amos", "Reed", "M", "1925")
    assert merging.alike(world.db) == [(keep, drop)]
    with world.db.change("you", "conflict", "Apart") as c:
        merging.tell_apart(world.db, c, drop, keep)
    assert merging.alike(world.db) == []
    world.db.undo(c.event_id)
    assert merging.alike(world.db) == [(keep, drop)]


# More than one set of parents -------------------------------------------------------------


def adopted(world: World) -> tuple[int, int, int, int]:
    child, birth = world.person("Oren", "Tallis", "M", "1880", root=True), world.person("Amos", "Tallis", "M")
    hugh, clara = world.person("Hugh", "Marsh", "M"), world.person("Clara", "Moss", "F")
    world.parent(child, birth, "father")
    with world.db.change("you", "edit", "Adopted") as c:
        c.insert("couple", a_id=hugh, b_id=clara)
        families.add(world.db, c, child, hugh, "father", "adoptive")
        families.add(world.db, c, child, clara, "mother", "adoptive")
    return child, birth, hugh, clara


def test_the_other_line_can_be_researched_and_back(world: World) -> None:
    child, birth, hugh, clara = adopted(world)
    before = rows(world)
    with world.db.change("you", "edit", "Swap") as c:
        families.follow(world.db, c, families.others(world.db, child)[0]["id"])
    links = {k["parent_id"]: k["kind"] for k in world.db.all("SELECT * FROM parent_link")}
    assert links == {hugh: "adoptive", clara: "adoptive"}  # both, though only one was chosen
    assert [(k["parent_id"], k["kind"]) for k in families.others(world.db, child)] == [(birth, "")]
    world.db.undo(c.event_id)
    assert rows(world) == before


def test_nobody_is_a_parent_twice_or_their_own_ancestor(world: World) -> None:
    child, birth, hugh, _ = adopted(world)
    with world.db.change("you", "edit", "Wrong") as c:
        for who, parent, why in ((child, birth, "already"), (child, hugh, "already"), (child, child, "own parent"),
                                 (birth, child, "ancestor")):
            with pytest.raises(DecisionError, match=why):
                families.add(world.db, c, who, parent, "father", "step")


def test_parents_beside_are_not_suggested_for_a_gap_in_the_line(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    world.parent(child, world.person("Hugh", "Marsh", "M"), "father")  # and no adoptive mother is known
    with world.db.change("you", "edit", "By birth") as c:
        mother = world.person("Hannah", "Pell", "F")
        families.add(world.db, c, child, world.person("Nathaniel", "Hawthorne", "M"), "father", "")
        families.add(world.db, c, child, mother, "mother", "")
    world.record(*certificate())
    world.run()
    assert not proposals.open_claims(world.db, child)
    assert world.db.value("SELECT count(*) FROM parent_link WHERE child_id = ?", child) == 1
    assert not maybe_living(world.db, mother)  # her child was born in 1842


def test_a_record_of_the_parents_beside_is_no_conflict(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    for given, role, sex in (("Hugh", "father", "M"), ("Clara", "mother", "F")):
        world.parent(child, world.person(given, "Marsh", sex), role)
    with world.db.change("you", "edit", "By birth") as c:
        for given, surname, role in (("Nathaniel", "Hawthorne", "father"), ("Hannah", "Pell", "mother")):
            families.add(world.db, c, child, world.person(given, surname), role, "")
    world.record(*certificate())
    world.run()
    assert not proposals.open_claims(world.db, child) and not any(x.kind == "claims" for x in find(world.db, None))


# The pages ----------------------------------------------------------------------------------


@pytest.fixture
def app(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False,
                                   hosts=["testserver"]), headers={"X-Genealogy": "1"})
    assert client.post("/api/setup", json={"password": "long enough"}).status_code == 200
    return client


def person(app: TestClient, given: str, surname: str = "Reed", sex: str = "M", **more: str) -> int:
    answer = app.post("/api/trees", json={"person": {"given": given, "surname": surname, "sex": sex, **more}})
    return int(answer.json()["person_id"])


def test_the_pages_offer_a_merge_and_carry_it_out(app: TestClient) -> None:
    keep, drop = person(app, "Amos", birth_date="1870"), person(app, "Amos", birth_date="1872")
    [pair] = app.get("/api/people/twins").json()
    assert (pair["a"]["id"], pair["b"]["id"], pair["problem"]) == (keep, drop, "")
    done = app.post(f"/api/person/{keep}/merge", json={"person_id": drop})
    assert done.status_code == 200 and done.json()["conflicts"] == 1
    assert app.get("/api/people/twins").json() == []
    assert app.post(f"/api/person/{keep}/merge", json={"person_id": keep}).status_code == 422


def test_other_parents_on_the_pages(app: TestClient) -> None:
    child = person(app, "Oren", birth_date="1880")
    made = app.post(f"/api/person/{child}/other-parent", json={
        "role": "mother", "kind": "step", "person": {"given": "Clara", "surname": "Moss"}})
    assert made.status_code == 200, made.text
    shown = app.get(f"/api/person/{child}").json()
    [k] = shown["other_parents"]
    assert (k["word"], k["name"]) == ("stepmother", "Clara Moss")
    clara = app.get(f"/api/person/{made.json()['person_id']}").json()
    assert clara["sex"] == "F" and clara["other_children"][0]["name"] == "Oren Reed"
    tree = app.get(f"/api/tree/{shown['trees'][0]['id']}").json()
    assert len(tree["people"]) == 2 and tree["kin"][0]["type"] == "step_parent_of"
    assert app.post(f"/api/other-parent/{k['id']}/follow").status_code == 200
    [link] = app.get(f"/api/person/{child}").json()["parents"]
    assert link["word"] == "stepmother"
    assert app.patch(f"/api/link/{link['id']}", json={"kind": ""}).status_code == 200
    assert app.get(f"/api/person/{child}").json()["parents"][0]["word"] == "mother"

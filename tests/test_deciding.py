"""Deciding on one parent, putting off, saying what is wrong, and how much waits at once."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate
from test_agent import names, thomas
from test_app import client, inside, start, work  # noqa: F401

from genealogy_agent import private, proposals, questions
from genealogy_agent.tree import parents
from genealogy_agent.waiting import Waiting


def suggested(world: World) -> tuple[int, int]:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    return child, claim["id"]


def links(world: World, child: int) -> dict[str, str]:
    return {role: x["status"] for role, x in parents(world.db, child).items()}


@pytest.mark.parametrize(("role", "other"), [("father", "mother"), ("mother", "father")])
def test_one_parent_can_be_approved_and_the_other_rejected(world: World, role: str, other: str) -> None:
    child, claim = suggested(world)
    proposals.approve(world.db, proposals.about(world.db, claim, role))
    assert links(world, child) == {role: "confirmed", other: "provisional"}
    [left] = world.proposals()
    proposals.deny(world.db, left["id"], "", "relationship")
    assert links(world, child) == {role: "confirmed"} and len(names(world)) == 2
    world.run()
    assert not world.proposals()  # the record both came from does not raise it again
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'deny'"))
    assert links(world, child) == {role: "confirmed", other: "provisional"}


def test_taking_a_claim_apart_keeps_what_the_agent_answered(world: World) -> None:
    _, claim = suggested(world)
    asked = len(world.model.prompts)
    halves = proposals.split(world.db, claim)
    world.run()
    assert len(world.model.prompts) == asked
    assert [(proposals.named(p), p["strength"], p["placed"]) for p in world.proposals()] == [
        ("Nathaniel Hawthorne", "probable", 1), ("Hannah Pell", "probable", 1)]
    assert halves["father"] == claim != halves["mother"]


def test_later_records_go_to_each_parent(world: World) -> None:
    child, claim = suggested(world)
    halves = proposals.split(world.db, claim)
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    counts = [world.db.value("SELECT count(*) FROM evidence WHERE proposal_id = ?", x) for x in halves.values()]
    assert counts == [2, 2] and [p["strength"] for p in world.proposals()] == ["proven", "proven"]
    proposals.deny(world.db, halves["mother"])
    text, reading = certificate(kind="birth", made="13 March 1842")
    world.record(text, reading)
    world.run()
    father, mother = world.proposals()
    assert proposals.named(father) == "Nathaniel Hawthorne" and proposals.named(mother) == "Hannah Pell"
    assert "rejected" in mother["note"] and not mother["placed"] and links(world, child) == {"father": "provisional"}


def test_not_sure_leaves_it_out_until_another_record_speaks(world: World) -> None:
    _, claim = suggested(world)
    waiting = lambda: len(Waiting(world.db, world.agent.review).claims(None))  # noqa: E731
    assert waiting() == 1
    proposals.put_off(world.db, claim)
    world.run()
    assert waiting() == 0 and len(world.proposals()) == 1
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    assert waiting() == 1


@pytest.mark.parametrize(("code", "used"), [("person", False), ("", False), ("relationship", True)])
def test_the_right_person_with_the_wrong_parents_is_still_heard_on_other_things(
        world: World, code: str, used: bool) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", root=True)
    world.record(*certificate())
    world.run()
    proposals.deny(world.db, world.proposals()[0]["id"], "", code)
    world.run()
    found = {q.kind: q for q in questions.of(world.db, child)}
    assert bool(found["death"].answers) is used


def test_a_misread_record_is_read_again_and_holds_nothing_against_the_parents(world: World) -> None:
    thomas(world)
    text, reading = certificate(father="Nathan Hawthorne")
    wrong = [dict(p) for p in reading["people"]]
    wrong[1]["given"] = "Jonathan"
    world.record(text, {**reading, "people": wrong})
    world.run()
    [claim] = world.proposals()
    proposals.misread(world.db, claim["id"], "The father is Nathan")
    assert not world.proposals() and names(world) == {"Thomas Hawthorne"}
    world.model.readings.append({"transcription": text, **reading})
    world.run()
    [again] = world.proposals()
    assert again["father_given"] == "Nathan" and again["note"] == "" and again["placed"]


def test_nobody_new_is_researched_while_enough_waits(world: World) -> None:
    child, claim = suggested(world)
    father = parents(world.db, child)["father"]["parent_id"]
    assert father in world.agent._order([child, father], [])
    world.settings.update({"most_suggestions": 1})
    assert world.agent._order([child, father], []) == [child]
    assert "wait for you" in world.agent.blockers["suggestions"]
    proposals.put_off(world.db, claim)
    assert father in world.agent._order([child, father], []) and "suggestions" not in world.agent.blockers


@pytest.mark.parametrize(("text", "found"), [
    ("Reed_Ada_birth", "Ada Reed"), ("Born to them a daughter, Ada Jane Reed", "Ada Reed"),
    ("Ada, wife of John Pike", ""),
    ("Ada was there and so, much later that day, came old Mr Reed", ""), ("Amos Reed, died 1870", "")])
def test_someone_who_may_be_living_is_noticed(world: World, text: str, found: str) -> None:
    world.person("Ada", "Reed", "F", "1980")
    world.person("Amos", "Reed", "M", "1800", death="1870")
    assert private.named(world.db, text) == found


def test_what_you_add_is_kept_from_hosted_models_by_itself(inside: Any) -> None:  # noqa: F811
    start(inside)
    s = inside.app.state.services
    with s.db.change("you", "edit", "Added") as c:
        c.insert("person", given="Ada", surname="Reed", sex="F", status="confirmed", origin="you", created_at="")
    r = inside.post("/api/artifacts", files=[
        ("files", ("letter.txt", b"Dear Ada Reed, the parish of Harlow", "text/plain")),
        ("files", ("old.txt", b"The parish of Harlow in 1820", "text/plain"))]).json()
    marked = [s.db.value("SELECT mentions_living FROM artifact WHERE id = ?", x) for x in r["added"]]
    assert marked == [1, 0]
    assert inside.post(f"/api/artifact/{r['assetIds'][0]}/private", json={"private": False}).status_code == 200
    assert s.db.value("SELECT mentions_living FROM artifact WHERE id = ?", r["added"][0]) == 0


def test_the_screens_decide_on_one_parent(inside: Any) -> None:  # noqa: F811
    tid = start(inside)
    s = inside.app.state.services
    text, reading = certificate()
    assert inside.post("/api/artifacts/typed", json={"title": "Record", "source": "Family", "reading": {
        **reading, "transcription": text}}).status_code == 200
    work(inside)
    pid = s.db.value("SELECT id FROM proposal")
    assert inside.post(f"/api/proposal/{pid}/deny", json={"code": "reading"}).status_code == 422  # no model may read it
    assert inside.post(f"/api/proposal/{pid}/approve", json={"only": "mother"}).status_code == 200
    [left] = s.db.all("SELECT * FROM proposal WHERE status = 'pending'")
    assert inside.post(f"/api/proposal/{left['id']}/later").status_code == 200
    assert not [x for x in inside.get("/api/review").json()["items"] if x["kind"] == "parents"]
    assert inside.post(f"/api/proposal/{left['id']}/deny", json={"only": "father", "code": "person"}).status_code == 200
    links = inside.get(f"/api/tree/{tid}").json()["links"]
    assert [(k["role"], k["status"]) for k in links] == [("mother", "confirmed")]

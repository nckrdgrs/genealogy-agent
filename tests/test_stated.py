"""What the user says of a life in general is a fact like any other, and decides what is looked for."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import World
from fastapi.testclient import TestClient

from genealogy_agent import fitting, questions, stated, strategy
from genealogy_agent.app import create_app
from genealogy_agent.connectors.assisted import FamilySearch, FindAGrave, PassengerLists
from genealogy_agent.connectors.open_sources import Newspapers
from genealogy_agent.court import RECORDS, Wanted
from genealogy_agent.db import now
from genealogy_agent.matching import _others
from genealogy_agent.tree import add_couple, known


def say(world: World, pid: int, *kinds: str) -> None:
    with world.db.change("you", "edit", "Edited") as c:
        for kind in kinds:
            c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you")


@pytest.mark.parametrize(("kind", "record"), [(x.type, r) for x in stated.ALL for r in x.rules_out])
def test_a_record_of_what_never_happened_cannot_exist(world: World, kind: str, record: str) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    before = known(world.db, pid)
    assert fitting.span(record, before, None, None) is not None
    basis = strategy.basis(world.db, before)
    say(world, pid, kind)
    after = known(world.db, pid)
    assert after.stated == {kind} and fitting.span(record, after, None, None) is None
    want = Wanted(record, "person", "Thomas", "Hawthorne", None, None, "", "")
    assert fitting.possible(world.db, before, want) and not fitting.possible(world.db, after, want)
    assert basis != strategy.basis(world.db, after)


def test_sources_with_nothing_left_to_hold_are_not_searched(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    say(world, pid, "never married", "no grave", "never moved abroad", "no obituary")
    person = known(world.db, pid)
    assert not fitting.fits(FindAGrave(), person) and not fitting.fits(PassengerLists(), person)
    assert fitting.fits(FamilySearch(), person)  # it still has the censuses
    assert not any("obituar" in q.description.lower() or "marriage" in q.description.lower()
                   for q in Newspapers().plan(person))


def test_never_married_ends_the_question_and_its_searches_until_taken_back(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    kinds = lambda: {q.kind for q in questions.of(world.db, pid) if q.status == "open"}  # noqa: E731
    assert {"marriage", "siblings"} <= kinds()
    say(world, pid, "never married", "no brothers or sisters")
    assert not {"marriage", "siblings"} & kinds()
    with world.db.change("you", "edit", "Took it back") as c:
        c.delete("fact", world.db.value("SELECT id FROM fact WHERE type = 'never married'"))
    assert "marriage" in kinds() and "siblings" not in kinds()


def test_a_prepared_search_goes_once_it_is_ruled_out(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    with world.db.tx() as conn:
        for record in ("marriage", "death"):
            conn.execute("INSERT INTO request (person_id, source, key, title, why, created_at) VALUES (?,?,?,?,?,?)",
                         (pid, "familysearch", f"{record}|person thomas|1860-1910", record, "", now()))
    fitting.tidy(world.db, world.registry)
    assert world.db.value("SELECT count(*) FROM request") == 2
    say(world, pid, "never married")
    fitting.tidy(world.db, world.registry)
    assert [r["title"] for r in world.db.all("SELECT title FROM request")] == ["death"]
    assert world.db.one("SELECT 1 FROM event WHERE message LIKE '%Never married%'")


def ask(world: World, pid: int, kind: str) -> questions.Question | None:
    return next((q for q in questions.of(world.db, pid) if q.kind == kind), None)


def thomas(world: World, *kinds: str) -> int:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    say(world, pid, *kinds)
    return pid


def put(world: World, pid: int, kind: str, **more: str) -> None:
    with world.db.change("you", "edit", "Edited") as c:
        c.insert("fact", person_id=pid, type=kind, status="confirmed", **more)


def wed(world: World, pid: int, given: str, date: str = "") -> int:
    other = world.person(given, "Vane", "F")
    with world.db.change("you", "edit", "Married") as c:
        add_couple(world.db, c, pid, other, date)
    return other


def test_every_choice_is_kept_once_and_changes_something() -> None:
    assert len(stated.KINDS) == len(stated.ALL)
    # These act on the questions asked about everyone.
    basic = {"married", "had brothers or sisters", "all children known", "all brothers and sisters known",
             "no children", "no brothers or sisters", "remarried", "more brothers or sisters"}
    for c in stated.ALL:
        assert c.effect and (c.rules_out or c.asks or c.type in basic), c.type
        assert set(c.rules_out) <= set(RECORDS) and set(c.asks) <= set(questions.MORE)
        assert not set(c.rules_out) & set(c.asks)


@pytest.mark.parametrize("kind", [c.type for c in stated.ALL if c.asks])
def test_a_choice_opens_its_questions_and_names_records_to_find(world: World, kind: str) -> None:
    pid = thomas(world)
    more = lambda: {q.kind for q in questions.of(world.db, pid)} - set(questions.KINDS)  # noqa: E731
    assert not more()
    wed(world, pid, "Ellen", "1870")
    say(world, pid, kind)
    assert more() == set(stated.KINDS[kind].asks)
    for asked in stated.KINDS[kind].asks:
        q = ask(world, pid, asked)
        assert q and q.status == "open" and q.looking and "Thomas Hawthorne" in q.title
    assert set(world.agent._asked()[pid])


def test_someone_living_is_not_asked_for_a_grave_or_a_will(world: World) -> None:
    pid = world.person("Avery", "Hawthorne", "M", "1990", root=True)
    say(world, pid, "buried", "left a will", "had an obituary", "served")
    assert not {q.kind for q in questions.of(world.db, pid)} & set(questions.AFTER_DEATH)
    assert ask(world, pid, "military")


@pytest.mark.parametrize(("kind", "topic", "fact"), [
    ("served", "military", {"value": "5th Ohio Infantry"}), ("divorced", "divorce", {"date": "1880"}),
    ("moved abroad", "immigration", {"date": "1865"}), ("became a citizen", "naturalization", {"date": "1870"}),
    ("baptized as a baby", "baptism", {"date": "May 1842"}), ("buried", "burial", {"place": "Millbrook, Ohio"})])
def test_a_fact_answers_the_question(world: World, kind: str, topic: str, fact: dict[str, str]) -> None:
    pid = thomas(world, kind)
    assert ask(world, pid, topic).status == "open"
    put(world, pid, topic, **fact)
    q = ask(world, pid, topic)
    assert q.status == "answered" and not q.looking


def test_remarried_wants_two_and_widowed_wants_a_death(world: World) -> None:
    pid = thomas(world, "widowed and remarried")
    ellen = wed(world, pid, "Ellen", "1870")
    q = ask(world, pid, "marriage")
    assert q.status == "open" and q.title.startswith("Who else did") and q.looking[0].record == "marriage"
    with world.db.change("you", "edit", "Died") as c:
        c.update("person", ellen, living="no")
    lost = ask(world, pid, "widowed").looking
    assert [(w.record, w.who, w.given, w.low, w.high) for w in lost] == [("death", "associate", "Ellen", 1870, 1910)]
    put(world, ellen, "death", date="1880")
    assert ask(world, pid, "widowed").known == ["Ellen Vane died 1880"]
    assert ask(world, pid, "widowed").status == "answered"
    wed(world, pid, "Ada", "1885")
    assert ask(world, pid, "marriage").status == "answered"


CENSUS = {"record_type": "census", "record_date": "1880", "record_place": "Millbrook, Ohio", "people": [
    {"id": "1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "38", "quote": "Hawthorne, Thomas"},
    {"id": "2", "given": "Clara", "surname": "", "sex": "F", "age": "7", "quote": "Clara, dau"}],
    "relations": [{"a": "1", "type": "parent_of", "b": "2", "stated": True, "quote": "Clara, dau"}]}


def test_children_are_found_in_records_until_all_are_known(world: World) -> None:
    pid = thomas(world, "had children")
    world.record("1880 census, Millbrook\nHawthorne, Thomas, 38\nClara, dau, 7", CENSUS, title="Census")
    world.run()
    q = ask(world, pid, "children")
    assert q.status == "decide" and q.answers[0].findings[0].relation == "child_of"
    assert q.answers[0].findings[0].name == ("Clara", "Hawthorne")
    with world.db.change("you", "edit", "Edited") as c:
        c.update("fact", world.db.value("SELECT id FROM fact WHERE type = 'had children'"), type="all children known")
    world.run()
    assert ask(world, pid, "children") is None
    against = world.db.value("SELECT against FROM sighting WHERE person_id = ? ORDER BY id DESC", pid)
    assert "Clara" in against and "all their children" in against


def test_all_brothers_and_sisters_known_counts_against_another(world: World) -> None:
    pid = thomas(world, "all brothers and sisters known")
    father = world.person("Nathaniel", "Hawthorne", "M")
    ruth = world.person("Ruth", "Hawthorne", "F")
    for child in (pid, ruth):
        world.parent(child, father, "father")
    assert known(world.db, pid).siblings == [("Ruth", "Hawthorne")]
    assert ask(world, pid, "siblings").status == "answered"
    assert _others([{"given": "Ruth", "surname": "Moss"}, {"given": "Enoch", "surname": ""}],
                   known(world.db, pid).siblings) == "Enoch"


def test_the_paper_itself_is_wanted_even_when_the_service_is_known(world: World) -> None:
    pid = thomas(world, "served, with a pension")
    put(world, pid, "military", date="1863")
    q = ask(world, pid, "military")
    assert q.status == "open" and q.known == ["Served 1863"] and "pension file" in q.title
    doc = world.record("PENSION\nThomas Hawthorne of Millbrook, Ohio", {
        "record_type": "military", "record_date": "1890", "record_place": "Millbrook, Ohio", "relations": [],
        "people": [{"id": "1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "quote": "Thomas Hawthorne"}]},
        title="Pension file")
    world.run()
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET checked = 1 WHERE artifact_id = ?", (doc,))
    assert ask(world, pid, "military").status == "answered"


def test_a_late_baptism_says_nothing_of_the_birth(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", root=True)
    put(world, pid, "baptism", date="1870")
    assert known(world.db, pid).birth == (1870, 1870)
    say(world, pid, "baptized when older")
    assert known(world.db, pid).birth == (None, None)


def test_a_grave_without_a_stone_is_not_sought_among_gravestones(world: World) -> None:
    pid = thomas(world, "unmarked grave")
    person = known(world.db, pid)
    assert not fitting.fits(FindAGrave(), person) and fitting.fits(FamilySearch(), person, ("burial",))


def test_a_choice_leads_to_a_prepared_search(world: World) -> None:
    pid = thomas(world)
    world.registry.connectors["ancestry"].enabled_by_default = True
    world.settings.update({"open_requests": 10})

    def run() -> set[str]:
        for _ in range(4):
            world.run()
            with world.db.tx() as conn:
                conn.execute("UPDATE request SET status = 'nothing' WHERE status = 'open'")
        return {r["key"].split("|")[0] for r in world.db.all("SELECT key FROM request")}

    assert run() == {""}  # one general search covers what is asked of everyone
    say(world, pid, "divorced", "served", "left a will")
    assert run() == {"", "divorce", "military", "probate", "marriage"}


# Through the app ------------------------------------------------------------------------------


@pytest.fixture
def app(tmp_path: Path) -> Iterator[TestClient]:
    made = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False, hosts=["testserver"])
    with TestClient(made, headers={"x-genealogy": "1"}) as c:
        assert c.post("/api/setup", json={"password": "correct horse"}).status_code == 200
        yield c


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def begin(app: TestClient) -> int:
    person = {"given": "Robert", "surname": "Hawthorne", "sex": "M", "birth_date": "1900", "living": "no"}
    return ok(app.post("/api/trees", json={"person": person}))["person_id"]


def page(app: TestClient, pid: int) -> Any:
    return ok(app.get(f"/api/person/{pid}"))


def held(app: TestClient, pid: int) -> set[str]:
    return {x["held"] for x in page(app, pid)["stated"] if x["held"]}


def test_never_married_is_saved_from_the_profile_and_undone(app: TestClient) -> None:
    pid = begin(app)
    ok(app.patch(f"/api/person/{pid}", json={"stated": {"never married": True, "never served": True}}))
    assert held(app, pid) == {"never married", "never served"}
    ok(app.patch(f"/api/person/{pid}", json={"stated": {"never married": True}}))  # saying it twice changes nothing
    assert [f["type"] for f in page(app, pid)["facts"]].count("never married") == 1
    ok(app.patch(f"/api/person/{pid}", json={"stated": {"never served": False}}))
    assert held(app, pid) == {"never married"}
    assert app.patch(f"/api/person/{pid}", json={"stated": {"never smiled": True}}).status_code == 422
    text = app.get("/api/export").text
    assert "TYPE never married" in text
    again = ok(app.post("/api/trees/import", files={"file": ("a.ged", text.encode())}))
    assert "never married" in held(app, again["first"][0]["id"])


def test_a_marriage_beside_never_married_is_a_conflict_not_a_refusal(app: TestClient) -> None:
    pid = begin(app)
    ok(app.patch(f"/api/person/{pid}", json={"stated": {"never married": True}}))
    assert app.post(f"/api/person/{pid}/marriage", json={}).status_code == 422
    ok(app.post(f"/api/person/{pid}/marriage", json={
        "person": {"given": "Ellen", "surname": "Moss", "sex": "F"}, "date": "3 Jun 1925", "place": "Dayton, Ohio"}))
    shown = page(app, pid)
    wife = shown["spouses"][0]
    assert (wife["name"], wife["date"], wife["place"]) == ("Ellen Moss", "3 Jun 1925", "Dayton, Ohio")
    assert any("Never married" in c["title"] for c in shown["conflicts"])
    ok(app.patch(f"/api/couple/{wife['couple']}", json={"date": "1926", "place": ""}))
    assert page(app, pid)["spouses"][0]["date"] == "1926"
    ok(app.delete(f"/api/couple/{wife['couple']}"))
    shown = page(app, pid)
    assert not shown["spouses"] and not shown["conflicts"]


def test_facts_and_names_are_added_changed_and_removed(app: TestClient) -> None:
    pid = begin(app)
    ok(app.post(f"/api/person/{pid}/facts", json={"type": "occupation", "date": "1930", "value": "Miller"}))
    job = next(f for f in page(app, pid)["facts"] if f["type"] == "occupation")
    ok(app.patch(f"/api/fact/{job['id']}", json={"date": "1931", "value": "Baker", "source": "A letter"}))
    job = next(f for f in page(app, pid)["facts"] if f["type"] == "occupation")
    assert (job["date"], job["value"], job["source"]) == ("1931", "Baker", "A letter")
    assert app.patch(f"/api/fact/{job['id']}", json={"date": "long ago"}).status_code == 422
    ok(app.delete(f"/api/fact/{job['id']}"))
    assert "occupation" not in {f["type"] for f in page(app, pid)["facts"]}
    ok(app.post(f"/api/person/{pid}/names", json={"given": "Bob", "surname": "Hawthorne", "kind": "nickname"}))
    name = page(app, pid)["names"][0]
    assert (name["given"], name["kind"]) == ("Bob", "nickname")
    ok(app.delete(f"/api/name/{name['id']}"))
    assert not page(app, pid)["names"]


def test_one_choice_takes_the_place_of_another(app: TestClient) -> None:
    pid = begin(app)
    save = lambda **v: app.patch(f"/api/person/{pid}", json={"stated": v["to"]})  # noqa: E731
    ok(save(to={"married": True, "served": True}))
    ok(save(to={"divorced and remarried": True}))
    assert held(app, pid) == {"divorced and remarried", "served"}
    ok(save(to={"divorced and remarried": False}))
    assert held(app, pid) == {"served"}
    assert save(to={"married": True, "widowed": True}).status_code == 422


def test_a_partner_is_no_conflict_until_there_is_a_wedding(app: TestClient) -> None:
    pid = begin(app)
    ok(app.patch(f"/api/person/{pid}", json={"stated": {"partner, never married": True}}))
    ok(app.post(f"/api/person/{pid}/marriage", json={"person": {"given": "Ellen", "surname": "Moss", "sex": "F"}}))
    shown = page(app, pid)
    assert not shown["conflicts"]
    ok(app.patch(f"/api/couple/{shown['spouses'][0]['couple']}", json={"date": "1926", "place": ""}))
    shown = page(app, pid)
    assert len(shown["conflicts"]) == 1
    marriage = next(t for t in shown["stated"] if t["id"] == "marriage")
    assert marriage["have"] == "Ellen Moss"
    assert {c["type"] for c in marriage["choices"] if c["against"]} == {"never married", "partner, never married"}


def test_a_divorce_in_a_file_is_kept(app: TestClient) -> None:
    text = ("0 HEAD\n0 @I1@ INDI\n1 NAME Amos /Vane/\n1 EVEN\n2 TYPE Remarried\n0 @I2@ INDI\n1 NAME Ellen /Moss/\n"
            "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 DIV\n2 DATE 4 MAY 1931\n0 TRLR\n")
    amos = ok(app.post("/api/trees/import", files={"file": ("a.ged", text.encode())}))["first"][0]["id"]
    assert held(app, amos) == {"remarried"}
    assert [f["date"] for f in page(app, amos)["facts"] if f["type"] == "divorce"] == ["4 MAY 1931"]

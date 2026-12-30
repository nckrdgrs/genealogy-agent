"""What the user says never happened is a fact like any other, and nothing is looked for that it rules out."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import World
from fastapi.testclient import TestClient

from genealogy_agent import fitting, never, questions, strategy
from genealogy_agent.app import create_app
from genealogy_agent.connectors.assisted import FamilySearch, FindAGrave, PassengerLists
from genealogy_agent.connectors.open_sources import Newspapers
from genealogy_agent.court import Wanted
from genealogy_agent.db import now
from genealogy_agent.tree import known


def say(world: World, pid: int, *kinds: str) -> None:
    with world.db.change("you", "edit", "Edited") as c:
        for kind in kinds:
            c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you")


@pytest.mark.parametrize(("kind", "record"), [(x.type, r) for x in never.ALL for r in x.records])
def test_a_record_of_what_never_happened_cannot_exist(world: World, kind: str, record: str) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    before = known(world.db, pid)
    assert fitting.span(record, before, None, None) is not None
    basis = strategy.basis(world.db, before)
    say(world, pid, kind)
    after = known(world.db, pid)
    assert after.never == {kind} and fitting.span(record, after, None, None) is None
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
    return {x["type"] for x in page(app, pid)["never"] if x["held"]}


def test_never_married_is_saved_from_the_profile_and_undone(app: TestClient) -> None:
    pid = begin(app)
    ok(app.patch(f"/api/person/{pid}", json={"never": {"never married": True, "never served": True}}))
    assert held(app, pid) == {"never married", "never served"}
    ok(app.patch(f"/api/person/{pid}", json={"never": {"never married": True}}))  # saying it twice changes nothing
    assert [f["type"] for f in page(app, pid)["facts"]].count("never married") == 1
    ok(app.patch(f"/api/person/{pid}", json={"never": {"never served": False}}))
    assert held(app, pid) == {"never married"}
    assert app.patch(f"/api/person/{pid}", json={"never": {"never smiled": True}}).status_code == 422
    text = app.get("/api/export").text
    assert "TYPE never married" in text
    again = ok(app.post("/api/trees/import", files={"file": ("a.ged", text.encode())}))
    assert "never married" in held(app, again["first"][0]["id"])


def test_a_marriage_beside_never_married_is_a_conflict_not_a_refusal(app: TestClient) -> None:
    pid = begin(app)
    ok(app.patch(f"/api/person/{pid}", json={"never": {"never married": True}}))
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

"""Conflicts to settle, and deductions to accept or reject."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from fastapi.testclient import TestClient

from genealogy_agent import advice, conflicts, deductions, proposals, tree
from genealogy_agent.app import create_app
from genealogy_agent.conflicts import dates_differ, places_differ
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.migrations import MIGRATIONS


@pytest.fixture
def app(tmp_path: Path) -> Iterator[TestClient]:
    made = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False, hosts=["testserver"])
    with TestClient(made, headers={"x-genealogy": "1"}) as c:
        assert c.post("/api/setup", json={"password": "correct horse"}).status_code == 200
        yield c


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def start(app: TestClient, **more: str) -> int:
    person = {"given": "Robert", "surname": "Hawthorne", "sex": "M", **more}
    return ok(app.post("/api/trees", json={"person": person}))["person_id"]


def join(app: TestClient, given: str, sex: str, kind: str, other: int, **more: str) -> int:
    body = {"person": {"given": given, "surname": "Hawthorne", "sex": sex, **more},
            "relations": [{"type": kind, "person_id": other}]}
    return ok(app.post("/api/people", json=body))["person_id"]


def fact(app: TestClient, person: int, kind: str, date: str = "", place: str = "") -> int:
    return ok(app.post(f"/api/person/{person}/facts", json={"type": kind, "date": date, "place": place}))["id"]


def found(app: TestClient) -> list[dict[str, Any]]:
    return ok(app.get("/api/conflicts"))["conflicts"]


def settle(app: TestClient, conflict: dict[str, Any], action: str, side: dict[str, Any] | None = None,
           **more: str) -> Any:
    chosen = {"kind": side["kind"], "id": side["id"]} if side else {}
    return app.post(f"/api/conflicts/{conflict['key']}", json={"action": action, **chosen, **more})


def side(conflict: dict[str, Any], words: str) -> dict[str, Any]:
    return next(s for s in conflict["sides"] if words in s["text"])


def waiting(app: TestClient, about: str = "start") -> dict[str, dict[str, Any]]:
    return {x["text"]: x for x in ok(app.get(f"/api/deductions?about={about}"))["waiting"]}


def decide(app: TestClient, x: dict[str, Any], accept: bool) -> Any:
    return app.post("/api/deductions", json={"a": x["a"], "type": x["type"], "b": x["b"], "accept": accept})


def undo(app: TestClient) -> Any:
    event = next(e for e in ok(app.get("/api/trail"))["events"] if e["can_undo"])
    return app.post(f"/api/undo/{event['id']}")


def family(app: TestClient) -> tuple[int, int, int]:
    """Robert, his father Walter, and Walter's recorded sister Edith."""
    robert = start(app)
    walter = join(app, "Walter", "M", "parent_of", robert)
    return robert, walter, join(app, "Edith", "F", "sibling_of", walter)


# Deductions -----------------------------------------------------------------------------


def test_the_sister_of_a_father_must_be_an_aunt(app: TestClient) -> None:
    robert, walter, edith = family(app)
    x = waiting(app)["Edith Hawthorne is the aunt of Robert Hawthorne"]
    assert x["premises"] == ["Edith Hawthorne is recorded as sister of Walter Hawthorne",
                             "Walter Hawthorne is the father of Robert Hawthorne"]
    assert ok(app.get("/api/home"))["waiting"]["deductions"] == 1
    ok(decide(app, x, True))
    assert waiting(app) == {} and ok(app.get("/api/home"))["waiting"]["deductions"] == 0
    [aunt] = ok(app.get(f"/api/person/{robert}"))["relatives"]
    assert (aunt["name"], aunt["type"], aunt["deduced"]) == ("Edith Hawthorne", "aunt_uncle_of", True)
    nephew = next(r for r in ok(app.get(f"/api/person/{edith}"))["relatives"] if r["person_id"] == robert)
    assert nephew["type"] == "niece_nephew_of"
    assert undo(app).status_code == 200 and len(waiting(app)) == 1


def test_an_accepted_conclusion_lasts_only_as_long_as_what_it_rests_on(app: TestClient) -> None:
    robert, walter, _ = family(app)
    ok(decide(app, *waiting(app).values(), True))
    [link] = ok(app.get(f"/api/person/{robert}"))["parents"]
    ok(app.delete(f"/api/link/{link['id']}"))
    assert ok(app.get(f"/api/person/{robert}"))["relatives"] == [] and found(app) == []


def test_grandparents_cousins_and_in_laws_follow_too(app: TestClient) -> None:
    robert, walter, edith = family(app)
    join(app, "Amos", "M", "parent_of", walter)
    join(app, "Lena", "F", "child_of", edith)
    ann = join(app, "Ann", "F", "sibling_of", robert)
    join(app, "Karl", "M", "spouse_of", ann)
    texts = set(waiting(app))
    assert {"Amos Hawthorne is the grandfather of Robert Hawthorne",
            "Lena Hawthorne is a cousin of Robert Hawthorne",
            "Karl Hawthorne is the brother-in-law of Robert Hawthorne",
            "Amos Hawthorne is the father of Edith Hawthorne"} <= texts
    assert "Edith Hawthorne is the aunt of Ann Hawthorne" not in texts
    assert "Edith Hawthorne is the aunt of Ann Hawthorne" in waiting(app, "everyone")


def test_accepting_a_missing_parent_adds_them(app: TestClient) -> None:
    _, walter, edith = family(app)
    amos = join(app, "Amos", "M", "parent_of", walter)
    x = waiting(app)["Amos Hawthorne is the father of Edith Hawthorne"]
    assert x["fills"]
    ok(decide(app, x, True))
    assert [k["parent_id"] for k in ok(app.get(f"/api/person/{edith}"))["parents"]] == [amos]
    assert decide(app, x, True).status_code == 422
    link = ok(app.get(f"/api/person/{edith}"))["parents"][0]
    ok(app.delete(f"/api/link/{link['id']}"))
    assert "Amos Hawthorne is the father of Edith Hawthorne" in waiting(app)  # a gap again, so it is asked again


def test_a_rejection_becomes_a_conflict_with_everything_behind_it(app: TestClient) -> None:
    robert, walter, edith = family(app)
    ok(decide(app, *waiting(app).values(), False))
    assert waiting(app) == {}
    [x] = found(app)
    assert x["kind"] == "rejected" and {s["kind"] for s in x["sides"]} == {"kin", "link", "rejection"}
    ok(settle(app, x, "wrong", next(s for s in x["sides"] if s["kind"] == "kin")))
    assert found(app) == [] and ok(app.get(f"/api/person/{walter}"))["relatives"] == []
    assert undo(app).status_code == 200
    [x] = found(app)
    ok(settle(app, x, "wrong", next(s for s in x["sides"] if s["kind"] == "rejection")))
    assert found(app) == [] and ok(app.get(f"/api/person/{robert}"))["relatives"][0]["person_id"] == edith


def test_rejecting_a_shared_parent_can_make_them_half_siblings(app: TestClient) -> None:
    _, walter, edith = family(app)
    join(app, "Amos", "M", "parent_of", walter)
    ok(decide(app, waiting(app)["Amos Hawthorne is the father of Edith Hawthorne"], False))
    [x] = found(app)
    ok(settle(app, x, "half", next(s for s in x["sides"] if s["kind"] == "kin")))
    assert found(app) == [] and "half_sibling_of" in {
        r["type"] for r in ok(app.get(f"/api/person/{walter}"))["relatives"]}


def test_a_decision_can_be_taken_back(app: TestClient) -> None:
    family(app)
    ok(decide(app, *waiting(app).values(), False))
    [d] = ok(app.get("/api/deductions"))["decided"]
    ok(app.delete(f"/api/deductions/{d['id']}"))
    assert len(waiting(app)) == 1 and found(app) == []


def test_nothing_is_deduced_from_a_claim(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", root=True)
    son = world.person("Ira", "Hawthorne", "M")
    world.parent(son, child, "father")
    world.record(certificate()[0], certificate()[1])
    world.run()
    assert world.db.value("SELECT count(*) FROM parent_link WHERE status = 'provisional'") == 2
    everyone = tree.members(world.db, child) | {son}
    assert deductions.waiting(world.db, deductions.Family(world.db), everyone, everyone) == []


def test_deleting_someone_and_undoing_it_keeps_the_decision(app: TestClient) -> None:
    _, _, edith = family(app)
    ok(decide(app, *waiting(app).values(), True))
    ok(app.delete(f"/api/person/{edith}"))
    assert undo(app).status_code == 200
    assert waiting(app) == {} and len(ok(app.get("/api/deductions"))["decided"]) == 1


# Conflicts ------------------------------------------------------------------------------


@pytest.mark.parametrize(("a", "b", "differ"), [
    ("1842", "12 Mar 1842", False), ("abt 1842", "1844", False), ("abt 1842", "1845", True),
    ("12 Mar 1842", "14 Mar 1842", True), ("bef 1840", "1842", True), ("aft 1840", "1842", False),
    ("", "1842", False), ("one spring", "1842", False), ("1840-1850", "1851", True)])
def test_only_dates_that_cannot_both_be_true_differ(a: str, b: str, differ: bool) -> None:
    assert dates_differ(a, b) is differ and dates_differ(b, a) is differ


@pytest.mark.parametrize(("a", "b", "differ"), [
    ("Dayton, Ohio", "Columbus, Ohio", True), ("Ohio", "Dayton, Ohio", False), ("Boston, MA", "Massachusetts", False),
    ("Boston, MA", "Boston, Suffolk County, Massachusetts, USA", False), ("Ohio", "Dayton, Kentucky", True),
    ("Springfield, IL", "Springfield, MA", True), ("Norfolk County, MA", "Brookline, Massachusetts", False),
    ("New York", "Albany, New York", False), ("Boston", "Massachusetts", False), ("", "Ohio", False),
    ("Ireland", "Boston, MA", True), ("County Cork, Ireland", "Ireland", False),
    ("Milbrook, OH", "Millbrook, Ohio", False)])
def test_only_places_that_clearly_disagree_differ(a: str, b: str, differ: bool) -> None:
    assert places_differ(a, b) is differ and places_differ(b, a) is differ


def test_choosing_a_birth_date_sets_the_other_aside(app: TestClient) -> None:
    robert = start(app, birth_date="1918", birth_place="Dayton, Ohio")
    fact(app, robert, "birth", "abt 1919")  # agrees, so it is not part of it
    late = fact(app, robert, "birth", "4 May 1925", "Dayton, Ohio")
    [x] = found(app)
    assert (x["kind"], x["title"], x["pick"]) == ("facts", "When was Robert Hawthorne born?", "right")
    assert ok(app.get("/api/home"))["waiting"]["conflicts"] == 1
    ok(settle(app, x, "right", side(x, "1925")))
    page = ok(app.get(f"/api/person/{robert}"))
    assert found(app) == [] and page["life"] == "b. 1925"
    assert [f["id"] for f in page["facts"] if not f["set_aside"]] == [late] and len(page["facts"]) == 3
    assert "1918" not in app.get("/api/export?living=true").text
    assert settle(app, x, "right", side(x, "1925")).status_code == 422
    assert undo(app).status_code == 200
    assert ok(app.get(f"/api/person/{robert}"))["life"] == "b. 1918" and len(found(app)) == 1


def test_a_fact_set_aside_can_be_used_again(app: TestClient) -> None:
    robert = start(app, birth_date="1918")
    fact(app, robert, "birth", "1925")
    [x] = found(app)
    ok(settle(app, x, "right", side(x, "1925")))
    old = next(f for f in ok(app.get(f"/api/person/{robert}"))["facts"] if f["set_aside"])
    ok(app.patch(f"/api/fact/{old['id']}", json={"set_aside": False}))
    assert len(found(app)) == 1


def test_a_third_answer_can_be_entered(app: TestClient) -> None:
    robert = start(app, birth_date="1918")
    fact(app, robert, "birth", "1925")
    [x] = found(app)
    assert settle(app, x, "enter").status_code == 422
    assert settle(app, x, "enter", date="the blue moon").status_code == 422
    ok(settle(app, x, "enter", date="1921"))
    assert found(app) == [] and ok(app.get(f"/api/person/{robert}"))["life"] == "b. 1921"


def test_a_conflict_called_fine_returns_only_if_something_changes(app: TestClient) -> None:
    robert = start(app, birth_date="1918")
    fact(app, robert, "birth", "1925")
    ok(settle(app, found(app)[0], "fine", reason="Two calendars"))
    assert found(app) == []
    [kept] = ok(app.get("/api/conflicts"))["fine"]
    assert kept["reason"] == "Two calendars"
    ok(app.delete(f"/api/conflicts/fine/{kept['id']}"))
    ok(settle(app, found(app)[0], "fine"))
    fact(app, robert, "birth", "1931")
    assert len(found(app)) == 1


def test_dates_within_a_life_must_follow_each_other(app: TestClient) -> None:
    robert = start(app, birth_date="1918", death_date="June 1998")
    fact(app, robert, "residence", "1999", "Dayton")  # papers made soon after a death are common
    fact(app, robert, "probate", "2004")
    assert found(app) == []
    late = fact(app, robert, "residence", "2004", "Dayton")
    fact(app, robert, "burial", "1997")
    assert {x["detail"] for x in found(app)} == {"This residence is from after the death.",
                                                 "The burial comes before the death."}
    x = next(x for x in found(app) if "residence" in x["detail"])
    ok(settle(app, x, "wrong", next(s for s in x["sides"] if s["id"] == late)))
    assert len(found(app)) == 1


def test_parents_must_be_old_enough_and_alive(app: TestClient) -> None:
    robert = start(app, birth_date="1918")
    join(app, "Walter", "M", "parent_of", robert, birth_date="1910", death_date="1915")
    assert {x["detail"] for x in found(app)} == {"Walter Hawthorne would have been a child of under 13.",
                                                 "Robert Hawthorne was born after Walter Hawthorne died."}
    x = found(app)[0]
    ok(settle(app, x, "wrong", next(s for s in x["sides"] if s["kind"] == "link")))
    assert found(app) == [] and ok(app.get(f"/api/person/{robert}"))["parents"] == []


def test_recorded_relationships_are_checked_against_the_tree(app: TestClient) -> None:
    robert, walter, edith = family(app)
    join(app, "Amos", "M", "parent_of", walter)
    join(app, "Silas", "M", "parent_of", edith)
    ok(app.post("/api/people", json={"person_id": edith, "relations": [{"type": "cousin_of", "person_id": robert}]}))
    assert {x["detail"].split(", but ")[1] for x in found(app)} == {
        "have a different father.", "the tree shows that Edith Hawthorne is the aunt of Robert Hawthorne."}


def test_someone_marked_living_with_a_death(app: TestClient) -> None:
    robert = start(app, living="yes")
    fact(app, robert, "death", "1998")
    [x] = found(app)
    ok(settle(app, x, "wrong", next(s for s in x["sides"] if s["kind"] == "living")))
    assert found(app) == [] and ok(app.get(f"/api/person/{robert}"))["living"] == "no"


def test_claims_that_disagree_are_sent_to_the_case(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", root=True)
    world.record(certificate()[0], certificate()[1], title="Death record")
    other = certificate(father="Zebulon Hawthorne", mother="Ruth Agnew", kind="marriage", made="4 June 1866")
    world.record(other[0], other[1], title="Marriage record")
    world.run()
    [x] = [x for x in conflicts.find(world.db, {child}) if x.kind == "claims"]
    assert x.case == child and x.pick == "" and len(x.sides) == 2
    with pytest.raises(proposals.DecisionError):
        conflicts.settle(world.db, x.key, "fine")


def test_a_fact_set_aside_is_not_shown_to_the_model_or_added_again(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", root=True)
    with world.db.change("you", "edit", "Another date") as c:
        c.insert("fact", person_id=child, type="birth", date="1 May 1839", status="confirmed")
    [x] = conflicts.find(world.db, {child})
    conflicts.settle(world.db, x.key, "right", kind="fact", side_id=x.sides[0]["id"])
    world.record(certificate()[0], certificate()[1])
    world.run()
    assert world.model.prompts and not any("1839" in prompt for _, prompt, _ in world.model.prompts)
    assert conflicts.find(world.db, {child}) == []


def test_a_sound_family_has_no_conflicts(app: TestClient) -> None:
    ok(app.post("/api/trees/sample"))
    assert found(app) == [] and ok(app.get("/api/conflicts?trees=all"))["conflicts"] == []


def test_an_edit_from_before_the_upgrade_can_still_be_undone(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for number, upgrade in MIGRATIONS[:7]:
        upgrade(old)
        old.execute(f"PRAGMA user_version = {number}")
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', '')")
    old.execute("INSERT INTO fact (id, person_id, type, date, status) VALUES (5, 1, 'birth', '1842', 'confirmed')")
    old.execute("INSERT INTO event (id, at, actor, kind, message, person_id) VALUES (9, '', 'you', 'edit', 'x', 1)")
    old.row_factory = sqlite3.Row
    row = json.dumps(dict(old.execute("SELECT * FROM fact").fetchone()))
    old.execute("INSERT INTO change (event_id, tbl, row_id, after) VALUES (9, 'fact', 5, ?)", (row,))
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    assert db.value("SELECT set_aside FROM fact") == 0
    db.undo(9)
    assert db.all("SELECT * FROM fact") == []


def test_a_database_from_before_the_judge_advised_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for number, upgrade in MIGRATIONS:
        if number > 9:
            break
        upgrade(old)
        old.execute(f"PRAGMA user_version = {number}")
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    assert db.value("SELECT (SELECT count(*) FROM advice) + (SELECT count(*) FROM witness)") == 0


def test_the_conflicts_page_carries_the_advice(app: TestClient) -> None:
    robert = start(app, birth_date="1841", death_date="1910")
    fact(app, robert, "birth", "1846")
    [x] = found(app)
    assert x["advised"] and x["advice"] is None and x["looking"] == [] and x["records"] == []
    s = app.app.state.services  # type: ignore[attr-defined]
    [conflict] = s.agent.review.conflicts()
    lead = {"record": "death", "who": "P1", "from": 1905, "to": 1912, "place": "Ohio", "why": "It gives his birth."}
    given = advice.parse({"choice": "S1", "justification": "It is exact.", "leads": [lead]}, conflict)
    advice.enter(s.db, conflict, advice.case(s.db, conflict).heard, given, "a-model")
    [x] = found(app)
    assert (x["advice"]["side_id"], x["advice"]["judge"]) == (x["sides"][0]["id"], "a-model")
    assert x["looking"][0]["years"] == "1905–1912" and not x["looking"][0]["held"]
    ok(app.delete(f"/api/conflicts/{x['key']}/advice"))
    assert found(app)[0]["advice"] is None
    refused = app.post(f"/api/conflicts/{x['key']}/record", json={"reading_id": 1, "type": "birth"})
    assert refused.status_code == 422 and "already settled" in refused.text


def test_estimates_are_shown_as_estimates(app: TestClient) -> None:
    robert = start(app, birth_date="1842", death_date="1910")
    mother = join(app, "Hannah", "F", "parent_of", robert)
    [e] = [x for x in ok(app.get("/api/estimates")) if x["id"] == mother]
    assert e["estimates"][0]["text"] == "1797–1826"
    page = ok(app.get(f"/api/person/{mother}"))
    assert page["estimates"] == e["estimates"] and page["facts"] == []
    tree_id = ok(app.get("/api/trees"))[0]["id"]
    drawn = {p["id"]: p for p in ok(app.get(f"/api/tree/{tree_id}"))["people"]}
    assert drawn[mother]["estimate"] == "1797–1826" and not drawn[robert].get("estimate")

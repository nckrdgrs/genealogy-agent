"""Adding the people an artifact names, such as the aunts and uncles in an obituary."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from genealogy_agent import siblings, tree
from genealogy_agent.app import create_app
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.reading import Reading

TEXT = """OBITUARY of Walter Hawthorne, 14 June 1998, Millbrook, Ohio.
Walter Hawthorne, 80, died Friday. Survived by his son Robert Hawthorne,
his daughter Susan Miller of Dayton, his son Peter Hawthorne, and his sister Edith Crane."""
OBITUARY = {
    "transcription": TEXT, "record_type": "obituary", "record_date": "14 June 1998", "record_place": "Millbrook, Ohio",
    "people": [
        {"id": "w", "given": "Walter", "surname": "Hawthorne", "sex": "M", "age": "80", "death_date": "June 1998"},
        {"id": "r", "given": "Robert", "surname": "Hawthorne", "sex": "M"},
        {"id": "s", "given": "Susan", "surname": "Miller", "sex": "F", "residence": "Dayton"},
        {"id": "p", "given": "Peter", "surname": "Hawthorne", "sex": "M"},
        {"id": "e", "given": "Edith", "surname": "Crane", "sex": "F"}],
    "relations": [{"a": "w", "type": "parent_of", "b": "r"}, {"a": "s", "type": "child_of", "b": "w"},
                  {"a": "w", "type": "parent_of", "b": "p"}, {"a": "e", "type": "sibling_of", "b": "w"}]}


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
    person = {"given": "Robert", "surname": "Hawthorne", "sex": "M"}
    return ok(app.post("/api/trees", json={"person": person}))["person_id"]


def obituary(app: TestClient, reading: dict[str, Any] = OBITUARY) -> int:
    return ok(app.post("/api/artifacts/typed", json={"title": "Obituary", "reading": reading}))["id"]


def people(app: TestClient, did: int) -> dict[str, Any]:
    return {p["given"]: p for p in ok(app.get(f"/api/artifact/{did}/people"))}


def add(app: TestClient, did: int, p: dict[str, Any], **changes: Any) -> dict[str, Any]:
    keys = ("given", "surname", "sex", "birth_date", "birth_place", "death_date", "death_place")
    return ok(app.post(f"/api/artifact/{did}/people/{p['id']}", json={
        "person": {k: p[k] for k in keys} | changes,
        "relations": [{"type": r["type"], "person_id": r["person_id"]} for r in p["proposed"]]}))


def undo(app: TestClient) -> Any:
    event = next(e for e in ok(app.get("/api/trail"))["events"] if e["can_undo"])
    return app.post(f"/api/undo/{event['id']}")


def test_an_aunt_joins_as_a_child_of_the_grandfather(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    found = people(app, did)
    [tie] = found["Walter"]["proposed"]
    assert (tie["type"], tie["person_id"], tie["sure"]) == ("parent_of", robert, False)
    assert found["Walter"]["birth_date"] == "abt 1918"
    walter = add(app, did, found["Walter"])["person_id"]

    susan = people(app, did)["Susan"]
    assert [(r["type"], r["person_id"], r["sure"]) for r in susan["proposed"]] == [("child_of", walter, True)]
    made = add(app, did, susan, surname="Hawthorne")
    page = ok(app.get(f"/api/person/{made['personId']}"))
    assert [(k["name"], k["role"], k["status"]) for k in page["parents"]] == [
        ("Walter Hawthorne", "father", "confirmed")]
    assert [(n["surname"], n["kind"]) for n in page["names"]] == [("Miller", "as recorded")]
    assert [(f["type"], f["place"], f["source"], f["artifact_id"]) for f in page["facts"]] == [
        ("residence", "Dayton", "Obituary", did)]
    assert [(r["name"], r["type"]) for r in page["relatives"]] == [("Robert Hawthorne", "shares_parent")]
    assert page["trees"] and page["artifacts"][0]["id"] == did
    assert people(app, did)["Susan"]["person_id"] == made["person_id"]
    again = app.post(f"/api/artifact/{did}/people/{susan['id']}", json={"person": {"given": "Susan"}})
    assert again.status_code == 409
    assert undo(app).status_code == 200
    assert people(app, did)["Susan"]["person_id"] is None


def test_an_uncle_can_be_added_before_any_grandparent_is_known(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    peter = people(app, did)["Peter"]
    [tie] = peter["proposed"]
    assert (tie["type"], tie["person_id"], tie["because"]) == (
        "sibling_of", robert, "Both are listed as children of Walter Hawthorne.")
    made = add(app, did, peter)
    db = app.app.state.services.db  # type: ignore[attr-defined]
    assert made["person_id"] in tree.members(db, robert)
    assert [s.known.name for s in siblings.find(db, tree.known(db, robert))] == ["Peter Hawthorne"]
    [kin] = ok(app.get(f"/api/person/{robert}"))["relatives"]
    assert kin["type"] == "sibling_of" and "RELA brother or sister" in ok_text(app)
    ok(app.delete(f"/api/kin/{kin['kin_id']}"))
    assert ok(app.get(f"/api/person/{robert}"))["relatives"] == []
    assert undo(app).status_code == 200
    assert len(ok(app.get(f"/api/person/{robert}"))["relatives"]) == 1


def ok_text(app: TestClient) -> str:
    return app.get("/api/export?living=true").text


def test_a_full_sibling_shares_confirmed_parents_and_a_half_sibling_does_not(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    ok(app.post(f"/api/person/{robert}/parent", json={"role": "mother", "given": "Clara", "surname": "Moss"}))
    found = people(app, did)
    made = add(app, did, found["Peter"])
    assert [k["name"] for k in ok(app.get(f"/api/person/{made['personId']}"))["parents"]] == ["Clara Moss"]
    half = ok(app.post(f"/api/artifact/{did}/people/{found['Susan']['id']}", json={
        "person": {"given": "Susan"}, "relations": [{"type": "half_sibling_of", "person_id": robert}]}))
    page = ok(app.get(f"/api/person/{half['personId']}"))
    assert page["parents"] == [] and [r["type"] for r in page["relatives"]] == ["half_sibling_of"]


def test_the_tree_page_gets_the_relatives_around_the_ancestors(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    add(app, did, people(app, did)["Walter"])
    susan = add(app, did, people(app, did)["Susan"])["person_id"]
    edith = add(app, did, people(app, did)["Edith"])["person_id"]
    lone = ok(app.post("/api/trees", json={"person": {"given": "Someone Else"}, "activate": False}))["person_id"]
    shown = ok(app.get("/api/tree/1"))
    walter = shown["links"][0]["a"]
    assert {p["id"] for p in shown["people"]} == {robert, walter, susan, edith} and lone not in {robert, susan, edith}
    assert {(k["a"], k["b"]) for k in shown["links"]} == {(walter, robert), (walter, susan)}
    assert [{k["a"], k["b"]} for k in shown["kin"]] == [{walter, edith}]


def test_someone_already_here_is_linked_and_not_added_again(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    p = people(app, did)["Robert"]
    assert [a["id"] for a in p["alike"]] == [robert]
    before = ok(app.get("/api/people"))["total"]
    ok(app.post(f"/api/artifact/{did}/people/{p['id']}", json={"person_id": robert}))
    assert ok(app.get("/api/people"))["total"] == before
    assert people(app, did)["Robert"]["person_id"] == robert
    assert people(app, did)["Walter"]["proposed"][0]["sure"]


def test_a_second_father_is_refused_and_nothing_is_added(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    ok(app.post(f"/api/person/{robert}/parent", json={"role": "father", "given": "Amos", "surname": "Hawthorne"}))
    p, before = people(app, did)["Walter"], ok(app.get("/api/people"))["total"]
    r = app.post(f"/api/artifact/{did}/people/{p['id']}", json={
        "person": {"given": "Walter", "sex": "M"}, "relations": [{"type": "parent_of", "person_id": robert}]})
    assert r.status_code == 422 and "already has Amos Hawthorne as the father" in r.json()["detail"]
    assert ok(app.get("/api/people"))["total"] == before


def test_correcting_a_deposition_keeps_who_people_are(app: TestClient) -> None:
    begin(app)
    did = obituary(app)
    made = add(app, did, people(app, did)["Peter"])
    [r] = ok(app.get(f"/api/artifact/{did}"))["readings"]
    body = {k: r[k] for k in ("transcription", "record_type", "record_date", "record_place")} | {
        "people": [{"id": f"p{p['id']}", "was": str(p["id"]), "given": p["given"], "surname": p["surname"],
                    "sex": p["sex"]} for p in r["people"]],
        "relations": [{"a": f"p{x['a_id']}", "type": x["type"], "b": f"p{x['b_id']}"} for x in r["relations"]]}
    ok(app.put(f"/api/artifact/{did}/reading/{r['id']}", json=body))
    assert people(app, did)["Peter"]["person_id"] == made["person_id"]
    next(p for p in body["people"] if p["given"] == "Peter")["given"] = "Quentin"  # it was someone else after all
    ok(app.put(f"/api/artifact/{did}/reading/{r['id']}", json=body))
    assert people(app, did)["Quentin"]["person_id"] is None


def test_a_person_opens_by_their_person_id(app: TestClient) -> None:
    robert = begin(app)
    page = ok(app.get(f"/api/person/{robert}"))
    assert ok(app.get(f"/api/person/{page['personId']}"))["id"] == robert
    assert app.get("/api/person/not-a-person").status_code == 404


def test_relationships_are_kept_one_way_round() -> None:
    r = Reading.model_validate({"relations": [{"a": "x", "type": "niece_nephew_of", "b": "y"}]}).relations[0]
    assert (r.a, r.type, r.b) == ("y", "aunt_uncle_of", "x")


def test_relationships_from_before_the_upgrade_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for _, upgrade in MIGRATIONS[:5]:
        upgrade(old)
    old.execute("INSERT INTO artifact (id, asset_id, sha256, file, mime, title, kind, status, created_at) "
                "VALUES (1, 'a', 's', 'f', 'text/plain', 'Will', 'clue', 'read', '')")
    old.execute("INSERT INTO reading (id, artifact_id, reader, created_at) VALUES (1, 1, 'm', '')")
    old.executemany("INSERT INTO record_person (id, reading_id, given) VALUES (?, 1, ?)", [(1, "A"), (2, "B")])
    old.execute("INSERT INTO record_relation (id, reading_id, a_id, type, b_id, quote, quote_ok) "
                "VALUES (7, 1, 1, 'parent_of', 2, 'B, son of A', 1)")
    old.execute("PRAGMA user_version = 6")
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    kept = dict(db.one("SELECT * FROM record_relation"))
    assert json.dumps(kept) == json.dumps({"id": 7, "reading_id": 1, "a_id": 1, "type": "parent_of", "b_id": 2,
                                           "stated": 1, "quote": "B, son of A", "quote_ok": 1})
    assert db.all("PRAGMA foreign_key_check") == [] and db.all("SELECT * FROM artifact_person") == []


def test_relatives_are_added_from_the_tree(app: TestClient) -> None:
    robert = begin(app)

    def put(given: str, sex: str, *relations: tuple[str, int]) -> int:
        person = {"given": given, "surname": "Hawthorne", "sex": sex}
        return ok(app.post("/api/people", json={"person": person, "relations": [
            {"type": t, "person_id": i} for t, i in relations]}))["person_id"]

    father, mother = put("Walter", "M", ("parent_of", robert)), put("Clara", "F", ("parent_of", robert))
    wife = put("Helen", "F", ("spouse_of", robert))
    child = put("Avery", "", ("child_of", robert), ("child_of", wife))
    sister = put("Susan", "F", ("sibling_of", robert))
    shown = ok(app.get("/api/tree/1"))
    assert {(k["a"], k["b"], k["role"]) for k in shown["links"]} == {
        (father, robert, "father"), (mother, robert, "mother"), (father, sister, "father"), (mother, sister, "mother"),
        (robert, child, "father"), (wife, child, "mother")}
    assert {frozenset((c["a"], c["b"])) for c in shown["couples"]} == {
        frozenset((father, mother)), frozenset((robert, wife))}
    # Looking from the wife, her husband's parents are out of view, and the screen can say so.
    away = {p["id"]: p["beyond"] for p in ok(app.get(f"/api/tree/1?person_id={wife}"))["people"]}
    assert away == {wife: False, child: False, robert: True}
    people_before = ok(app.get("/api/people"))["total"]
    again = app.post("/api/people", json={"person": {"given": "Other", "sex": "M"}, "relations": [
        {"type": "parent_of", "person_id": robert}]})
    assert again.status_code == 422 and "already has" in again.json()["detail"]
    assert ok(app.get("/api/people"))["total"] == people_before  # a refused relationship leaves no one behind
    assert app.post("/api/people", json={"person": {"given": "Nobody"}, "relations": []}).status_code == 422


def test_birth_and_death_are_edited_from_the_tree(app: TestClient) -> None:
    robert, did = begin(app), obituary(app)
    edit = lambda pid, **v: app.patch(f"/api/person/{pid}", json=v)  # noqa: E731
    ok(edit(robert, birth_date="1945", birth_place="Millbrook"))
    ok(edit(robert, birth_date="3 May 1945", birth_place="Millbrook"))
    page = ok(app.get(f"/api/person/{robert}"))
    assert [(f["type"], f["date"], f["place"]) for f in page["facts"]] == [("birth", "3 May 1945", "Millbrook")]
    assert edit(robert, birth_date="long ago").status_code == 422
    ok(edit(robert, birth_date="", birth_place="", death_date="2001"))
    page = ok(app.get(f"/api/person/{robert}"))
    assert [f["type"] for f in page["facts"]] == ["death"] and page["living"] == "no"
    walter = add(app, did, people(app, did)["Walter"])["person_id"]
    # A date from a record gives way to the user's own, and stays on the profile, set aside.
    ok(edit(walter, death_date="1999"))
    deaths = [f for f in ok(app.get(f"/api/person/{walter}"))["facts"] if f["type"] == "death"]
    assert ("1999", 0) in [(f["date"], f["set_aside"]) for f in deaths]
    assert all(f["set_aside"] for f in deaths if f["date"] != "1999") and len(deaths) > 1
    assert ok(app.get(f"/api/person/{walter}"))["given"] == "Walter"

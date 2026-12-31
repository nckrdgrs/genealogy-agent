"""People found in records who are not in the tree, suggested on the tree page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from test_relatives import OBITUARY, TestClient, add, app, begin, obituary, ok, people, undo  # noqa: F401

CENSUS = {
    "transcription": "1920 census. Walter Hawthorne 40, Clara Hawthorne 38, Robert 12, Susan 9, Edna 2.",
    "record_type": "census", "record_date": "1920", "record_place": "Millbrook, Ohio",
    "people": [
        {"id": "w", "given": "Walter", "surname": "Hawthorne", "sex": "M", "age": "40"},
        {"id": "c", "given": "Clara", "surname": "Hawthorne", "sex": "F", "age": "38"},
        {"id": "r", "given": "Robert", "surname": "Hawthorne", "sex": "M", "age": "12"},
        {"id": "s", "given": "Susan", "surname": "Hawthorne", "sex": "F", "age": "9"},
        {"id": "e", "given": "Edna", "surname": "Hawthorne", "sex": "F", "age": "2"}],
    "relations": [{"a": "w", "type": "spouse_of", "b": "c"}] + [
        {"a": a, "type": "parent_of", "b": b} for a in "wc" for b in "rse"]}


def suggested(app: TestClient) -> dict[str, Any]:  # noqa: F811
    return {s["given"]: s for s in ok(app.get("/api/tree/1/suggestions"))}


def test_a_household_is_suggested_around_the_one_who_is_known(app: TestClient) -> None:  # noqa: F811
    robert = begin(app)
    assert suggested(app) == {}
    obituary(app, CENSUS)
    found = suggested(app)
    assert {k: v["proposed"][0]["type"] for k, v in found.items()} == {
        "Walter": "parent_of", "Clara": "parent_of", "Susan": "sibling_of", "Edna": "sibling_of"}
    assert found["Walter"]["proposed"][0]["person_id"] == robert
    assert found["Walter"]["records"][0]["title"] == "Obituary" and found["Walter"]["records"][0]["assetId"]
    assert found["Walter"]["birth_date"] == "abt 1880"


def test_adding_one_brings_the_next_within_reach(app: TestClient) -> None:  # noqa: F811
    begin(app)
    did = obituary(app)
    found = suggested(app)
    assert set(found) == {"Walter", "Susan", "Peter"} and found["Walter"]["next"] == ["Edith Crane"]
    add(app, did, found["Walter"])
    found = suggested(app)
    assert set(found) == {"Susan", "Peter", "Edith"}
    # A child of the same father is a brother already, so only the father is listed.
    assert [t["type"] for t in found["Peter"]["proposed"]] == ["child_of"]
    assert undo(app).status_code == 200
    assert set(suggested(app)) == {"Walter", "Susan", "Peter"}


def test_one_person_in_two_records_is_one_suggestion(app: TestClient) -> None:  # noqa: F811
    begin(app)
    obituary(app, CENSUS)
    second = CENSUS | {"transcription": "1910 census", "record_date": "1910", "people": [
        p | {"age": a} for p, a in zip(CENSUS["people"][:3], ("30", "28", "2"), strict=True)],
        "relations": [r for r in CENSUS["relations"] if r["b"] in "cr"]}
    ok(app.post("/api/artifacts/typed", json={"title": "Census 1910", "reading": second}))
    walter = suggested(app)["Walter"]
    assert sorted(r["title"] for r in walter["records"]) == ["Census 1910", "Obituary"]
    ok(app.post("/api/artifacts/typed", json={"title": "Notice", "reading": OBITUARY}))
    assert sorted(r["title"] for r in suggested(app)["Susan"]["records"]) == ["Notice", "Obituary"]
    assert "names" not in walter and "readings" not in walter


def test_someone_turned_down_stays_away_until_undone(app: TestClient) -> None:  # noqa: F811
    begin(app)
    obituary(app, CENSUS)
    edna = suggested(app)["Edna"]["id"]
    ok(app.post(f"/api/tree/1/suggestions/{edna}/dismiss"))
    assert "Edna" not in suggested(app)
    assert app.post(f"/api/tree/1/suggestions/{edna}/dismiss").status_code == 404
    ok(app.post("/api/artifacts/typed", json={"title": "Copy", "reading": CENSUS | {"transcription": "Copy"}}))
    assert "Edna" not in suggested(app)
    assert undo(app).status_code == 200
    assert "Edna" in suggested(app)


def test_no_second_father_and_no_sister_under_her_married_name(app: TestClient) -> None:  # noqa: F811
    robert = begin(app)
    ok(app.post(f"/api/person/{robert}/parent", json={"role": "father", "given": "Walt", "surname": "Hawthorn"}))
    parent = ok(app.get(f"/api/person/{robert}"))["parents"][0]["parent_id"]
    ok(app.post("/api/people", json={"person": {"given": "Susan", "surname": "Hawthorne", "sex": "F"},
                                     "relations": [{"type": "child_of", "person_id": parent}]}))
    obituary(app)  # names Walter as the father, and Susan Miller
    assert "Walter" not in suggested(app) and "Susan" not in suggested(app) and "Peter" in suggested(app)
    other = ok(app.post("/api/artifacts/typed", json={"title": "Other", "reading": CENSUS | {
        "people": [{**p, "given": "George"} if p["id"] == "w" else p for p in CENSUS["people"]]}}))
    assert other and "George" not in suggested(app)


def test_a_record_the_agent_fetched_needs_more_than_a_name(app: TestClient) -> None:  # noqa: F811
    robert = begin(app)
    did = obituary(app, CENSUS)
    db = app.app.state.services.db  # type: ignore[attr-defined]
    with db.tx() as conn:
        conn.execute("INSERT INTO lead (person_id, source, external_id, title, status, artifact_id) "
                     "VALUES (?, 'x', '1', 't', 'fetched', ?)", (robert, did))
    assert suggested(app) == {}
    ok(app.post(f"/api/artifact/{did}/person", json={"person_id": robert}))
    found = suggested(app)
    assert set(found) == {"Walter", "Clara", "Susan", "Edna"} and found["Walter"]["proposed"][0]["sure"]


def test_people_in_another_tree_are_not_suggested_here(app: TestClient) -> None:  # noqa: F811
    begin(app)
    obituary(app, CENSUS)
    ok(app.post("/api/trees", json={"person": {"given": "Someone", "surname": "Else"}, "activate": False}))
    assert ok(app.get("/api/tree/2/suggestions")) == [] and len(suggested(app)) == 4


def test_a_printed_page_suggests_the_family_in_it(app: TestClient) -> None:  # noqa: F811
    made = ok(app.post("/api/trees", json={"person": {"given": "Thomas", "surname": "Hawthorne", "sex": "M"}}))
    page = (Path(__file__).parent / "files" / "printed-family.pdf").read_bytes()
    draft = ok(app.post("/api/artifacts/printed", files={"file": ("page.pdf", page, "application/pdf")}))
    reading = draft["reading"]
    reading["relations"] = [{**r, "a": r["a_id"], "b": r["b_id"]} for r in reading["relations"]]  # as the form sends it
    ok(app.post("/api/artifacts/typed", json={"title": "1950 census", "reading": reading,
                                              "person_id": made["person_id"]}))
    found = suggested(app)
    assert {k: v["proposed"][0]["type"] for k, v in found.items()} == {
        "Nathaniel": "parent_of", "Hannah": "parent_of", "Ann": "sibling_of"}
    assert all(v["proposed"][0]["sure"] for v in found.values())


def test_a_linked_woman_is_found_under_a_surname_the_tree_lacks(app: TestClient) -> None:  # noqa: F811
    made = ok(app.post("/api/trees", json={"person": {"given": "Susan", "surname": "Moss", "sex": "F"}}))
    did = obituary(app)
    assert suggested(app) == {}
    ok(app.post(f"/api/artifact/{did}/person", json={"person_id": made["person_id"]}))
    assert suggested(app)["Walter"]["proposed"][0]["type"] == "parent_of"

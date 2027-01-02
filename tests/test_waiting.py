"""What the Review pages show for each decision, and deciding from a list."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from numbers_client import TestClient
from test_app import client, inside, start, work  # noqa: F401
from test_questions import JUSTIFIED, death_notice, family_census
from test_stated import say

from genealogy_agent import questions, waiting
from genealogy_agent.waiting import compared, in_parts, matching, record_name

HERE = Path(__file__).parent


def items(app: TestClient, query: str = "") -> list[dict[str, Any]]:
    r = app.get("/api/review" + query)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def decide(app: TestClient, *keys: str, accept: bool = True) -> dict[str, Any]:
    r = app.post("/api/review", json={"keys": list(keys), "accept": accept})
    assert r.status_code == 200, r.text
    return r.json()


def model(app: TestClient) -> Any:
    return app.app.state.services.agent.model  # type: ignore[attr-defined]


def typed(app: TestClient, found: tuple[str, dict[str, Any]], title: str = "A record") -> int:
    r = app.post("/api/artifacts/typed", json={"title": title, "reading": {**found[1], "transcription": found[0]}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.mark.parametrize(("kind", "ours", "theirs", "says"), [
    ("date", "12 March 1842", "12 Mar 1842", "Same"), ("date", "1842", "12 Mar 1842", "More detail"),
    ("date", "12 Mar 1842", "abt 1842", "Fits"), ("date", "1842", "1843", "Close"),
    ("date", "12 Mar 1842", "14 Mar 1842", "Different"), ("date", "1842", "1860", "Different"),
    ("date", "", "1842", "New"), ("date", "1842", "", "Not stated"),
    ("place", "Millbrook, Ohio", "Ohio", "Same"), ("place", "Ohio", "Millbrook, Ohio", "More detail"),
    ("place", "Millbrook, Ohio", "Boston, Massachusetts", "Different"),
    ("name", "Thomas Hawthorne", "Thos. Hawthorne", "Fits"),
    ("name", "Thomas Hawthorne", "Peter Hawthorne", "Different"),
    ("name", "Ann Pell", "Joann Pell", "Different"),
])
def test_one_detail_of_the_tree_beside_one_of_a_record(kind: str, ours: str, theirs: str, says: str) -> None:
    assert compared(kind, ours, theirs) == says


def test_records_and_matches_are_told_in_plain_words() -> None:
    assert record_name("census", "1 Apr 1950", "x") == "The 1950 census"
    assert record_name("death", "", "x") == "The death record"
    assert record_name("other", "1900", "Old page") == "“Old page”"
    assert matching(["Birth year fits: a.", "The place fits: Ohio."]) == "The name, birth year and place match."
    summary, parts = in_parts("The 1850 census says so.", [], ["Birth year is 4 years off: a."])
    assert summary == ("The 1850 census says so. Checked against your tree: only the name matches. "
                       "Against it: Birth year is 4 years off: a.")
    assert parts == [("The record says", "The 1850 census says so."),
                     ("Checked against your tree", "Only the name matches."),
                     ("What speaks against it", "Birth year is 4 years off: a.")]
    assert in_parts("So.", [waiting.LINKED], [])[1][1] == ("Whose record it is", waiting.LINKED)


@pytest.mark.parametrize(("value", "title"), [
    ("No", None), ("5th Ohio Infantry", "Did Thomas Hawthorne serve before 1881, recorded as “5th Ohio Infantry”?")])
def test_a_no_in_a_record_is_not_taken_for_service(world: World, value: str, title: str | None) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    say(world, child, "served")  # only then is it asked at all
    # Without parents, because what a suggestion of parents would add is asked there and not here.
    world.record(f"CENSUS 1880\nThomas Hawthorne, aged 38, Millbrook, Ohio\nVeteran: {value}", {
        "record_type": "census", "record_date": "1880", "record_place": "Millbrook, Ohio", "relations": [],
        "people": [{"id": "p1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "38",
                    "quote": "Thomas Hawthorne, aged 38, Millbrook, Ohio"}],
        "details": [{"about": "p1", "type": "military", "label": "Veteran", "value": value,
                     "quote": f"Veteran: {value}"}]})
    world.run()
    found = [x for x in waiting.Waiting(world.db, world.agent.review).answers({child: questions.of(world.db, child)})
             if "serve" in x.title]
    assert [x.title for x in found] == ([title] if title else [])
    [detail] = world.db.all("SELECT value FROM record_detail WHERE type = 'military'")
    assert detail["value"] == value  # the record keeps what it says
    if title:
        [q] = [q for q in questions.of(world.db, child) if q.kind == "military"]
        assert q.answers[0].findings[0].words == f"Veteran: {value}"  # the line to highlight
        assert found[0].parts[0][1] == (
            "The 1880 census says Thomas Hawthorne served before 1881, recorded as “5th Ohio Infantry”.")


@pytest.mark.parametrize(("date", "told"), [
    ("1842", "in 1842"), ("12 Mar 1842", "on 12 Mar 1842"), ("Mar 1842", "in Mar 1842"), ("abt 1842", "about 1842"),
    ("about 1842", "about 1842"), ("", "")])
def test_dates_read_well_in_a_sentence(date: str, told: str) -> None:
    assert waiting.spoken(date) == told


def test_a_suggestion_says_what_the_record_shows_and_waits_for_the_agent(inside: TestClient) -> None:  # noqa: F811
    child = start(inside)
    typed(inside, certificate(), "Death record")
    work(inside)
    [x] = items(inside, "?page=cases")
    assert x["title"] == "Were Nathaniel Hawthorne and Hannah Pell the parents of Thomas Hawthorne?"
    assert x["summary"].startswith("The 1910 death record names Nathaniel Hawthorne as the father and Hannah Pell as "
                                   "the mother. Checked against your tree: the name, birth year, year of death and "
                                   "place match.")
    assert [label for label, _ in x["parts"]] == ["The record says", "Checked against your tree"]
    assert x["person"]["id"] == child and x["distance"] == 0
    assert (x["level"], x["why"], x["quick"]) == ("likely", "No model has weighed it", False)
    told = {line["label"]: line["says"] for line in x["lines"]}
    assert told["Father"] == told["Mother"] == "New" and told["Name"] == "Same"
    assert [line["label"] for line in x["lines"] if line["matters"]] == ["Died", "Father", "Mother"]


def test_a_sure_suggestion_is_approved_from_the_list_and_undone(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    world.record(*certificate(), title="Death record")
    world.record(*certificate(kind="birth", made="20 March 1842"), title="Birth record")
    world.run()
    review = world.agent.review
    [x] = waiting.Waiting(world.db, review).claims({child})
    assert (x.level, x.quick, x.why) == ("strong", True, "2 records agree")
    assert "One other record agrees." in x.summary
    # A record that names someone else takes it off the quick pile.
    world.record(*certificate(father="Josiah Brand", mother="Ruth Cole", kind="obituary", made="6 May 1910"))
    world.run()
    found = waiting.Waiting(world.db, review).claims({child})
    assert len(found) == 2 and all(y.level == "disagrees" and not y.quick for y in found)
    assert "Records name other parents" in {y.why for y in found}


def test_answers_are_one_decision_each_and_can_be_approved_together(inside: TestClient) -> None:  # noqa: F811
    tid = inside.post("/api/trees", json={"person": {
        "given": "Nathaniel", "surname": "Hawthorne", "sex": "M", "birth_date": "abt 1810", "death_date": "1870"}})
    assert tid.status_code == 200
    typed(inside, family_census(), "1850 census")
    work(inside)
    found = {x["title"]: x for x in items(inside, "?page=cases")}
    home = found["Did Nathaniel Hawthorne live in Millbrook, Ohio in 1850?"]
    assert home["summary"].startswith("The 1850 census says Nathaniel Hawthorne lived in Millbrook, Ohio in 1850. "
                                      "Checked against your tree: the name")
    assert home["href"].endswith("/residence") and home["lines"][0]["says"] == "New"
    assert inside.get("/api/home").json()["waiting"]["answers"] == len(found)

    done = decide(inside, home["key"])
    assert not done["failed"] and home["key"] not in {x["key"] for x in items(inside)}
    assert inside.post(f"/api/undo/{done['done'][0]['undo']}").status_code == 200
    assert home["key"] in {x["key"] for x in items(inside)}  # the same address leads to it again

    assert not decide(inside, home["key"], accept=False)["failed"]
    assert home["key"] not in {x["key"] for x in items(inside)}
    assert decide(inside, home["key"])["failed"][0]["why"] == "This has changed or is already decided."


def test_a_relative_is_added_from_the_list(world: World, inside: TestClient) -> None:  # noqa: F811
    start(inside)
    text = "Thomas Hawthorne, 8, born Millbrook\nAbigail Hawthorne, sister, 4"
    typed(inside, (text, {"record_type": "census", "record_date": "1850", "record_place": "Millbrook, Ohio", "people": [
        {"id": "a", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "8", "quote": "Thomas Hawthorne, 8"},
        {"id": "b", "given": "Abigail", "surname": "Hawthorne", "sex": "F", "age": "4",
         "quote": "Abigail Hawthorne, sister, 4"}],
        "relations": [{"a": "b", "type": "sibling_of", "b": "a", "stated": True,
                       "quote": "Abigail Hawthorne, sister, 4"}]}), "1850 census")
    work(inside)
    sister = next(x for x in items(inside) if x.get("question") == "siblings")
    assert sister["title"] == "Was Abigail Hawthorne a sister of Thomas Hawthorne?"
    done = decide(inside, sister["key"])["done"]
    assert "Abigail Hawthorne" in [p["name"] for p in inside.get("/api/people").json()["people"]]
    assert inside.post(f"/api/undo/{done[0]['undo']}").status_code == 200
    assert "Abigail Hawthorne" not in [p["name"] for p in inside.get("/api/people").json()["people"]]


def family(app: TestClient) -> dict[str, int]:
    """Thomas, his parents, and a brother and a sister of his father."""
    ids = {"Thomas": start(app)}

    def join(given: str, sex: str, kind: str, other: str) -> None:
        r = app.post("/api/people", json={"person": {"given": given, "surname": "Hawthorne", "sex": sex},
                                          "relations": [{"type": kind, "person_id": ids[other]}]})
        assert r.status_code == 200, r.text
        ids[given] = r.json()["person_id"]
    join("Walter", "M", "parent_of", "Thomas")
    join("Edith", "F", "sibling_of", "Walter")
    join("Amos", "M", "sibling_of", "Walter")
    return ids


def test_relationships_are_approved_together_and_only_when_nothing_disagrees(inside: TestClient) -> None:  # noqa: F811
    ids = family(inside)
    found = items(inside, "?page=deductions")
    aunts = [x for x in found if " of Thomas" in x["title"]]
    assert len(aunts) == 2 and all(x["quick"] and x["level"] == "strong" for x in aunts)
    assert {x["person"]["id"] for x in aunts} == {ids["Edith"], ids["Amos"]}  # not all under the starting person
    assert inside.post("/api/review", json={"keys": [x["key"] for x in aunts], "accept": False}).status_code == 422
    told = decide(inside, *(x["key"] for x in aunts), "gone")
    assert len(told["done"]) == 2 and [x["key"] for x in told["failed"]] == ["gone"]
    for x in reversed(told["done"]):
        assert inside.post(f"/api/undo/{x['undo']}").status_code == 200
    assert {x["key"] for x in aunts} <= {x["key"] for x in items(inside, "?page=deductions")}


def test_what_rests_on_a_conflict_is_not_approved_together(inside: TestClient) -> None:  # noqa: F811
    ids = family(inside)
    # Walter, born after his son, cannot be the father, and his sister is an aunt only if he is.
    assert inside.post(f"/api/person/{ids['Walter']}/facts", json={"type": "birth", "date": "1850"}).status_code == 200
    found = items(inside)
    [clash] = [x for x in found if x["page"] == "conflicts"]
    assert clash["level"] == "disagrees" and clash["why"] == "Ages do not fit"
    aunts = [x for x in found if x["page"] == "deductions" and " of Thomas" in x["title"]]
    assert aunts and all(x["level"] == "disagrees" and not x["quick"] for x in aunts)
    told = decide(inside, *(x["key"] for x in aunts))
    assert not told["done"] and {x["why"] for x in told["failed"]} == {"This one needs a closer look."}
    assert decide(inside, clash["key"])["failed"][0]["why"] == "Open this one to decide it."


def test_every_decision_says_what_undoes_it(inside: TestClient) -> None:  # noqa: F811
    child = start(inside)
    typed(inside, certificate())
    work(inside)
    claim = items(inside)[0]["claim"]
    for path, body in ((f"proposal/{claim}/deny", {"reason": "no"}), (f"proposal/{claim}/approve", {})):
        made = inside.post("/api/" + path, json=body).json()
        assert made["undo"] and inside.post(f"/api/undo/{made['undo']}").status_code == 200, path
    made = inside.post(f"/api/questions/{child}/residence", json={"action": "close"}).json()
    assert inside.post(f"/api/undo/{made['undo']}").status_code == 200


def test_searches_for_you_are_taken_one_at_a_time(inside: TestClient) -> None:  # noqa: F811
    child = start(inside)
    db = inside.app.state.services.db  # type: ignore[attr-defined]
    with db.tx() as conn:
        conn.execute("INSERT INTO lead (person_id, source, external_id, title, url, status) VALUES "
                     "(?, 'loc', 'x', 'A page', 'https://example.org/a', 'open')", (child,))
    [page] = [x for x in items(inside, "?page=leads") if x["kind"] == "page"]
    assert inside.post(f"/api/lead/{page['lead']}/dismiss").status_code == 200
    assert not [x for x in items(inside, "?page=leads") if x["kind"] == "page"]
    assert inside.delete(f"/api/lead/{page['lead']}/dismiss").status_code == 200
    assert [x["key"] for x in items(inside, "?page=leads") if x["kind"] == "page"] == [page["key"]]


def test_the_menu_counts_each_thing_to_do_once(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    # Two records that name different parents make two questions, and a conflict that is settled by answering them.
    typed(inside, certificate(), "Death record")
    typed(inside, certificate(father="Josiah Brand", mother="Ruth Cole", kind="obituary", made="6 May 1910"),
          "Obituary")
    work(inside)
    w = inside.get("/api/counts").json()["waiting"]
    assert w["twice"] == 1 and len(items(inside, "?page=conflicts")) == 1
    total = sum(w[k] for k in ("claims", "doubts", "answers", "conflicts", "deductions")) - w["twice"]
    assert total == len(items(inside))


def test_what_is_with_the_agent_is_told_apart(inside: TestClient) -> None:  # noqa: F811
    child = start(inside)
    services = inside.app.state.services  # type: ignore[attr-defined]
    with services.db.tx() as conn:
        for n, status in enumerate(("new", "new", "open")):
            conn.execute("INSERT INTO lead (person_id, source, external_id, title, url, status) VALUES "
                         "(?, 'find-a-grave', ?, 'A page', 'https://example.org/a', ?)", (child, str(n), status))
    services.agent.blockers["reading"] = "No model is set."
    told = inside.get("/api/underway").json()
    assert told["pages"] == 2 and told["blockers"] == ["No model is set."] and not told["paused"]
    assert told["searches"] >= len(told["jobs"]) and all(x["personId"] for x in told["jobs"])
    [page] = [x for x in items(inside, "?page=leads") if x["kind"] == "page"]
    assert page["source_name"] == services.registry.connectors["find-a-grave"].name
    assert inside.post("/api/agent", json={"paused": True}).status_code == 200
    assert inside.get("/api/underway").json()["paused"] is True


def test_words_are_found_on_the_page_of_a_pdf(inside: TestClient) -> None:  # noqa: F811
    with (HERE / "files" / "printed-census.pdf").open("rb") as f:
        r = inside.post("/api/artifacts", files={"files": ("census.pdf", f, "application/pdf")})
    assert r.status_code == 200, r.text
    doc = inside.get("/api/artifacts").json()[0]["id"]
    db, library = inside.app.state.services.db, inside.app.state.services.library  # type: ignore[attr-defined]
    word = next(w for w in library.page_texts(db.one("SELECT * FROM artifact WHERE id = ?", doc))[0].split()
                if len(w) > 5)
    marks = inside.get(f"/api/artifact/{doc}/page/1/marks", params={"q": [word, "not on the page"]}).json()
    assert marks and all(0 <= v <= 1 for box in marks for v in box)


def test_a_justified_answer_is_quick(world: World) -> None:
    pid = world.person("Nathaniel", "Hawthorne", "M", "abt 1810", "", death="1870", root=True)
    world.model.answers = JUSTIFIED
    world.record(*death_notice(), title="Death register")
    world.run()
    found = waiting.Waiting(world.db, world.agent.review).answers(world.agent.questions())
    assert found and all(x.person_id == pid for x in found)
    [death] = [x for x in found if x.more["question"] == "death"]
    assert death.title == "Did Nathaniel Hawthorne die on 3 May 1870 in Millbrook, Ohio?"
    assert (death.level, death.quick, death.why) == ("strong", True, "One clear record")
    assert [(x["label"], x["says"]) for x in death.lines] == [("Date", "More detail"), ("Place", "New")]

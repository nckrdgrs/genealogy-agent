"""The cases beside who the parents were: birth, death, homes, brothers and sisters, and marriage."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate
from test_app import client, inside, start, work  # noqa: F401

from genealogy_agent import proposals, questions
from genealogy_agent.connectors.base import Connector, Lead, Query
from genealogy_agent.court import RECORDS

JUSTIFIED = {"answers": [{"id": f"A{n}", "ruling": "justified"} for n in range(1, 6)], "leads": [],
             "justification": "The records were made at the time."}


def ask(world: World, person: int, kind: str) -> questions.Question:
    return next(q for q in questions.of(world.db, person) if q.kind == kind)


def nathaniel(world: World) -> int:
    """An ancestor of whom only a rough birth and the year of death are known."""
    return world.person("Nathaniel", "Hawthorne", "M", "abt 1810", "", death="1870", root=True)


def death_notice(made: str = "3 May 1870", place: str = "Millbrook, Ohio", born: str = "4 June 1810") -> tuple:
    text = f"DEATH\nNathaniel Hawthorne, born {born}, died {made} at {place}"
    return text, {"record_type": "death", "record_date": made, "record_place": place, "relations": [], "people": [
        {"id": "a", "given": "Nathaniel", "surname": "Hawthorne", "sex": "M", "birth_date": born, "death_date": made,
         "death_place": place, "quote": "Nathaniel Hawthorne"}]}


def family_census() -> tuple:
    lines = ["Hawthorne, Nathaniel, head, 40", "Hawthorne, Thomas, son, 8", "Hawthorne, Abigail, dau, 4"]
    people = [{"id": str(n), "given": x.split(", ")[1], "surname": "Hawthorne", "sex": s, "age": x.split(", ")[3],
               "quote": x} for n, (x, s) in enumerate(zip(lines, "MMF", strict=True))]
    return "\n".join(["1850 census, Millbrook, Ohio", *lines]), {
        "record_type": "census", "record_date": "1850", "record_place": "Millbrook, Ohio", "people": people,
        "relations": [{"a": "0", "type": "parent_of", "b": b, "stated": True, "quote": lines[int(b)]} for b in "12"]}


def test_every_ancestor_has_a_case_for_each_unanswered_question(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    father = world.person("Nathaniel", "Hawthorne", "M")
    world.parent(child, father, "father")
    asked = world.agent.questions()
    assert {q.kind: q.status for q in asked[child]} == {
        "birth": "answered", "death": "open", "residence": "open", "siblings": "open", "marriage": "open"}
    assert ask(world, child, "death").title == "When and where did Thomas Hawthorne die?"
    assert ask(world, child, "death").known == ["Died 1910"]  # the place is still missing
    assert all(w.record in RECORDS for found in asked.values() for q in found for w in q.looking)
    assert father in asked


def test_a_claimed_parent_has_no_cases_until_approved(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    world.record(*certificate())
    world.run()
    assert list(world.agent.questions()) == [child]
    assert ask(world, child, "death").claimed and ask(world, child, "death").status == "open"
    proposals.approve(world.db, world.proposals()[0]["id"])
    assert len(world.agent.questions()) == 3


def test_a_record_answers_and_only_you_put_it_in_the_tree(world: World) -> None:
    person = nathaniel(world)
    world.model.answers = JUSTIFIED
    world.record(*death_notice(), title="Death register")
    world.run()
    q = ask(world, person, "death")
    assert (q.status, q.answers[0].text, q.answers[0].verdict) == (
        "decide", "Died 3 May 1870, Millbrook, Ohio", "justified")
    assert world.db.value("SELECT count(*) FROM fact") == 2
    questions.accept(world.db, person, "death", q.answers[0].id)
    assert ask(world, person, "death").status == "answered"
    fact = world.db.one("SELECT * FROM fact WHERE place = 'Millbrook, Ohio'")
    assert (fact["status"], fact["source"], fact["date"]) == ("confirmed", "Death register", "3 May 1870")
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'answer'"))
    assert ask(world, person, "death").status == "decide"


def test_a_rejected_answer_does_not_come_back_until_undone(world: World) -> None:
    person = nathaniel(world)
    world.record(*death_notice())
    world.run()
    questions.reject(world.db, person, "death", ask(world, person, "death").answers[0].id)
    world.run()
    assert ask(world, person, "death").status == "open"
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'answer'"))
    assert ask(world, person, "death").status == "decide"


def test_the_judge_is_asked_once_and_again_only_for_new_records(world: World) -> None:
    nathaniel(world)

    def asked() -> int:
        return sum("When and where did" in prompt for _, prompt, _ in world.model.prompts)

    world.record(*death_notice())
    world.run()
    world.run()
    assert asked() == 1
    world.record(*death_notice(made="May 1870", born="1810"), title="Another")
    world.run()
    assert asked() == 2


def test_the_judge_cannot_justify_hearsay(world: World) -> None:
    person = nathaniel(world)
    world.model.answers = JUSTIFIED
    world.record(*death_notice(), kind="clue")
    world.run()
    q = ask(world, person, "death")
    assert q.status == "decide" and q.ruling is None and q.answers[0].strength == "possible"
    assert not any("When and where did" in prompt for _, prompt, _ in world.model.prompts)
    assert world.agent.unheard[person, "death"].startswith("This rests only on hearsay")
    assert q.looking  # so a better record is still wanted


def test_a_stranger_answers_nothing(world: World) -> None:
    person = nathaniel(world)
    world.record(*death_notice(born="1840"))
    world.run()
    assert not any(q.answers for q in questions.of(world.db, person))


def test_a_census_names_brothers_and_sisters(world: World) -> None:
    person = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    world.model.answers = JUSTIFIED
    world.record(*family_census(), title="1850 census")
    world.run()
    q = ask(world, person, "siblings")
    assert [(a.findings[0].name, a.verdict) for a in q.answers] == [(("Abigail", "Hawthorne"), "justified")]
    assert q.answers[0].findings[0].note == "Both are listed as children of Nathaniel Hawthorne."


def test_a_wife_is_added_without_mistaking_her_married_name_for_her_own(inside: Any) -> None:  # noqa: F811
    start(inside)
    root = inside.get("/api/people").json()["people"][0]["id"]
    lines = ["Hawthorne, Thomas, head, 38", "Hawthorne, Clara, wife, 35"]
    inside.post("/api/artifacts/typed", json={"title": "1880 census", "reading": {
        "transcription": "\n".join(["1880 census, Millbrook, Ohio", *lines]), "record_type": "census",
        "record_date": "1880", "record_place": "Millbrook, Ohio", "people": [
            {"id": "1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "38", "quote": lines[0]},
            {"id": "2", "given": "Clara", "surname": "Hawthorne", "sex": "F", "age": "35", "quote": lines[1]}],
        "relations": [{"a": "1", "type": "spouse_of", "b": "2", "stated": True, "quote": lines[1]}]}})
    work(inside)

    def marriage() -> dict[str, Any]:
        return next(q for q in inside.get(f"/api/questions/{root}").json()["questions"] if q["kind"] == "marriage")

    wife = marriage()["answers"][0]
    assert (wife["person"]["given"], wife["person"]["surname"]) == ("Clara", "")
    assert inside.post(f"/api/artifact/{wife['artifact_id']}/people/{wife['id']}", json={
        "person": wife["person"], "relations": [{"type": "spouse_of", "person_id": root}]}).status_code == 200
    work(inside)
    assert marriage()["status"] == "answered" and not marriage()["answers"]


def test_a_closed_case_is_left_alone_until_reopened(world: World) -> None:
    person = nathaniel(world)
    questions.close(world.db, person, "siblings", "An only child.")
    q = ask(world, person, "siblings")
    assert q.status == "closed" and not q.looking and q.closed["note"] == "An only child."
    with pytest.raises(proposals.DecisionError):
        questions.close(world.db, person, "siblings")
    questions.reopen(world.db, person, "siblings")
    assert ask(world, person, "siblings").status == "open"


class Register(Connector):
    id, name, interval = "register", "Register", 1.0

    def follow(self, person: Any, wanted: Any) -> list[Query]:
        return [Query(wanted.key, f"{wanted.title} (the judge asked for this)", {})]

    def search(self, query: Query) -> list[Lead]:
        return []


def test_the_agent_searches_for_what_would_answer_the_questions(world: World) -> None:
    nathaniel(world)
    world.registry.add(Register())
    expected = [x["label"] for x in world.agent.queue()]
    assert "Search Register for Death record of Nathaniel Hawthorne (to answer an open question)" in expected
    world.run()
    done = [r["label"] for r in world.db.all("SELECT label FROM action WHERE phase = 'Discovery' ORDER BY id")]
    assert done == expected


def test_nobody_who_may_be_living_is_searched_for_or_asked_to_have_died(world: World) -> None:
    person = world.person("Ann", "Hawthorne", "F", "1990", root=True)
    world.registry.add(Register())
    assert "death" not in {q.kind for q in world.agent.questions()[person]}
    world.run()
    assert not world.db.value("SELECT count(*) FROM search")


def test_a_question_becomes_a_prepared_search(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "1842", "Ohio", death="1910", root=True)
    for role, given, sex in (("father", "Nathaniel", "M"), ("mother", "Hannah", "F")):
        world.parent(child, world.person(given, "Hawthorne", sex, "1815", "Ohio", death="1870"), role, "confirmed")
    with world.db.tx() as conn:
        conn.execute("UPDATE parent_link SET strength = 'proven'")  # so his parents need no search
    world.registry.connectors["familysearch"].enabled_by_default = True
    world.run()
    titles = [r["title"] for r in world.db.all("SELECT title FROM request WHERE person_id = ? ORDER BY id", child)]
    assert titles == ["Death record of Thomas Hawthorne", "Census record of Thomas Hawthorne"]  # two at a time


def test_cases_can_be_opened_for_someone_beside_the_direct_line(inside: Any) -> None:  # noqa: F811
    start(inside)
    root = inside.get("/api/people").json()["people"][0]["id"]
    sister = {"given": "Abigail", "surname": "Hawthorne", "sex": "F", "death_date": "1921"}
    aunt = inside.post("/api/people", json={
        "person": sister, "relations": [{"type": "sibling_of", "person_id": root}]}).json()["person_id"]
    agent = inside.app.state.services.agent
    assert [p["person_id"] for p in inside.get("/api/questions").json()] == [root]
    assert inside.get(f"/api/questions/{aunt}").json()["working"] is False
    assert inside.post(f"/api/questions/{aunt}", json={"open": True}).status_code == 200
    assert [p["person_id"] for p in inside.get("/api/questions").json()] == [root, aunt]
    assert aunt in {t.person_id for t in agent.targets()}  # and so is the question of her parents
    assert inside.post(f"/api/questions/{aunt}", json={"open": False}).status_code == 200
    assert aunt not in {t.person_id for t in agent.targets()}


def test_the_screens_decide_a_case(inside: Any) -> None:  # noqa: F811
    start(inside)
    agent = inside.app.state.services.agent
    root = inside.get("/api/people").json()["people"][0]["id"]
    text, reading = family_census()
    line = "Hawthorne, Thomas, head, 38"
    later = {"transcription": f"1880 census, Cedar, Ohio\n{line}", "record_type": "census", "record_date": "1880",
             "record_place": "Cedar, Ohio", "relations": [], "people": [
                 {"id": "1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "38", "quote": line}]}
    for title, said in (("1850 census", {"transcription": text, **reading}), ("1880 census", later)):
        r = inside.post("/api/artifacts/typed", json={"title": title, "reading": said})
        assert r.status_code == 200, r.text
    work(inside)
    assert inside.get("/api/home").json()["waiting"]["answers"] == 2  # where he lived, and his sister
    asked = {q["kind"]: q for q in inside.get(f"/api/questions/{root}").json()["questions"]}
    home, sister = asked["residence"]["answers"][0], asked["siblings"]["answers"][0]
    assert home["text"] == "Lived in Cedar, Ohio, 1880" and asked["residence"]["why_not"]
    assert inside.post(f"/api/questions/{root}/residence", json={"action": "accept", "answer": home["id"]}
                       ).status_code == 200
    assert inside.post(f"/api/questions/{root}/residence", json={"action": "accept", "answer": home["id"]}
                       ).status_code == 422  # already decided
    r = inside.post(f"/api/artifact/{sister['artifact_id']}/people/{sister['id']}", json={
        "person": sister["person"], "relations": [{"type": sister["relation"], "person_id": root}]})
    assert r.status_code == 200, r.text
    work(inside)
    asked = {q["kind"]: q for q in inside.get(f"/api/questions/{root}").json()["questions"]}
    assert asked["residence"]["status"] == asked["siblings"]["status"] == "answered"
    assert asked["siblings"]["known"] == ["Abigail Hawthorne"]
    assert agent.questions()[root][3].kind == "siblings"

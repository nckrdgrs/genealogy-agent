"""The judge's advice on conflicts, the search for records that would settle them, and estimated dates."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate

from genealogy_agent import advice, conflicts, estimates, proposals
from genealogy_agent.connectors.base import Connector, Found, Lead, Query
from genealogy_agent.deductions import Family
from genealogy_agent.llm import NotAvailable
from genealogy_agent.tree import known

DEATH = {"record": "death", "who": "P1", "from": 1905, "to": 1912, "place": "Ohio", "why": "It gives his birth."}


def disputed(world: World, death: str = "1910") -> int:
    """Thomas, with two birth dates and nothing to choose between them."""
    thomas = world.person("Thomas", "Hawthorne", "M", "1839", "Millbrook, Ohio", death=death, root=True)
    with world.db.change("you", "edit", "Another date") as c:
        c.insert("fact", person_id=thomas, type="birth", date="12 March 1842", place="Millbrook, Ohio",
                 source="Family Bible", status="confirmed")
    return thomas


def only(world: World) -> conflicts.Conflict:
    [x] = world.agent.review.conflicts()
    return x


def asked(world: World) -> list[str]:
    return [p for job, p, _ in world.model.prompts if job == "judge" and p.startswith("The question")]


# Advice ---------------------------------------------------------------------------------


def test_the_judge_recommends_and_changes_nothing(world: World) -> None:
    thomas = disputed(world)
    world.model.advice = {"choice": "s2", "justification": "The Bible page is exact.", "leads": []}
    world.run()
    x = only(world)
    given = advice.standing(world.db, x)
    assert given["side_id"] == x.sides[1]["id"] and given["judge"] == "fake-judge"
    [prompt] = asked(world)
    assert "S2. Born 12 March 1842, Millbrook, Ohio\n  Source: Family Bible" in prompt
    assert "S1. Born 1839" in prompt and "typed in without a source" in prompt and "most likely right" in prompt
    assert known(world.db, thomas).birth_year == 1839 and not world.db.value("SELECT sum(set_aside) FROM fact")


@pytest.mark.parametrize("answer", [{}, {"choice": "S9", "justification": "x"}, {"choice": "S1"}, {"choice": None}])
def test_an_unclear_answer_counts_as_unsure(world: World, answer: dict[str, Any]) -> None:
    disputed(world)
    world.model.advice = answer
    world.run()
    given = advice.standing(world.db, only(world))
    assert given["side_id"] == 0 and given["justification"]


def test_the_judge_can_be_asked_again(world: World) -> None:
    disputed(world)
    world.run()
    assert len(asked(world)) == 1
    advice.ask_again(world.db, only(world).key)
    world.run()
    assert len(asked(world)) == 2


def test_no_model_sees_a_source_kept_from_models(world: World) -> None:
    disputed(world)
    text, reading = certificate(father="Amos Hawthorne")
    world.record(text, reading, title="Private paper")
    world.run()
    before = len(asked(world))
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET ai_allowed = 0")
    advice.ask_again(world.db, only(world).key)
    world.run()
    assert len(asked(world)) == before and "No model may see" in world.agent.unadvised[only(world).key]


def test_without_a_judge_the_records_to_look_for_follow_from_the_dates(world: World,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    disputed(world)

    def refuse(*_: Any, **__: Any) -> None:
        raise NotAvailable("No judge is chosen.")

    monkeypatch.setattr(world.model, "check", refuse)
    world.run()
    x = only(world)
    assert asked(world) == [] and world.agent.unadvised == {x.key: "No judge is chosen."}
    [[w]] = advice.wanted(world.db, x, no_judge=True).values()
    assert (w.record, w.low, w.high) == ("birth", 1839, 1842)


def test_someone_who_may_be_living_is_private(world: World) -> None:
    ann = world.person("Ann", "Hawthorne", "F", "1980", root=True)
    with world.db.change("you", "edit", "Another date") as c:
        c.insert("fact", person_id=ann, type="birth", date="1984", status="confirmed")
    world.run()
    assert [private for _, p, private in world.model.prompts if p.startswith("The question")] == [True]


# Records that speak to a conflict -------------------------------------------------------


def test_a_new_record_is_put_to_the_judge_and_can_settle_it(world: World) -> None:
    thomas = disputed(world)
    world.run()
    world.record(*certificate(born="14 March 1842"), title="Death record")
    world.record(*certificate(name="Silas", born="3 May 1851"), title="Someone else")
    world.run()
    # The claim it opened adds its date to the conflict as well, so look at a person with nothing claimed.
    assert "Death record" in asked(world)[-1] and "Someone else" not in asked(world)[-1]
    assert thomas


def silent(born: str, name: str = "Thomas") -> tuple[str, dict[str, Any]]:
    """A burial register entry that names no parents, so it makes no claim."""
    text = f"BURIAL\n{name} Hawthorne, born {born} at Millbrook, Ohio. Buried 1910."
    return text, {"record_type": "burial", "record_date": "1910", "record_place": "Millbrook, Ohio", "people": [
        {"id": "p1", "given": name, "surname": "Hawthorne", "sex": "M", "birth_date": born,
         "birth_place": "Millbrook, Ohio", "quote": f"{name} Hawthorne, born {born}"}], "relations": []}


def test_a_record_that_makes_no_claim_still_speaks_to_the_conflict(world: World) -> None:
    thomas = disputed(world)
    world.run()
    world.record(*silent("12 March 1842"), title="Burial register")
    world.record(*silent("3 May 1870"), title="A stranger")
    world.record(*silent("12 March 1842", "Silas"), title="Another name")
    world.run()
    x = only(world)
    [w] = advice.witnesses(world.db, x)
    assert (w["title"], w["text"]) == ("Burial register", "Born 12 March 1842, Millbrook, Ohio")
    assert len(asked(world)) == 2 and "Burial register (burial, 1910)" in asked(world)[-1]
    advice.use(world.db, x.key, w["reading_id"], "birth")
    assert world.agent.review.conflicts() == [] and known(world.db, thomas).birth_year == 1842
    with pytest.raises(proposals.DecisionError):
        advice.use(world.db, x.key, w["reading_id"], "birth")
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'conflict'"))
    assert only(world).key == x.key


# Looking for them -----------------------------------------------------------------------


class Registers(Connector):
    """Holds burial registers, and can be searched for a named record."""

    id, name, order, interval = "registers", "Registers", 1, 1.0

    def __init__(self) -> None:
        super().__init__()
        self.searched: list[str] = []

    def plan(self, person: Any) -> list[Query]:
        return [Query("usual", f"parents of {person.name}", {})]

    def follow(self, person: Any, wanted: Any) -> list[Query]:
        return [Query(f"judge|{wanted.key}", wanted.title, {})]

    def search(self, query: Query) -> list[Lead]:
        self.searched.append(query.description)
        return [Lead("7", "Burial register")] if query.key != "usual" else []

    def fetch(self, lead: Lead, person: Any) -> Found:
        text, reading = silent("12 March 1842")
        return Found("Burial register", text=text, reading=reading, kind="record")


def test_an_open_conflict_sends_the_agent_looking(world: World) -> None:
    disputed(world)
    registers = world.registry.connectors["registers"] = Registers()
    world.model.advice = {"choice": "unsure", "justification": "Too close.", "leads": [DEATH]}
    world.run()
    assert "Death record of Thomas Hawthorne" in registers.searched
    [w] = advice.witnesses(world.db, only(world))
    assert w["title"] == "Burial register" and len(asked(world)) == 2


def test_only_what_settles_it_is_looked_for_when_parents_are_not_in_question(world: World) -> None:
    child = world.person("Ira", "Hawthorne", "M", "1870", "Millbrook, Ohio", death="1940", root=True)
    uncle = world.person("Silas", "Hawthorne", "M", "1839", "Millbrook, Ohio", death="1910")
    with world.db.change("you", "edit", "Uncle") as c:
        c.insert("kin", a_id=uncle, type="aunt_uncle_of", b_id=child)
        c.insert("fact", person_id=uncle, type="birth", date="1846", status="confirmed")
    registers = world.registry.connectors["registers"] = Registers()
    world.registry.connectors["own-papers"].enabled_by_default = True
    world.model.advice = {"choice": "unsure", "justification": "Too close.", "leads": [DEATH]}
    world.agent.step()  # advised, and nothing searched for yet
    assert [q["label"] for q in world.agent.queue() if q["person_id"] == uncle] != []
    world.run()
    assert "Death record of Silas Hawthorne" in registers.searched
    assert "parents of Silas Hawthorne" not in registers.searched and "parents of Ira Hawthorne" in registers.searched
    [r] = world.db.all("SELECT * FROM request WHERE person_id = ?", uncle)
    assert r["title"] == "Death record of Silas Hawthorne" and r["why"] == DEATH["why"]
    assert not world.db.one("SELECT 1 FROM research WHERE person_id = ?", uncle)  # no case is opened about them


def test_the_living_are_not_looked_for(world: World) -> None:
    disputed(world, death="")
    with world.db.tx() as conn:
        conn.execute("UPDATE person SET living = 'yes'")
    registers = world.registry.connectors["registers"] = Registers()
    world.model.advice = {"choice": "unsure", "justification": "Too close.", "leads": [DEATH]}
    world.run()
    assert registers.searched == []


# Estimates ------------------------------------------------------------------------------


def guesses(world: World, person: int) -> dict[str, str]:
    return {x.type: x.text for x in estimates.find(world.db, Family(world.db)).get(person, [])}


def test_a_birth_is_estimated_from_children_and_marriage(world: World) -> None:
    mother = world.person("Hannah", "Pell", "F")
    father = world.person("Amos", "Hawthorne", "M", "1820", death="1890")
    for name, born in (("Thomas", "1842"), ("Ann", "1860")):
        child = world.person(name, "Hawthorne", birth=born, death="1910")
        world.parent(child, mother, "mother")
        world.parent(child, father, "father")
    assert guesses(world, mother) == {"birth": "1815–1826", "death": "1860 or later"}
    with world.db.change("you", "edit", "Married") as c:
        c.update("couple", world.db.value("SELECT id FROM couple"), date="1838")
    assert guesses(world, mother)["birth"] == "1815–1822"
    [birth, _] = estimates.find(world.db, Family(world.db))[mother]
    assert birth.reasons == ["Ann Hawthorne, their child, was born 1860, and a mother is usually 16 to 45",
                             "They married 1838, usually at 16 or older"]


def test_a_known_date_leaves_nothing_to_estimate(world: World) -> None:
    mother = world.person("Hannah", "Pell", "F", "1820", death="1880")
    child = world.person("Thomas", "Hawthorne", birth="1842", death="1910")
    world.parent(child, mother, "mother")
    assert estimates.find(world.db, Family(world.db)) == {}


def test_a_family_that_does_not_fit_gives_no_estimate(world: World) -> None:
    mother = world.person("Hannah", "Pell", "F", death="1880")
    for name, born in (("Thomas", "1800"), ("Ann", "1870")):
        world.parent(world.person(name, "Hawthorne", birth=born), mother, "mother")
    assert "birth" not in guesses(world, mother)


def test_an_estimate_is_not_built_on_a_claim_or_told_to_a_model(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", root=True)
    world.record(*certificate())
    world.run()
    mother = world.db.value("SELECT parent_id FROM parent_link WHERE role = 'mother' AND status = 'provisional'")
    assert mother and guesses(world, mother) == {} and child
    assert not any("usually" in p for _, p, _ in world.model.prompts)
    assert world.db.value("SELECT count(*) FROM fact WHERE person_id = ?", mother) == 0


def test_the_death_of_someone_who_may_be_living_is_not_estimated(world: World) -> None:
    mother = world.person("Hannah", "Pell", "F")
    world.parent(world.person("Thomas", "Hawthorne", birth="1990"), mother, "mother")
    assert guesses(world, mother) == {"birth": "1945–1974"}

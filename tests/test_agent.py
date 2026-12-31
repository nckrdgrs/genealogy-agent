"""The point of the app: find parents, prove them, and refuse look-alikes."""

from __future__ import annotations

import pytest
from conftest import World, certificate

from genealogy_agent import proposals
from genealogy_agent.connectors.base import Connector, Found, Lead, Query, SourceError
from genealogy_agent.db import UndoError
from genealogy_agent.llm import ModelError
from genealogy_agent.tree import parents, slots


def thomas(world: World) -> int:
    return world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)


def names(world: World) -> set[str]:
    return {f"{p['given']} {p['surname']}".strip() for p in world.db.all("SELECT * FROM person")}


def test_a_certificate_adds_both_parents_as_provisional(world: World) -> None:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    [p] = world.proposals()
    assert p["strength"] == "probable" and p["placed"]  # one record can be mistaken
    assert names(world) == {"Thomas Hawthorne", "Nathaniel Hawthorne", "Hannah Pell"}
    assert {k["status"] for k in parents(world.db, child).values()} == {"provisional"}
    assert [s.state for s in slots(world.db, 1)] == ["settled", "open", "open"]
    proposals.approve(world.db, p["id"])
    assert [s.state for s in slots(world.db, 1)] == ["settled", "settled", "settled"]


def test_the_model_is_never_told_the_parents_already_in_the_tree(world: World) -> None:
    child = thomas(world)
    world.parent(child, world.person("Zebulon", "Hawthorne", "M"), "father")
    world.record(*certificate())
    world.run()
    assert world.model.prompts and not any("Zebulon" in prompt for _, prompt, _ in world.model.prompts)
    [p] = world.proposals()
    assert not p["placed"] and "Zebulon Hawthorne" in p["conflicts"] and p["strength"] == "possible"


def test_a_known_parent_is_found_again_and_becomes_proven(world: World) -> None:
    child = thomas(world)
    father = world.person("Nathaniel", "Hawthorne", "M", "1810")
    world.parent(child, father, "father")
    world.record(*certificate())
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    [p] = world.proposals()
    assert parents(world.db, child)["father"]["parent_id"] == father
    proposals.approve(world.db, p["id"])
    assert parents(world.db, child)["father"]["strength"] == "proven"
    assert len([n for n in names(world) if n.startswith("Nathaniel")]) == 1


@pytest.mark.parametrize("stranger", [
    certificate(born="3 June 1849", father="Amos Hawthorne"),
    certificate(born="1845", place="Cedar County, Iowa", father="Amos Hawthorne"),
    certificate(born="", place="Cedar County, Iowa", father="Amos Hawthorne", kind="marriage", made="1870"),
])
def test_a_same_name_stranger_is_rejected(world: World, stranger: tuple) -> None:
    thomas(world)
    world.record(*stranger)
    world.run()
    assert not world.proposals()
    assert names(world) == {"Thomas Hawthorne"}
    assert world.db.one("SELECT 1 FROM event WHERE kind = 'different'")


def test_the_second_check_can_reject_but_its_doubts_must_quote_the_record(world: World) -> None:
    thomas(world)
    world.model.verdict = {"same_person": "yes", "relationship_shown": True, "argument": "Fine.", "against": [
        {"point": "Invented doubt", "quote": "words that are not there"}]}
    world.record(*certificate())
    world.run()
    [p] = world.proposals()
    assert p["strength"] == "probable"
    proposals.deny(world.db, p["id"])
    world.model.verdict = {"same_person": "no", "argument": "A different man."}
    world.record(*certificate(made="5 May 1910"))
    world.run()
    assert not world.proposals()


def test_an_invented_quote_cannot_prove_a_parent(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    reading["relations"][0]["quote"] = "Father: Somebody Else"
    reading["relations"][1]["quote"] = ""
    world.record(text, reading)
    world.run()
    assert not world.proposals()


def test_a_census_needs_a_second_independent_record(world: World) -> None:
    thomas(world)

    def census(year: str, age: str, page: str) -> tuple:
        text = f"{year} census {page}, Millbrook, Ohio\nHawthorne, Nathaniel, head, 40\nHawthorne, Thomas, son, {age}"
        return text, {
            "record_type": "census", "record_date": year, "record_place": "Millbrook, Ohio",
            "people": [{"id": "1", "given": "Nathaniel", "surname": "Hawthorne", "sex": "M", "age": "40",
                        "quote": "Hawthorne, Nathaniel, head, 40"},
                       {"id": "2", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": age,
                        "quote": f"Hawthorne, Thomas, son, {age}"}],
            "relations": [{"a": "1", "type": "parent_of", "b": "2", "stated": True,
                           "quote": f"Hawthorne, Thomas, son, {age}"}]}

    world.record(*census("1850", "8", "page 3"), title="1850 census")
    world.run()
    assert world.proposals()[0]["strength"] == "probable"
    text, reading = certificate(kind="marriage", made="1865", mother="Hannah Pell")
    world.record(text, reading, title="Marriage")
    world.run()
    [p] = world.proposals()
    assert world.db.value("SELECT count(*) FROM evidence WHERE proposal_id = ?", p["id"]) == 2
    links = parents(world.db, p["child_id"])
    assert links["father"]["strength"] == "proven"
    assert links["mother"]["strength"] == "probable"  # only one record names her


def test_a_reprinted_notice_is_not_a_second_record(world: World) -> None:
    thomas(world)
    text, reading = certificate(kind="obituary")
    world.record(text, reading, kind="newspaper")
    world.record(text + " (reprint)", reading, kind="newspaper")
    world.run()
    [p] = world.proposals()
    assert p["strength"] == "probable"


def test_a_clue_is_shown_but_not_put_in_the_tree(world: World) -> None:
    thomas(world)
    world.record(*certificate(kind="family tree"), kind="clue")
    world.run()
    [p] = world.proposals()
    assert p["strength"] == "possible" and not p["placed"]
    assert names(world) == {"Thomas Hawthorne"}


def test_impossible_ages_are_refused(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    reading["people"][1]["birth_date"] = "1835"
    world.record(f"{text}, born 1835", reading)
    world.run()
    assert not world.proposals()


def test_denying_removes_everything_built_on_the_link_and_is_remembered(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    reading["people"][1] |= {"birth_date": "1810", "birth_place": "Millbrook, Ohio", "death_date": "1875"}
    world.record(text, reading)
    world.run()
    world.record(*certificate("Nathaniel", born="1810", father="Josiah Hawthorne", mother="Ruth Gale", made="1875"))
    world.run()
    assert "Josiah Hawthorne" in names(world)
    first, second = world.proposals()
    with pytest.raises(proposals.DecisionError, match="First decide"):
        proposals.approve(world.db, second["id"])
    proposals.deny(world.db, first["id"], "Wrong Thomas")
    assert names(world) == {"Thomas Hawthorne"}
    world.run()
    assert not world.proposals()  # the same record does not raise it again
    text, reading = certificate(made="4 May 1911", kind="probate")
    world.record(f"To the court of Licking County, in the matter of the estate, its debts and its heirs.\n{text}\n"
                 "Sworn before me, with an inventory of tools, two cows and a clock.", reading)
    world.run()
    [again] = world.proposals()
    assert "rejected" in again["note"] and not again["placed"]
    event = world.db.value("SELECT id FROM event WHERE kind = 'deny'")
    world.db.undo(event)
    assert "Josiah Hawthorne" in names(world)
    assert world.db.value("SELECT count(*) FROM evidence WHERE proposal_id = ?", first["id"]) == 1


def test_undo_an_approval_and_refuse_when_something_depends_on_it(world: World) -> None:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    [p] = world.proposals()
    proposals.approve(world.db, p["id"], {"father_given": "Nathan"})
    assert "Nathan Hawthorne" in names(world)
    event = world.db.value("SELECT id FROM event WHERE kind = 'approve'")
    father = parents(world.db, child)["father"]["parent_id"]
    with world.db.change("you", "edit", "Changed the name") as c:
        c.update("person", father, given="Nat")
    with pytest.raises(UndoError):
        world.db.undo(event)
    world.db.undo(world.db.value("SELECT max(id) FROM event"))
    world.db.undo(event)
    assert "Nathaniel Hawthorne" in names(world)
    assert world.proposals()[0]["status"] == "pending"


def test_research_stops_one_generation_past_an_unapproved_link(world: World) -> None:
    thomas(world)
    chain = [("Thomas", "12 March 1842", "Nathaniel", "1810", "1910"), ("Nathaniel", "1810", "Josiah", "1780", "1875"),
             ("Josiah", "1780", "Enoch", "1750", "1850")]
    for name, born, father, father_born, made in chain:
        text, reading = certificate(name, born=born, father=f"{father} Hawthorne", made=made)
        reading["people"][1] |= {"birth_date": father_born, "birth_place": "Millbrook, Ohio"}
        world.record(text, reading)
    world.run()
    assert "Josiah Hawthorne" in names(world) and "Enoch Hawthorne" not in names(world)
    proposals.approve(world.db, world.proposals()[0]["id"])
    world.run()
    assert "Enoch Hawthorne" in names(world)


def test_correcting_a_reading_replaces_what_it_proved(world: World) -> None:
    thomas(world)
    doc = world.record(*certificate(father="Nathaniel Hawthorn"))
    world.run()
    from genealogy_agent.reading import Reading, save

    reading = world.db.one("SELECT * FROM reading WHERE artifact_id = ?", doc)
    text, fixed = certificate(father="Nehemiah Hawthorne")
    with world.db.change("you", "check", "Checked") as c:
        proposals.withdraw_reading(world.db, c, reading["id"])
        save(c.conn, doc, Reading.model_validate({"transcription": text, **fixed}), "", checked=True,
             reading_id=reading["id"])
    assert names(world) == {"Thomas Hawthorne"}
    world.run()
    assert "Nehemiah Hawthorne" in names(world) and "Nathaniel Hawthorn" not in names(world)


class Shelf(Connector):
    id, name, interval = "shelf", "Test shelf", 1.0

    def __init__(self) -> None:
        super().__init__()
        self.searches: list[str] = []
        self.fail = False

    def plan(self, person):
        return [Query(f"{person.given}-{n}", f"{person.name} try {n}", {}) for n in range(3)]

    def search(self, query):
        if self.fail:
            raise SourceError("down")
        self.searches.append(query.key)
        return [Lead("x1", "Death record")] if query.key == "Thomas-1" else []

    def fetch(self, lead, person):
        text, reading = certificate()
        return Found("Death record", text=text, reading={"transcription": text, **reading})


def test_searches_find_a_record_and_dead_ends_are_not_repeated(world: World) -> None:
    thomas(world)
    shelf = Shelf()
    world.registry.add(shelf)
    world.run()
    assert "Nathaniel Hawthorne" in names(world)
    assert len(shelf.searches) == len(set(shelf.searches))
    before = len(shelf.searches)
    world.run()
    assert len(shelf.searches) == before


def test_a_source_that_is_down_is_retried_later(world: World) -> None:
    from datetime import timedelta

    thomas(world)
    shelf = Shelf()
    shelf.fail = True
    world.registry.connectors["own-papers"].enabled_by_default = True
    world.registry.connectors["find-a-grave"].enabled_by_default = True
    world.registry.add(shelf)
    world.run()
    assert not world.db.one("SELECT 1 FROM search")
    assert world.db.one("SELECT 1 FROM request")  # the outage does not hold up what the user can look for
    shelf.fail = False
    world.time += timedelta(days=1)
    world.run()
    assert "Nathaniel Hawthorne" in names(world)


def test_one_search_that_keeps_failing_does_not_block_the_others(world: World) -> None:
    from datetime import timedelta

    class Slow(Shelf):
        def search(self, query):
            if query.key == "Thomas-0":
                raise SourceError("timed out")
            return super().search(query)

    thomas(world)
    world.registry.add(Slow())
    world.run()
    world.time += timedelta(days=1)
    world.run()
    assert "Nathaniel Hawthorne" in names(world)


def test_living_people_are_never_searched_for(world: World) -> None:
    world.person("Avery", "Hawthorne", birth="1990", root=True)
    shelf = Shelf()
    world.registry.add(shelf)
    world.registry.connectors["own-papers"].enabled_by_default = True
    world.registry.connectors["familysearch"].enabled_by_default = True
    world.run()
    assert shelf.searches == []
    assert [r["source"] for r in world.db.all("SELECT * FROM request")] == ["own-papers"]


def test_requests_are_few_and_lines_end_as_unresolved(world: World) -> None:
    pid = thomas(world)
    for name in ("own-papers", "familysearch", "find-a-grave", "ancestry"):
        world.registry.connectors[name].enabled_by_default = True
    world.run()
    assert world.db.value("SELECT count(*) FROM request WHERE status = 'open'") == 2
    for _ in range(3):
        with world.db.tx() as conn:
            conn.execute("UPDATE request SET status = 'nothing'")
        world.run()
    assert world.db.value("SELECT state FROM research WHERE person_id = ?", pid) == "unresolved"


def test_a_model_outage_loses_nothing(world: World) -> None:
    from datetime import timedelta

    thomas(world)
    doc = world.record(*certificate())
    world.model.error = ModelError("not reachable", temporary=True)
    world.run()
    assert world.db.one("SELECT * FROM artifact WHERE id = ?", doc)["status"] == "new"
    assert world.agent.blockers
    world.model.error = None
    world.time += timedelta(hours=2)
    world.run()
    assert "Nathaniel Hawthorne" in names(world)


def test_an_unreadable_record_is_set_aside(world: World) -> None:
    thomas(world)
    doc = world.record(*certificate())
    world.model.error = ModelError("nonsense")
    world.run()
    row = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
    assert row["status"] == "failed" and row["attempts"] == 4


def test_records_no_model_may_see_are_compared_without_one(world: World) -> None:
    from genealogy_agent.reading import Reading, save

    thomas(world)
    text, reading = certificate()
    with world.db.change("you", "artifact", "Typed") as c:
        doc, _ = world.library.add(c, text.encode(), "FamilySearch death record", ai_allowed=False)
        save(c.conn, doc, Reading.model_validate({"transcription": text, **reading}), "you", checked=True)
    world.run()
    assert world.model.prompts == []
    assert world.proposals()[0]["strength"] == "probable"


def test_a_mothers_married_name_is_not_taken_for_her_maiden_name(world: World) -> None:
    child = thomas(world)
    world.record(*certificate(mother="Hannah Hawthorne"))
    world.run()
    mother = world.db.one("SELECT * FROM person WHERE id = ?", parents(world.db, child)["mother"]["parent_id"])
    assert (mother["given"], mother["surname"]) == ("Hannah", "")
    text, reading = certificate(kind="baptism", made="April 1842")
    world.record(text, reading)
    world.run()
    [p] = world.proposals()
    assert p["mother_surname"] == "Pell"


@pytest.mark.parametrize(("kind", "made", "fits"), [
    ("marriage", "21 June 1919", False), ("census", "1920", False), ("marriage", "1911", True),  # a year of slack
    ("birth", "1919", True), ("probate", "1919", True)])  # registered late, or settled long after
def test_the_dead_do_not_marry(world: World, kind: str, made: str, fits: bool) -> None:
    """Even a model that believes everything cannot make a record of someone else's life into proof."""
    world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", death="1910", root=True)
    world.record(*certificate(kind=kind, made=made))
    world.run()
    assert bool(world.proposals()) is fits
    if not fits:
        assert "died in 1910" in world.db.value("SELECT detail FROM comparison WHERE outcome = 'different'")


def test_a_father_may_be_named_in_a_marriage_after_his_death(world: World) -> None:
    father = world.person("Nathaniel", "Hawthorne", "M", "1810", "Millbrook, Ohio", death="1850", root=True)
    world.record(*certificate(kind="marriage", made="1868"))
    world.run()
    assert world.db.value("SELECT outcome FROM comparison WHERE person_id = ?", father) != "different"


@pytest.mark.parametrize(("made", "strength"), [("13 January 1842", "probable"), ("20 March 1842", "proven")])
def test_a_baptism_weeks_before_the_birth_counts_against_it(world: World, made: str, strength: str) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 March 1842", "Millbrook, Ohio", root=True)
    world.record(*certificate(kind="baptism", made=made))
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    [claim] = world.proposals()
    early = any("before the day" in r["against"] for r in world.db.all("SELECT against FROM evidence"))
    assert early is (made.startswith("13")) and claim["strength"] == strength

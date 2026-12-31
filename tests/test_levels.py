"""How surely a record is about the person, and how far that lets it prove anything."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import court, proposals, reopen
from genealogy_agent.places import town
from genealogy_agent.tree import parents


@pytest.mark.parametrize(("place", "narrow"), [
    ("Harlow, Penfold County, Ohio", "harlow"), ("Harlow, Penfold, Ohio", "harlow"), ("Harlow, Ohio", "harlow"),
    ("Harlow", "harlow"), ("Penfold County, Ohio", ""), ("Ohio", ""), ("New York", ""), ("England", ""),
    ("New York City, New York", "new york city"), ("Posen, Prussia", "posen"), ("", "")])
def test_a_town_is_told_from_what_is_wider(place: str, narrow: str) -> None:
    assert town(place) == narrow


@pytest.mark.parametrize(("known", "level"), [
    (("12 Mar 1842", "Millbrook, Ohio"), "strong"), (("1842", "Millbrook, Ohio"), "moderate"),
    (("12 Mar 1842", "Ohio"), "moderate"), (("1842", "Ohio"), "weak")])
def test_the_level_goes_by_what_few_others_share(world: World, known: tuple[str, str], level: str) -> None:
    world.person("Thomas", "Hawthorne", "M", *known, root=True)
    world.record(*certificate())
    world.run()
    assert world.db.value("SELECT level FROM evidence") == level
    [claim] = world.proposals()
    assert (claim["strength"], claim["placed"]) == (("possible", 0) if level == "weak" else ("probable", 1))
    assert ("fits others of that name" in claim["argument"]) is (level == "weak")


def test_another_day_of_birth_in_the_same_year_speaks_against_it(world: World) -> None:
    thomas(world)
    world.record(*certificate(born="5 September 1842"))
    world.run()
    assert "The day of birth differs" in world.db.value("SELECT against FROM evidence")


def test_your_word_that_a_record_is_about_them_makes_it_sure(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "1842", "Ohio", root=True)
    text, reading = certificate()
    with world.db.change("you", "artifact", "Added") as c:
        doc, _ = world.library.add(c, text.encode(), "Certificate")
        from genealogy_agent.reading import Reading, save

        save(c.conn, doc, Reading.model_validate({"transcription": text, **reading}), "model")
        c.conn.execute("UPDATE artifact SET status = 'read'")
        c.insert("record_link", person_id=child, record_person_id=c.conn.execute(
            "SELECT id FROM record_person WHERE given = 'Thomas'").fetchone()[0])
    world.run()
    assert world.db.value("SELECT level FROM evidence") == "strong"


def test_each_parent_goes_by_what_is_stated_of_them(world: World) -> None:
    child = thomas(world)
    text, reading = certificate()
    reading["relations"][1]["stated"] = False
    world.record(text, reading)
    world.run()
    rows = proposals.claim_rows(world.db, world.proposals()[0]["id"])
    assert proposals.by_role(rows, []) == {"father": "probable", "mother": "possible"}
    assert parents(world.db, child).keys() <= {"father", "mother"}


def older(world: World, **known: Any) -> int:
    """A claim whose record was weighed before there were levels."""
    child = world.person("Thomas", "Hawthorne", "M", root=True, **known)
    world.record(*certificate())
    world.run()
    with world.db.tx() as conn:
        conn.execute("UPDATE evidence SET level = ''")
        conn.execute("UPDATE proposal SET strength = 'proven', placed = 1")
    return child


def test_earlier_claims_are_weighed_again_without_a_model(world: World) -> None:
    older(world, birth="1842", place="Ohio")
    asked = len(world.model.prompts)
    world.run()
    assert world.db.value("SELECT level FROM evidence") == "weak" and len(world.model.prompts) == asked
    [claim] = world.proposals()
    assert (claim["strength"], claim["placed"]) == ("possible", 0)


def test_what_you_approved_stays_and_a_doubt_tells_you(world: World) -> None:
    child = world.person("Thomas", "Hawthorne", "M", "1842", "Ohio", root=True)
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    with world.db.tx() as conn:  # as it was before there were levels
        conn.execute("UPDATE proposal SET strength = 'proven'")
    proposals.approve(world.db, claim["id"])
    with world.db.tx() as conn:
        conn.execute("UPDATE proposal SET strength = 'proven'")
        conn.execute("UPDATE change SET after = json_set(after, '$.strength', 'proven') WHERE tbl = 'proposal'")
    approval = world.db.value("SELECT id FROM event WHERE kind = 'approve'")
    before = [dict(r) for r in world.db.all("SELECT * FROM parent_link")]
    with world.db.tx() as conn:
        conn.execute("UPDATE evidence SET level = ''")
    world.run()
    assert [dict(r) for r in world.db.all("SELECT * FROM parent_link")] == before
    assert reopen.waiting(world.db) == [child]
    assert "fits others of that name" in (reopen.standing(world.db, claim["id"]) or {})["reasons"][0]
    world.db.undo(approval)
    assert len(world.proposals()) == 1


def test_what_keeps_it_from_being_proven_is_told() -> None:
    def row(n: int, level: str, stated: int = 1, kind: str = "marriage") -> dict[str, Any]:
        return {"doc_id": n, "level": level, "stated": stated, "kind": "record", "record_type": kind, "verdict": "yes",
                "checked": 0, "against": "[]", "supports": '["a", "b"]', "sibling": "", "informant": "",
                "transcription": f"{kind} {n}", "record_place": "", "record_date": ""}

    one, two = row(1, "strong"), row(2, "moderate", 0, "death")
    assert court.assess([one], []) == "probable" and "second independent record" in court.lacking([one])
    assert court.assess([one, two], []) == "proven" and not court.lacking([one, two])
    assert court.assess([one, row(2, "weak")], []) == "probable"
    assert court.assess([two], []) == "possible"
    assert court.assess([row(1, "moderate"), two], []) == "probable"

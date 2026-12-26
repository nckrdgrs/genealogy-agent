"""Learning from corrected depositions."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate
from test_look import scan

from genealogy_agent import corrections
from genealogy_agent.reading import Reading


def corrected(world: World, was: str, right: str, living: bool = False) -> None:
    text, reading = certificate(surname=was)
    doc = scan(world, reading, text)
    world.run()
    rid = world.db.value("SELECT max(id) FROM reading")
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET mentions_living = ? WHERE id = ?", (living, doc))
        conn.execute("UPDATE artifact SET sha256 = ? WHERE id = ?", (f"x{doc}", doc))
        people: list[dict[str, Any]] = [
            {**dict(r), "id": str(r["id"]), "was": str(r["id"])} | ({"surname": right} if r["surname"] == was else {})
            for r in conn.execute("SELECT * FROM record_person WHERE reading_id = ?", (rid,))]
        corrections.note(conn, rid, Reading.model_validate({"record_type": "death", "people": people}))


def test_letters_confused_twice_are_told_and_no_name_is(world: World) -> None:
    corrected(world, "Haurthorne", "Hawrthorne")
    assert corrections.lessons(world.db, "death") == ""
    corrected(world, "Hauley", "Hawley")
    told = corrections.lessons(world.db, "death")
    assert "“w” was read as “u”" in told and "aw" not in told.replace("was", "") and "orne" not in told
    text, reading = certificate(surname="Reed")
    scan(world, reading, text)
    world.run()
    assert "“w” was read as “u”" in [p for purpose, p, _ in world.model.prompts if purpose == "read"][-1]


def test_nothing_is_kept_about_the_living(world: World) -> None:
    corrected(world, "Hauley", "Hawley", living=True)
    assert corrections.count(world.db) == {"corrections": 0, "lessons": []}


@pytest.mark.parametrize(("was", "right", "found"), [
    ("Haurley", "Hawrley", [("u", "w")]), ("Reed", "Pickering", []), ("", "Reed", []), ("Reed", "Reed", [])])
def test_letters(was: str, right: str, found: list[tuple[str, str]]) -> None:
    assert corrections.letters(was, right) == found

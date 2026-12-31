"""Spellings learned from the records found."""

from __future__ import annotations

from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import spellings
from genealogy_agent.tree import known


def test_a_spelling_on_a_good_record_is_searched_for(world: World) -> None:
    child = thomas(world)
    assert not spellings.learned(world.db, known(world.db, child))
    text, reading = certificate(surname="Hawthorn", father="Nathaniel Hawthorn")
    world.record(text, reading)
    world.run()
    assert world.proposals()[0]["strength"] == "probable"
    [other] = spellings.learned(world.db, known(world.db, child))
    assert (other.given, other.surname) == ("Thomas", "Hawthorn")

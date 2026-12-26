"""Places as they were called at the time."""

from __future__ import annotations

import pytest
from conftest import World, certificate
from test_agent import thomas

from genealogy_agent.conflicts import places_differ
from genealogy_agent.matching import place_words
from genealogy_agent.places import explain, states


@pytest.mark.parametrize(("ours", "theirs", "year", "fits"), [
    ("Wheeling, West Virginia", "Ohio County, Virginia", 1850, True),
    ("Wheeling, West Virginia", "Richmond, Virginia", 1900, False),
    ("Fargo, North Dakota", "Dakota Territory", 1880, True),
    ("Posen, Germany", "Poznań, Poland", 1890, True),
    ("Ontario", "Canada West", None, True),
    ("Ohio", "Virginia", 1850, False),
])
def test_former_names(ours: str, theirs: str, year: int | None, fits: bool) -> None:
    assert bool(explain([ours], theirs, year)) is fits is bool(explain([theirs], ours, year))
    assert not (fits and places_differ(ours, theirs, year))


def test_states_that_share_a_word_are_not_the_same_place() -> None:
    assert not place_words("New York") & place_words("New Jersey")
    assert not place_words("West Virginia") & place_words("Virginia")
    assert states(["Bismarck, Dakota Territory", "New York"]) == ["north dakota", "south dakota", "new york"]


def test_a_record_from_before_the_state_was_made_still_fits(world: World) -> None:
    child = thomas(world)
    with world.db.change("you", "edit", "Moved") as c:
        for f in world.db.all("SELECT id FROM fact WHERE person_id = ? AND place != ''", child):
            c.update("fact", f["id"], place="Wheeling, West Virginia")
    text, reading = certificate()
    text, reading = text.replace("Ohio", "Virginia"), _swap(reading)
    world.record(text, reading)
    world.run()
    [e] = world.db.all("SELECT supports, against FROM evidence")
    assert "West Virginia was Virginia, or part of it, until 1863" in e["supports"]


def _swap(value: object) -> object:
    if isinstance(value, dict):
        return {k: _swap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_swap(v) for v in value]
    return value.replace("Ohio", "Virginia") if isinstance(value, str) else value

"""Someone who seems to live in two towns at once."""

from __future__ import annotations

import pytest
from conftest import World

from genealogy_agent import advice
from genealogy_agent.conflicts import Conflict, far_apart, find, settle


@pytest.mark.parametrize(("a", "b", "apart"), [
    ("Millbrook, Ohio", "Dayton, Ohio", True), ("Millbrook, Ohio", "Albany, New York", True),
    ("Leiden, Netherlands", "Delft, Netherlands", True), ("Leiden, Netherlands", "Dayton, Ohio, United States", True),
    ("12 Mill Road, Millbrook, Ohio", "9 Oak Street, Millbrook, Ohio", False),
    ("12 Mill Road, Millbrook, Ohio", "Dayton, Ohio", True), ("Ward 3, Millbrook, Ohio", "Millbrook, Ohio", False),
    ("Harlem, Manhattan, New York City, New York, United States", "Flatbush, Brooklyn, New York City, New York", False),
    ("Millbrook, Ohio", "Ohio", False), ("Millbrook, Ohio", "Ohio, United States", False),
    ("Millbrook, Ohio", "", False),
    ("Mill Road", "Oak Street", False), ("Millbrook, Greene, Ohio", "Xenia, Greene, Ohio", False)])
def test_only_clearly_different_towns_count(a: str, b: str, apart: bool) -> None:
    assert far_apart(a, b) is far_apart(b, a) is apart


def homes(world: World, *found: tuple[str, str]) -> list[Conflict]:
    pid = world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", root=True)
    with world.db.change("you", "edit", "Homes") as c:
        for date, place in found:
            c.insert("fact", person_id=pid, type="residence", date=date, place=place, status="confirmed",
                     source=f"Record of {place}")
    return [x for x in find(world.db, None) if x.kind == "homes"]


@pytest.mark.parametrize(("first", "second", "clash"), [
    ("1 June 1880", "1 June 1880", True), ("1 June 1880", "2 June 1880", True), ("1 June 1880", "3 June 1880", False),
    ("1880", "1880", False), ("June 1880", "1 June 1880", False), ("1 June 1880", "1 June 1900", False),
    ("bef 1 June 1880", "1 June 1880", False)])
def test_only_the_same_day_or_the_next(world: World, first: str, second: str, clash: bool) -> None:
    assert bool(homes(world, (first, "Millbrook, Ohio"), (second, "Dayton, Ohio"))) is clash


def test_settling_it(world: World) -> None:
    [x] = homes(world, ("1 June 1880", "Millbrook, Ohio"), ("1 June 1880", "Dayton, Ohio"))
    assert x.title == "Where did Thomas Hawthorne live on 1 June 1880?" and x.kind in advice.ADVISED
    assert [s["source"] for s in x.sides] == ["Record of Millbrook, Ohio", "Record of Dayton, Ohio"]
    settle(world.db, x.key, "wrong", kind="fact", side_id=x.sides[1]["id"])
    assert not [y for y in find(world.db, None) if y.kind == "homes"]


def test_two_homes_in_one_record_are_no_conflict(world: World) -> None:
    line = "Thomas Hawthorne, aged 38, Millbrook, Ohio"
    world.record(f"CENSUS 1880\n{line}", {
        "record_type": "census", "record_date": "1 June 1880", "record_place": "Millbrook, Ohio", "relations": [],
        "people": [{"id": "p1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "38", "quote": line}]})
    world.run()
    homes(world)
    with world.db.change("you", "edit", "Homes") as c:
        for place in ("Millbrook, Ohio", "Dayton, Ohio"):
            c.insert("fact", person_id=1, type="residence", date="1 June 1880", place=place, status="confirmed",
                     record_person_id=world.db.value("SELECT max(id) FROM record_person"))
    assert not [x for x in find(world.db, None) if x.kind == "homes"]


def test_the_agent_says_which_home_it_believes(world: World) -> None:
    [x] = homes(world, ("1 June 1880", "Millbrook, Ohio"), ("1 June 1880", "Dayton, Ohio"))
    world.model.advice = {"choice": "S2", "justification": "It is about someone else.", "leads": []}
    world.run()
    given = advice.standing(world.db, x)
    assert given and given["side_id"] == x.sides[1]["id"]

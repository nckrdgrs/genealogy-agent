"""Dating the facts that older versions took from records without a date."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World

from genealogy_agent import timing
from genealogy_agent.conflicts import find


def record(world: World, *details: dict[str, str]) -> int:
    """A census that names Thomas, with these details. Gives his entry in it."""
    line = "Thomas Hawthorne, aged 32, Millbrook, Ohio"
    world.record("\n".join(["CENSUS 1950", line, *(f"{d['label']}: {d['value']}" for d in details)]), {
        "record_type": "census", "record_date": "6 April 1950", "record_place": "Millbrook, Ohio", "relations": [],
        "people": [{"id": "p1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": "32", "quote": line}],
        "details": [{"about": "p1", "quote": f"{d['label']}: {d['value']}", **d} for d in details]})
    world.run()
    return world.db.value("SELECT max(id) FROM record_person")


def put(world: World, kind: str, value: str, entry: int | None = None, **more: str) -> int:
    with world.db.change("you", "answer", "Accepted") as c:
        return c.insert("fact", person_id=1, type=kind, value=value, status="confirmed", record_person_id=entry, **more)


def fact(world: World, fact_id: int) -> tuple[str, str]:
    f = world.db.one("SELECT * FROM fact WHERE id = ?", fact_id)
    assert f
    return f["date"], f["value"]


MOVED = {"type": "immigration", "label": "Immigration year", "value": "1925"}
SERVED = {"type": "military", "label": "Veteran", "value": "Yes"}


@pytest.fixture
def thomas(world: World) -> World:
    world.person("Thomas", "Hawthorne", "M", "1918", "Millbrook, Ohio", root=True)
    return world


def test_old_facts_from_records_get_their_dates_once(thomas: World) -> None:
    entry = record(thomas, MOVED, SERVED)
    moved, served = put(thomas, "immigration", "1925", entry), put(thomas, "military", "Yes", entry)
    typed, changed = put(thomas, "military", "Yes"), put(thomas, "military", "My own words", entry)
    assert timing.date_old_facts(thomas.db) == 2
    assert fact(thomas, moved) == ("1925", "") and fact(thomas, served) == ("bef 6 April 1950", "Veteran: yes")
    assert fact(thomas, typed) == ("", "Yes") and fact(thomas, changed) == ("", "My own words")
    event = thomas.db.one("SELECT * FROM event ORDER BY id DESC")
    assert event and event["message"] == "Dated 2 facts by the records they came from" and event["actor"] == "app"

    later = put(thomas, "immigration", "1925", entry)
    assert timing.date_old_facts(thomas.db) == 0 and fact(thomas, later) == ("", "1925")
    thomas.db.undo(event["id"])
    assert fact(thomas, moved) == ("", "1925")
    assert timing.date_old_facts(thomas.db) == 0  # what the user took back stays so


def test_nothing_to_date_leaves_no_trace(thomas: World) -> None:
    before = thomas.db.value("SELECT count(*) FROM event")
    assert timing.date_old_facts(thomas.db) == 0
    assert thomas.db.value("SELECT count(*) FROM event") == before and thomas.db.get(timing.DONE)


@pytest.mark.parametrize(("year", "clash"), [("1925", False), ("1890", True)])
def test_a_year_given_as_a_detail_is_checked_against_the_birth(thomas: World, year: str, clash: bool) -> None:
    """Without its date, a move from before someone was born went unnoticed."""
    entry = record(thomas, {**MOVED, "value": year})
    put(thomas, "immigration", year, entry)
    assert not [x for x in find(thomas.db, None) if x.kind == "order"]
    timing.date_old_facts(thomas.db)
    found: list[Any] = [x for x in find(thomas.db, None) if x.kind == "order"]
    assert [x.detail for x in found] == (["This immigration is from before the birth."] if clash else [])

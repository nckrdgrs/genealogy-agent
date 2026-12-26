"""Following a family from one census to the next."""

from __future__ import annotations

from typing import Any

from conftest import World

from genealogy_agent import households, relatives

FAMILY = [("Silas", "M", 40), ("Mary", "F", 37), ("Amos", "M", 5), ("Clara", "F", 8)]
OLDER = [("Silas", "M", 51), ("Mary", "F", 46), ("Amos", "M", 15), ("Ruth", "F", 6)]
NEIGHBORS = [("Jacob", "M", 44), ("Susan", "F", 41), ("Amos", "M", 15), ("Philip", "M", 12)]


def census(year: int, household: list[tuple[str, str, int]], place: str = "Garnet, Ohio") -> tuple[str, dict[str, Any]]:
    """A page of one household: the parents first, then their children."""
    lines = [f"{given} Reed {age}" for given, _, age in household]
    people = [{"id": f"p{n}", "given": given, "surname": "Reed", "sex": sex, "age": str(age), "quote": lines[n]}
              for n, (given, sex, age) in enumerate(household)]
    return f"CENSUS {year} {place}\n" + "\n".join(lines), {
        "record_type": "census", "record_date": str(year), "record_place": place, "people": people,
        "relations": [{"a": f"p{a}", "type": "parent_of", "b": f"p{b}", "stated": True, "quote": lines[b]}
                      for a in (0, 1) for b in range(2, len(household))]}


def evidence(world: World) -> list[Any]:
    return world.db.all("SELECT e.*, a.title FROM evidence e JOIN reading r ON r.id = e.reading_id "
                        "JOIN artifact a ON a.id = r.artifact_id ORDER BY a.title")


def test_a_family_ten_years_apart_fits(world: World) -> None:
    world.person("Amos", "Reed", "M", "1855", "Garnet, Ohio", root=True)
    world.record(*census(1860, FAMILY), title="1860 census")
    world.record(*census(1870, OLDER, "Penfold, Ohio"), title="1870 census")
    world.run()
    assert "The household fits: Silas and Mary are also in 1860 census (1860)" in evidence(world)[1]["supports"]


def test_a_neighbors_family_does_not(world: World) -> None:
    world.person("Amos", "Reed", "M", "1855", "Garnet, Ohio", root=True)
    world.record(*census(1860, FAMILY), title="1860 census")
    world.record(*census(1870, NEIGHBORS), title="1870 census")
    world.run()
    second = evidence(world)[1]
    assert "household fits" not in second["supports"] and "Nobody else in this household" in second["against"]


def test_a_page_too_vague_by_itself_is_looked_at_again(world: World) -> None:
    """Nothing but a name is known of Amos, until the user says one census page is him."""
    pid = world.person("Amos", "Reed", "M", root=True)
    world.record(*census(1870, OLDER), title="1870 census")
    world.record(*census(1860, FAMILY), title="1860 census")
    world.run()
    assert not evidence(world)
    with world.db.change("you", "edit", "Linked") as c:
        amos = world.db.value("SELECT rp.id FROM record_person rp JOIN reading r ON r.id = rp.reading_id "
                              "WHERE rp.given = 'Amos' AND r.record_date = '1860'")
        relatives.identify(world.db, c, amos, pid)
    world.run()
    assert [e["title"] for e in evidence(world)] == ["1860 census", "1870 census"]


def test_only_a_census_has_households(world: World) -> None:
    text, reading = census(1860, FAMILY)
    world.person("Amos", "Reed", "M", "1855", "Garnet, Ohio", root=True)
    world.record(text, {**reading, "record_type": "obituary"})
    world.run()
    assert households.of(world.db, 1) is None and households.of(world.db, 99) is None

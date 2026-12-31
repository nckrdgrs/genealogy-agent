"""Knowing which records exist."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import World

from genealogy_agent import atlas, coverage
from genealogy_agent.connectors.base import Connector
from genealogy_agent.court import Wanted
from genealogy_agent.names import fold
from genealogy_agent.tree import known


def wanted(record: str, year: int, place: str = "") -> Wanted:
    return Wanted(record, "person", "Thomas", "Hawthorne", year, year, place, "It may name his parents.")


def test_a_birth_from_before_the_registers_becomes_a_baptism() -> None:
    [found] = coverage.possible([wanted("birth", 1842)], ["Millbrook, Ohio"])
    assert found.record == "baptism" and "before 1856" in found.why and found.why.endswith("name his parents.")
    [found] = coverage.possible([wanted("death", 1830, "Leeds, England")], ["Ohio"])
    assert found.record == "burial"


def test_what_may_exist_is_still_sought() -> None:
    for w, places in ((wanted("birth", 1870), ["Ohio"]), (wanted("birth", 1842), ["Millbrook"]),
                      (wanted("birth", 1742), ["Salem, Massachusetts"]),
                      (wanted("birth", 1842), ["Ohio", "Vermont"]), (wanted("marriage", 1820), ["Ohio"])):
        assert coverage.possible([w], places) == [w]


def test_the_lost_census_is_not_sought_and_nothing_is_asked_twice() -> None:
    assert not coverage.possible([wanted("census", 1890)], ["Ohio"])
    assert len(coverage.possible([wanted("birth", 1842), wanted("baptism", 1842)], ["Ohio"])) == 1


def test_the_case_review_is_told() -> None:
    first, second = coverage.told(["Millbrook, Ohio"])
    assert "Ohio: official births and deaths from 1856 at the earliest, in every county only from about 1908" in first
    assert "1890 is lost" in second
    assert not coverage.told(["Amsterdam"])


def test_every_country_says_where_its_facts_come_from() -> None:
    assert len(atlas.world()) >= 13 and sum(c.home for c in atlas.world().values()) == 1
    for c in atlas.world().values():
        assert c.basis and c.forms == [fold(x) for x in c.forms], c.name
        for kept in (c.birth, c.death, *(k for p in c.part for k in (p.birth, p.death))):
            assert kept is None or not kept[1] or 1500 < kept[0] <= kept[1] < 2000, c.name


@pytest.mark.parametrize(("place", "year", "looked_for"), [
    ("Leiden, Netherlands", 1842, ["birth"]), ("Leiden, Netherlands", 1780, ["baptism"]),
    ("Bergen, Norway", 1842, ["baptism"]), ("Graz, Austria", 1842, ["baptism"]),
    ("Posen, Prussia", 1842, ["birth", "baptism"]), ("Posen, Prussia", 1890, ["birth"]),
    ("Perth, Ontario, Canada", 1860, ["baptism"]), ("Perth, Western Australia, Australia", 1845, ["birth"]),
    ("Sydney, New South Wales, Australia", 1845, ["baptism"]), ("Winnipeg, Manitoba, Canada", 1842, ["birth"])])
def test_what_to_look_for_goes_by_the_place_and_the_time(place: str, year: int, looked_for: list[str]) -> None:
    assert [w.record for w in coverage.possible([wanted("birth", year)], [place])] == looked_for


def test_the_censuses_of_each_country_are_known() -> None:
    assert coverage.census_years(["Ohio"])[:3] == [1850, 1860, 1870] and 1890 not in coverage.census_years(["Ohio"])
    assert coverage.census_years(["Cork, Ireland"]) == [1901, 1911, 1926] and not coverage.census_years(["Leiden"])
    assert (coverage.last_census("Ohio"), coverage.last_census("Quebec, Canada")) == (1950, 1931)


@pytest.fixture
def ruritania(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A country that no code knows, from a file alone."""
    (tmp_path / "ruritania.toml").write_text('name = "Ruritania"\nforms = ["ruritania"]\nbirth = [1850, 1850]\n'
                                             'death = [1850, 1850]\nkeeper = "the Royal Archive"\nbasis = ["A novel"]\n'
                                             "[census]\nyears = [1880]\nnames_from = 1880\n")
    known = atlas.world() | atlas.read(tmp_path)
    monkeypatch.setattr(atlas, "world", lambda: known)


class Strelsau(Connector):
    id = "strelsau"
    name = "Strelsau registers"
    records = ("birth", "baptism")
    places = ("ruritania",)
    years = (1800, 1870)


def told(world: World, person: int) -> dict[str, tuple[list[str], bool]]:
    return {n.record: (n.agent, n.missing) for n in coverage.needs(known(world.db, person), world.registry)}


def test_a_new_country_is_routed_from_its_file_alone(world: World, ruritania: None) -> None:
    person = world.person("Rudolf", "Elphberg", "M", "1842", "Strelsau, Ruritania", "1900", root=True)
    assert told(world, person) == {"baptism": ([], True), "marriage": ([], True), "death": ([], True)}
    assert "Ask the Royal Archive" in coverage.not_here(coverage.needs(known(world.db, person), world.registry))
    world.registry.add(Strelsau())
    assert told(world, person)["baptism"] == (["Strelsau registers"], False)
    child = world.person("Flavia", "Elphberg", "F", "1872", "Strelsau, Ruritania")
    assert told(world, child) == {"birth": ([], True), "marriage": ([], True), "census": ([], True)}


def test_two_countries_are_routed_to_their_own_sources(world: World) -> None:
    for c in world.registry.connectors.values():
        c.enabled_by_default = True
    dutch = world.person("Pieter", "Voorbeeld", "M", "1842", "Leiden, Netherlands", "1900")
    ohioan = world.person("John", "Sample", "M", "1842", "Harlow, Ohio", "1910")
    needs = {x: {n.record: n for n in coverage.needs(known(world.db, x), world.registry)} for x in (dutch, ohioan)}
    assert "Open Archives" in needs[dutch]["birth"].agent and "census" not in needs[dutch]
    assert set(needs[ohioan]) == {"baptism", "marriage", "death", "census"}
    assert "Open Archives" not in needs[ohioan]["baptism"].agent
    assert not any("Library of Congress" in x for n in needs[dutch].values() for x in n.agent)


def test_nothing_left_to_try_is_told_apart_from_nowhere_to_search(world: World) -> None:
    world.person("Ole", "Eksempel", "M", "1842", "Bergen, Norway", "1900", root=True)
    world.run()
    reason = world.db.value("SELECT reason FROM research")
    assert "Not searchable here: baptism 1842" in reason and "National Archives of Norway" in reason

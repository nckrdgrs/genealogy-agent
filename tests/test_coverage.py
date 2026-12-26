"""Knowing which records exist."""

from __future__ import annotations

from genealogy_agent import coverage
from genealogy_agent.court import Wanted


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

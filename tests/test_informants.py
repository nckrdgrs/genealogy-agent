"""Weighing who gave the information in a record."""

from __future__ import annotations

import pytest
from conftest import World, certificate

from genealogy_agent.informants import stranger
from genealogy_agent.reading import ReadPerson


@pytest.mark.parametrize(("who", "is_stranger"), [
    ("Hospital records", True), ("J. Pike, coroner", True), ("Mrs. A. Stone, neighbor", True), ("Unknown", True),
    ("Mrs. Ella Stone, daughter", False), ("Ella Stone", False), ("Family Bible record", False), ("", False),
    ("Dr. Reed, his brother", False), ("Son-in-law, by hospital", False)])
def test_who_counts_as_a_stranger(who: str, is_stranger: bool) -> None:
    assert stranger(who) is is_stranger


@pytest.mark.parametrize(("kind", "who", "strength"), [
    ("death", "Hospital records", "probable"), ("death", "Ella Stone, daughter", "proven"), ("death", "", "proven"),
    ("birth", "Dr. Pike", "proven")])
def test_a_strangers_word_on_a_death_record_is_not_direct_proof(world: World, kind: str, who: str,
                                                                strength: str) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    text, reading = certificate(kind=kind, made="4 May 1910" if kind == "death" else "12 Mar 1842")
    world.record(text, {**reading, "informant": who})
    text, reading = certificate(kind="marriage", made="3 June 1865")  # which agrees, but does not state it
    world.record(text, {**reading, "relations": [{**x, "stated": False} for x in reading["relations"]]})
    world.run()
    assert world.proposals()[0]["strength"] == strength
    asked = next(p for purpose, p, _ in world.model.prompts if purpose == "judge")
    assert ("The information was given by" in asked) is bool(who)
    assert ("no relative" in asked) is (strength == "probable")


def test_two_independent_records_still_prove_it(world: World) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    text, reading = certificate()
    world.record(text, {**reading, "informant": "Hospital records"})
    world.record(*certificate(kind="marriage", made="3 June 1865"))
    world.run()
    assert world.proposals()[0]["strength"] == "proven"


def test_a_part_that_is_not_on_the_list_is_dropped() -> None:
    assert [ReadPerson(id="p1", role=x).role for x in ("Witness", "bystander", "")] == ["witness", "", ""]

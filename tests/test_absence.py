"""Missing records as light evidence."""

from __future__ import annotations

import pytest
from conftest import World, certificate

from genealogy_agent import absence
from genealogy_agent.tree import known


def looked(world: World, person: int, key: str, status: str = "nothing") -> None:
    with world.db.tx() as conn:
        conn.execute("INSERT INTO request (person_id, source, key, title, why, status, created_at) "
                     "VALUES (?, 'ancestry', ?, 'Death record of Amos Reed', '', ?, '')", (person, key, status))


@pytest.mark.parametrize(("key", "status", "told"), [
    ("death|person amos|1920-1925", "nothing", True), ("death|person amos|1920-1925", "open", False),
    ("death|person amos|1880-1885", "nothing", False), ("census|person amos|1900-1900", "nothing", True),
    ("census|person amos|1890-1890", "nothing", False), ("obituary|person amos|1920-1925", "nothing", False),
    ("death|person amos|-", "nothing", False), ("", "nothing", False)])
def test_only_what_should_exist_counts_as_missing(world: World, key: str, status: str, told: bool) -> None:
    pid = world.person("Amos", "Reed", "M", "1862", "Garnet, Ohio", "1922")
    looked(world, pid, key, status)
    assert bool(absence.lines(world.db, known(world.db, pid), world.registry.connectors)) is told


def test_the_judge_is_told_but_does_not_rule_again_for_it(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", "1910", root=True)
    looked(world, pid, "death|person thomas|1909-1911")
    world.record(*certificate(kind="obituary"), kind="newspaper")
    world.run()
    asked = [p for purpose, p, _ in world.model.prompts if purpose == "judge"]
    assert len(asked) == 1 and "Death record of Amos Reed, 1909–1911, searched by a person in Ancestry" in asked[0]
    looked(world, pid, "census|person thomas|1900-1900")
    world.run()
    assert len([p for purpose, p, _ in world.model.prompts if purpose == "judge"]) == 1

"""The weekly summary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import digest


def test_each_week_is_summed_up_once(world: World) -> None:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    monday = datetime.now(UTC) + timedelta(days=7 - datetime.now(UTC).weekday())
    assert digest.make(world.db, monday, "UTC") and not digest.make(world.db, monday, "UTC")
    [found] = digest.recent(world.db)
    [link] = found["proven"]
    assert link["person_id"] == child and " and " in link["parents"]
    assert found["done"]["readings"] == 1 and found["waiting"]["claims"] == 1
    # A week in which nothing happened gets no summary.
    assert not digest.make(world.db, monday + timedelta(days=7), "UTC") and len(digest.recent(world.db)) == 1


def test_the_agent_writes_it(world: World) -> None:
    thomas(world)
    world.time = datetime.now(UTC) + timedelta(days=8)
    world.agent._weekly_summary()
    assert len(digest.recent(world.db)) == 1

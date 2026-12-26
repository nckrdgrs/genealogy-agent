"""Learning which sources pay off."""

from __future__ import annotations

from datetime import timedelta

from conftest import World, certificate
from test_agent import thomas
from test_loop import Shelf

from genealogy_agent.tree import known


def test_sources_that_deliver_go_first_and_those_that_never_do_go_last(world: World) -> None:
    child = thomas(world)
    first, second, third = Shelf(), Shelf(), Shelf()
    for order, (c, name) in enumerate(((first, "first"), (second, "second"), (third, "third"))):
        c.id, c.order = name, order
    other = world.person("Mary", "Reed", "F", birth="1850", place="Garnet, Ohio", death="1920")

    def order() -> list[str]:
        world.time += timedelta(hours=1)
        return [c.id for c in world.agent.payoff.order([first, second, third], known(world.db, child))]

    assert order() == ["first", "second", "third"]
    with world.db.tx() as conn:
        for n in range(12):
            conn.execute("INSERT INTO search (person_id, source, key, description, results, searched_at) "
                         "VALUES (?, 'first', ?, '', 0, '2026-01-01T00:00:00+00:00')", (other, str(n)))
    assert order() == ["second", "third", "first"]
    doc = world.record(*certificate())
    world.run()
    with world.db.tx() as conn:
        search = conn.execute("INSERT INTO search (person_id, source, key, description, results, searched_at) "
                              "VALUES (?, 'third', 'x', '', 1, '2026-01-01T00:00:00+00:00')", (child,)).lastrowid
        conn.execute("INSERT INTO lead (person_id, search_id, source, external_id, title, status, artifact_id) "
                     "VALUES (?, ?, 'third', 'a', 'A', 'fetched', ?)", (child, search, doc))
    assert order() == ["third", "second", "first"]

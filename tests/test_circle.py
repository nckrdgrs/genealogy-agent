"""The witnesses, sponsors and neighbors who keep turning up beside a family."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World, certificate

from genealogy_agent import circle, strategy
from genealogy_agent.tree import known


def witnessed(by: str, role: str = "witness", **what: str) -> tuple[str, dict[str, Any]]:
    text, reading = certificate(**what)
    given, surname = by.split()
    return f"{text}\n{role}: {by}", {**reading, "people": [*reading["people"], {
        "id": "w", "given": given, "surname": surname, "role": role, "quote": f"{role}: {by}"}]}


def supports(world: World) -> list[str]:
    return [r["supports"] for r in world.db.all("SELECT e.supports FROM evidence e ORDER BY e.id")]


def test_one_witness_in_two_records_speaks_for_both(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", "1910", root=True)
    world.record(*witnessed("Ezra Cole", kind="baptism", made="1842"), title="Baptism")
    world.record(*witnessed("Ezra Cole", "bondsman", kind="marriage", made="1865"), title="Marriage")
    world.run()
    assert "Ezra Cole, bondsman here, is also in Baptism as witness." in supports(world)[1]
    person = known(world.db, pid)
    assert [(x["name"], len(x["records"])) for x in circle.shown(world.db, person)] == [("Ezra Cole", 2)]
    wanted = circle.wanted(world.db, person)
    assert [(w.title, w.low, w.high) for w in wanted] == [("Probate record of Ezra Cole", 1865, 1905)]
    asked, private = strategy.prompt(world.db, person, [])
    assert "- Ezra Cole: witness in Baptism, bondsman in Marriage" in asked and not private


@pytest.mark.parametrize(("first", "second"), [
    (("Ezra Cole", "official"), ("Ezra Cole", "official")), (("Ezra Cole", "witness"), ("Ira Dunn", "witness"))])
def test_officials_and_strangers_say_nothing(world: World, first: tuple[str, str], second: tuple[str, str]) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    world.record(*witnessed(*first, kind="baptism", made="1842"))
    world.record(*witnessed(*second, kind="marriage", made="1865"))
    world.run()
    assert "is also in" not in "".join(supports(world))
    assert not circle.recurring(world.db, known(world.db, pid))


def test_a_name_that_is_everywhere_says_nothing(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    for n in range(circle.COMMON):
        world.record(*witnessed("John Smith", name="Silas", surname="Reed", made=str(1880 + n)), title=f"Other {n}")
    world.record(*witnessed("John Smith", kind="baptism", made="1842"))
    world.record(*witnessed("John Smith", kind="marriage", made="1865"))
    world.run()
    assert not circle.recurring(world.db, known(world.db, pid))


def test_nobody_who_may_be_living_is_searched_for(world: World) -> None:
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1892", "Millbrook, Ohio", "1960", root=True)
    world.record(*witnessed("Ezra Cole", kind="baptism", made="1892", born="12 March 1892"))
    world.record(*witnessed("Ezra Cole", kind="marriage", made="1935", born="12 March 1892"))
    world.run()
    person = known(world.db, pid)
    assert circle.recurring(world.db, person) and not circle.wanted(world.db, person)


def test_their_wills_are_looked_for_last(world: World) -> None:
    world.registry.connectors["ancestry"].enabled_by_default = True
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", "1910", root=True)
    for kind, made in (("census", "1850"), ("burial", "1910")):
        text, reading = witnessed("Ezra Cole", kind=kind, made=made)
        world.record(text, {**reading, "relations": reading["relations"][:1]}, title=kind)
    world.model.ruling = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin."}
    for _ in range(12):
        world.run()
        world.db.conn.execute("UPDATE request SET status = 'nothing' WHERE status = 'open'")
        world.time = world.time.replace(day=world.time.day + 1)
        world.agent.wake()
    titles = [r["title"] for r in world.db.all("SELECT title FROM request WHERE person_id = 1 ORDER BY id")]
    assert titles[-1] == "Probate record of Ezra Cole" and titles.count("Probate record of Ezra Cole") == 1

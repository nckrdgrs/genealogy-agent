"""Asking the family the question that helps most."""

from __future__ import annotations

from conftest import World

from genealogy_agent import asking


def test_the_question_that_unlocks_a_line_comes_first(world: World) -> None:
    son = world.person("Amos", "Reed", "M", birth="1890", place="Ohio", death="1960", root=True)
    mother = world.person("Clara", "", "F", birth="1862", place="Ohio", death="1930")
    father = world.person("Silas", "Reed", "M")
    world.parent(son, mother, "mother")
    world.parent(son, father, "father")

    def ask() -> asking.Asking | None:
        return asking.choose(world.db, world.agent.targets())

    first = ask()
    assert first and (first.person_id, first.kind) == (mother, "maiden")
    asking.skip(world.db, first.key)
    second = ask()
    assert second and (second.person_id, second.kind) == (father, "birth")
    assert second.text == "Do you know when or where Silas Reed was born?"
    asking.skip(world.db, second.key)
    assert ask() is None

    with world.db.change("you", "edit", "Unsure") as c:  # someone who may be living holds up everything
        c.delete("fact", world.db.value("SELECT id FROM fact WHERE person_id = ? AND type = 'death'", son))
        c.update("fact", world.db.value("SELECT id FROM fact WHERE person_id = ? AND type = 'birth'", son),
                 date="1990")
    third = ask()
    assert third and (third.person_id, third.kind) == (father, "died")  # the son's parents are known already

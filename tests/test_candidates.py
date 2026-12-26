"""Two men of one name, and which record belongs to whom."""

from __future__ import annotations

from typing import Any

from conftest import World, certificate

from genealogy_agent import candidates
from genealogy_agent.tree import known


def household(name: str, age: int, place: str, year: int, wife: str) -> tuple[str, dict[str, Any]]:
    text = f"{year} CENSUS, {place}\n{name} Reed {age} head\n{wife} Reed {age - 3} wife"
    return text, {"record_type": "census", "record_date": str(year), "record_place": place, "people": [
        {"id": "p1", "given": name, "surname": "Reed", "sex": "M", "age": str(age), "quote": f"{name} Reed {age}"},
        {"id": "p2", "given": wife, "surname": "Reed", "sex": "F", "age": str(age - 3), "quote": f"{wife} Reed"}],
        "relations": [{"a": "p1", "type": "spouse_of", "b": "p2", "stated": True, "quote": f"{wife} Reed {age - 3}"}]}


def two_men(world: World) -> int:
    """The Amos Reed being researched, of Garnet, and one of the same age in Penfold: five records in all."""
    pid = world.person("Amos", "Reed", "M", "4 Jul 1850", "Garnet, Ohio", root=True)
    world.record(*household("Amos", 30, "Garnet, Ohio", 1880, "Clara"), title="Garnet 1880")
    world.record(*household("Amos", 50, "Garnet, Ohio", 1900, "Clara"), title="Garnet 1900")
    world.record(*household("Amos", 29, "Penfold, Ohio", 1880, "Ruth"), title="Penfold 1880")
    world.record(*household("Amos", 49, "Penfold, Ohio", 1900, "Ruth"), title="Penfold 1900")
    world.record(*certificate("Amos", "Reed", "4 July 1850", "Garnet, Ohio", "Silas Reed", "Mary Pell"),
                 title="Death of Amos")
    world.run()
    return pid


def test_each_record_goes_to_one_man(world: World) -> None:
    found = candidates.find(world.db, known(world.db, two_men(world)))
    assert [(c.ours, sorted(m.title for m in c.mentions)) for c in found] == [
        (True, ["Death of Amos", "Garnet 1880", "Garnet 1900"]), (False, ["Penfold 1880", "Penfold 1900"])]
    assert "Ruth Reed" in found[1].summary and "Penfold" in found[1].summary


def test_the_judge_and_the_case_page_are_shown_both(world: World) -> None:
    pid = two_men(world)
    asked = [p for _, p, _ in world.model.prompts if p.startswith("The matter:")][-1]
    ours, other = (x for x in asked.splitlines() if x.startswith(("- The Amos Reed in", "- Someone else named")))
    assert "Records: T1" in ours and "Penfold 1880, Penfold 1900" in other
    page = candidates.shown(candidates.find(world.db, known(world.db, pid)))
    assert [len(c["records"]) for c in page] == [3, 2]


def test_one_man_is_not_worth_a_word(world: World) -> None:
    pid = world.person("Amos", "Reed", "M", "4 Jul 1850", "Garnet, Ohio", root=True)
    world.record(*certificate("Amos", "Reed", "4 July 1850", "Garnet, Ohio", "Silas Reed", "Mary Pell"))
    world.run()
    found = candidates.find(world.db, known(world.db, pid))
    assert candidates.told(found, [], "Amos Reed") == "" and candidates.shown(found) == []


def test_no_model_hears_of_a_record_it_may_not_see(world: World) -> None:
    pid = two_men(world)
    world.db.conn.execute("UPDATE artifact SET ai_allowed = 0 WHERE title LIKE 'Penfold%'")
    found = candidates.find(world.db, known(world.db, pid))
    assert candidates.told(found, [], "Amos Reed") == "" and len(candidates.shown(found)) == 2

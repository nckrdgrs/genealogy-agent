"""A model choosing the next search among those planned."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from test_agent import thomas
from test_benchmark import Clerk

from genealogy_agent import benchmark, guided, proposals
from genealogy_agent.connectors.base import Connector, Lead, Query
from genealogy_agent.llm import ModelError


class Office(Connector):
    """Searched in a fixed order, and noted."""

    interval = 0.0
    records = ("birth",)

    def __init__(self, number: int, log: list[str]) -> None:
        self.id, self.name, self.about = f"office-{number}", f"Office {number}", f"Papers of kind {number}."
        super().__init__()
        self.order, self.log = number, log

    def plan(self, person: Any) -> list[Query]:
        return [Query(f"{person.surname}-{n}", f"“{person.name}”, list {n}", {}) for n in (1, 2, 3)]

    def search(self, query: Query) -> list[Lead]:
        self.log.append(f"{self.id} {query.key[-1]}")
        return []


@pytest.fixture
def offices(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[World, list[str], list[str]]:
    """Three offices, a model that always prefers the third, and what was searched and asked."""
    thomas(world)
    log: list[str] = []
    asked: list[str] = []
    world.registry.connectors = {c.id: c for c in (Office(n, log) for n in (1, 2, 3))}
    ask = world.model.ask

    def answer(purpose: str, system: str, prompt: str, *args: Any, **more: Any) -> dict[str, Any]:
        if system != guided.SYSTEM:
            return ask(purpose, system, prompt, *args, **more)
        asked.append(prompt)
        options = re.findall(r"^(\d+)\. (.*)$", prompt.split("Steps you can choose from:")[1], re.M)
        return {"choose": [int(n) for n, text in options if "Office 3" in text], "why": "It holds births."}

    monkeypatch.setattr(world.model, "ask", answer)
    return world, log, asked


USUAL = [f"office-{n} {k}" for n in (1, 2, 3) for k in (1, 2, 3)]


def test_it_is_off_unless_you_turn_it_on(offices: Any) -> None:
    world, log, asked = offices
    world.run()
    assert log == USUAL and not asked


def test_the_choice_comes_first_and_everything_is_still_searched(offices: Any) -> None:
    world, log, asked = offices
    world.settings.update({"guided": True})
    queue = [x["source"] for x in world.agent.queue()]
    assert queue[0] == "Office 1" and not asked  # looking at the list asks no model
    world.run()
    assert log[:3] == ["office-3 1", "office-3 2", "office-3 3"] and sorted(log) == USUAL
    assert "1. Search: “Thomas Hawthorne”, list 1. Source: Office 1. Papers of kind 1." in asked[0]
    assert "Office 3, “Thomas Hawthorne”, list 1: 0 found" in asked[1]
    why = world.db.value("SELECT detail FROM action WHERE label LIKE 'What to look for next%' ORDER BY id LIMIT 1")
    assert "Office 3" in why and why.endswith("It holds births.")


@pytest.mark.parametrize("answer", [
    ModelError("Nonsense."), {}, {"choose": [99, "x"]}, {"choose": "delete everything"}])
def test_a_model_that_fails_changes_nothing(offices: Any, monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    world, log, _ = offices
    world.settings.update({"guided": True})
    ask = world.model.ask

    def fail(purpose: str, system: str, *args: Any, **more: Any) -> dict[str, Any]:
        if system != guided.SYSTEM:
            return ask(purpose, system, *args, **more)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(world.model, "ask", fail)
    world.run()
    assert log == USUAL


def test_only_what_is_on_the_list_can_be_chosen() -> None:
    assert guided.parse({"choose": [3, "1", 3, 0, 9, -1, 2, 4], "why": "x"}, 4) == ([2, 0, 1], "x")
    assert guided.parse({"choose": 2}, 4)[0] == [1] and guided.parse({"choose": None}, 4)[0] == []


def test_the_model_is_not_told_what_no_model_may_read(world: World) -> None:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    from genealogy_agent.tree import known

    told = lambda: guided.prompt(world.db, known(world.db, child), [], [], [], {})[0]  # noqa: E731
    assert "Nathaniel Hawthorne and Hannah Pell, probable, from 1 record (death)" in told()
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET ai_allowed = 0")
    assert "Nathaniel" not in told()


def test_a_mothers_married_name_gives_way_to_her_maiden_name(world: World) -> None:
    """An obituary that names the mother alone calls her by her husband's surname."""
    thomas(world)
    text, reading = certificate(kind="census", made="1850", father="Nathaniel Hawthorne", mother="Hannah Hawthorne")
    world.record(text, reading)
    text, reading = certificate(kind="obituary", mother="Hannah Hawthorne")
    alone = {**reading, "people": [reading["people"][0], reading["people"][2]], "relations": reading["relations"][1:]}
    world.record(text.replace("Father: Nathaniel Hawthorne\n", ""), alone, kind="newspaper")
    world.run()
    [claim] = world.proposals()
    assert proposals.named(claim) == "Nathaniel Hawthorne and Hannah"
    world.record(*certificate(kind="birth", made="13 March 1842"))
    world.run()
    [claim] = world.proposals()
    assert proposals.named(claim) == "Nathaniel Hawthorne and Hannah Pell"


class Chooser(Clerk):
    """Chooses by a rule of the test's own, to show that the benchmark can tell good choices from bad ones."""

    def __init__(self, likes: tuple[str, ...]) -> None:
        super().__init__(benchmark.PAPERS)
        self.likes = likes

    def ask(self, purpose: str, system: str, prompt: str, *args: Any, **more: Any) -> dict[str, Any]:
        if system != guided.SYSTEM:
            return super().ask(purpose, system, prompt, *args, **more)
        options = re.findall(r"^(\d+)\. (.*)$", prompt.split("Steps you can choose from:")[1], re.M)
        return {"choose": [int(n) for n, text in options if any(x in text for x in self.likes)]}


@pytest.mark.parametrize(("likes", "better"), [
    (("Open a result", "Birth register", "Marriage register", "Death cert", "Courier", "Census", "Probate"), True),
    (("Ship arrivals", "Land office", "Pension", "Divorce"), False)])
def test_the_benchmark_tells_good_choices_from_bad(world: World, tmp_path: Path, likes: tuple[str, ...],
                                                   better: bool) -> None:
    found = benchmark.compare(world.settings, Chooser(likes), tmp_path, papers=benchmark.PAPERS)
    assert found["better"] is better and found["wrong"] == found["usual"]["wrong"] == 0
    assert found["searches"] <= benchmark.MOST_SEARCHES >= found["usual"]["searches"]

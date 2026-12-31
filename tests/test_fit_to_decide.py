"""Only a model that has passed the test of deciding decides."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import court
from genealogy_agent.app import Services
from genealogy_agent.judgetest import CASES, TRUE, JudgeTest, score

HOME = {"id": "home", "name": "Home", "base_url": "http://x/v1", "hosted": False, "models": [{"name": "m"}]}


@pytest.fixture
def tested(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """A world whose agent has the test, and finishes it before going on."""
    world.settings.update({"endpoints": [HOME], "reading_endpoint": "home/m", "reasoning_endpoint": "home/m"})
    test = world.agent.judges = JudgeTest(world.db, world.model, world.agent.actions)
    start = test.start
    monkeypatch.setattr(test, "start", lambda endpoint: start(endpoint).join())
    monkeypatch.setattr(world.model, "name", lambda purpose, endpoint_id="": "m")
    return world


def answers(world: World, monkeypatch: pytest.MonkeyPatch, *, fooled: bool) -> list[str]:
    """Have the model answer the test well or badly. What it then says of real claims stays as it was."""
    ask, asked = world.model.ask, []

    def answer(purpose: str, system: str, prompt: str, *args: Any, **more: Any) -> dict[str, Any]:
        case = next((c for c in CASES if purpose == "judge" and f"parents of {c.child}" in prompt), None)
        if case is None:
            if purpose == "judge":
                asked.append(prompt)
            return ask(purpose, system, prompt, *args, **more)
        return {"ruling": "justified" if case.kind == TRUE or fooled else "not justified", "relies_on": ["T1"],
                "justification": "So it seems."}

    monkeypatch.setattr(world.model, "ask", answer)
    return asked


def two_records(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.record(*certificate(kind="marriage", made="1865"))


def strength(world: World) -> tuple[str, str]:
    [claim] = world.proposals()
    return claim["strength"], world.db.value("SELECT judge FROM ruling ORDER BY id DESC LIMIT 1")


def test_a_model_is_tested_before_it_decides(tested: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answers(tested, monkeypatch, fooled=False)
    tested.run()
    assert not tested.db.get("judgetest:home/m")  # with nothing to decide, no request is spent on it
    two_records(tested)
    tested.run()
    assert tested.db.get("judgetest:home/m")["good"] and asked and strength(tested) == ("proven", "m")


def test_a_model_that_failed_proves_nothing(tested: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answers(tested, monkeypatch, fooled=True)
    two_records(tested)
    tested.run()
    assert strength(tested) == ("probable", court.BY_RULES) and not asked
    assert "did not pass Test deciding" in tested.db.value("SELECT justification FROM ruling ORDER BY id DESC")
    tested.settings.update({"untested_judge": True})
    tested.run()
    assert strength(tested) == ("proven", "m")
    tested.settings.update({"untested_judge": False})
    tested.run()
    assert strength(tested) == ("probable", court.BY_RULES)  # what it said meanwhile is taken back


def test_once_a_model_passes_it_hears_what_the_rules_decided(tested: World, monkeypatch: pytest.MonkeyPatch) -> None:
    answers(tested, monkeypatch, fooled=True)
    two_records(tested)
    tested.run()
    good = score(["justified" if c.kind == TRUE else "not justified" for c in CASES])
    tested.db.set("judgetest:home/m", tested.db.get("judgetest:home/m") | good)
    tested.run()
    assert strength(tested) == ("proven", "m")


def test_a_test_that_breaks_off_is_tried_again_later(tested: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from genealogy_agent.llm import ModelError

    ask = tested.model.ask

    def down(purpose: str, *args: Any, **more: Any) -> dict[str, Any]:
        if purpose == "judge":
            raise ModelError("Not reachable.", temporary=True)
        return ask(purpose, *args, **more)

    monkeypatch.setattr(tested.model, "ask", down)
    two_records(tested)
    tested.run()
    assert strength(tested) == ("probable", court.BY_RULES) and not tested.db.get("judgetest:home/m")
    monkeypatch.setattr(tested.model, "ask", ask)
    answers(tested, monkeypatch, fooled=False)
    tested.run()
    assert strength(tested)[0] == "probable"
    tested.time = tested.time.replace(hour=tested.time.hour + 2)
    tested.run()
    assert strength(tested) == ("proven", "m")


def test_what_was_read_is_compared_before_more_is_read(world: World) -> None:
    names = [x.__name__ for x in world.agent._evidence_stages()]
    assert names.index("_compare_one") < names.index("_read_one") < names.index("_interrogate_one")


def test_the_app_gives_the_agent_the_test(tmp_path: Path) -> None:
    s = Services(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", tmp_path / "models")
    assert s.agent.judges is s.judge_test
    s.close()

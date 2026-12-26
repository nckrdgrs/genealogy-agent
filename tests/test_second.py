"""A second judge for claims that hang by a thread."""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import World, certificate

from genealogy_agent import court, track
from genealogy_agent.llm import ModelError
from genealogy_agent.settings import Endpoint


@pytest.fixture
def two(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """A world with a second judge, whose rulings and requests are in ``world.second`` and ``world.heard``."""
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "main"}, {"name": "other"}])],
        "reading_endpoint": "m/main", "reasoning_endpoint": "m/main", "second_judge_endpoint": "m/other"}))
    world.second, world.heard, ask = dict(world.model.ruling), [], world.model.ask  # type: ignore[attr-defined]

    def routed(purpose: str, system: str, prompt: str, *args: Any, endpoint_id: str = "", **kept: Any) -> Any:
        if endpoint_id == "m/other":
            world.heard.append(prompt)  # type: ignore[attr-defined]
            if isinstance(world.second, Exception):  # type: ignore[attr-defined]
                raise world.second  # type: ignore[attr-defined]
            return world.second  # type: ignore[attr-defined]
        return ask(purpose, system, prompt, *args, endpoint_id=endpoint_id, **kept)

    monkeypatch.setattr(world.model, "ask", routed)
    return world


def standing(world: World) -> tuple[Any, Any]:
    row = world.db.one("SELECT * FROM ruling ORDER BY id DESC LIMIT 1")
    return row, json.loads(row["second"] or "null")


def test_a_doubting_second_judge_lowers_the_ruling(two: World) -> None:
    two.second = {"ruling": "insufficient", "justification": "One record is thin."}  # type: ignore[attr-defined]
    two.record(*certificate())
    two.run()
    ruling, second = standing(two)
    assert ruling["verdict"] == "insufficient" and two.proposals()[0]["strength"] == "probable"
    assert second["first"] == "justified" and second["justification"] == "One record is thin."
    assert len(two.heard) == 1 and "justified, insufficient" in two.heard[0]  # type: ignore[attr-defined]


def test_it_never_raises_one(two: World) -> None:
    two.model.ruling = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin."}
    two.record(*certificate())
    two.run()
    assert not two.heard and standing(two)[0]["verdict"] == "insufficient"  # type: ignore[attr-defined]
    low, high = ({"verdict": v, "justification": "", "missing": "", "leads": []} for v in ("insufficient", "justified"))
    assert court.together(low, high, "x")["verdict"] == "insufficient"


@pytest.mark.parametrize("answer", [None, ModelError("Nonsense."), ModelError("Down.", temporary=True)])
def test_agreement_or_silence_leaves_the_ruling(two: World, answer: Exception | None) -> None:
    if answer:
        two.second = answer  # type: ignore[attr-defined]
    two.record(*certificate())
    two.run()
    ruling, second = standing(two)
    assert ruling["verdict"] == "justified" and bool(second) is not bool(answer) and len(two.heard) == 1  # type: ignore


def test_well_supported_claims_need_none_unless_the_judge_is_shaky(two: World, monkeypatch: pytest.MonkeyPatch) -> None:
    two.record(*certificate(kind="baptism", made="1842"))
    two.record(*certificate(kind="census", made="1850"))
    monkeypatch.setattr(track, "shaky", lambda *a, **k: False)
    while len(two.db.all("SELECT * FROM evidence")) < 2:
        two.agent.step()
        two.heard.clear()  # type: ignore[attr-defined]
    two.run()
    assert not two.heard  # type: ignore[attr-defined]
    monkeypatch.setattr(track, "shaky", lambda *a, **k: True)
    two.record(*certificate(kind="marriage", made="3 June 1865"))
    two.run()
    assert len(two.heard) == 1  # type: ignore[attr-defined]

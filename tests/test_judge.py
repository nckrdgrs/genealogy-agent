"""The judge test: made-up cases that show whether a model can be trusted to rule."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from conftest import World
from fastapi.testclient import TestClient

from genealogy_agent import court
from genealogy_agent.app import create_app
from genealogy_agent.judgetest import CASES, FALSE, THIN, TRUE, JudgeTest, score
from genealogy_agent.llm import ModelError
from genealogy_agent.settings import Chosen, Endpoint

HOME = {"id": "home", "name": "Home", "base_url": "http://ollama:11434/v1", "model": "m", "hosted": False}
RIGHT = {TRUE: "justified", FALSE: "not justified", THIN: "insufficient"}


def chosen(model: str = "m") -> Chosen:
    return next(e.choose(e.models[0]) for e in [Endpoint.model_validate({**HOME, "model": model})])


def test_only_a_judge_that_tells_them_apart_passes() -> None:
    right = score([RIGHT[c.kind] for c in CASES])
    assert (right["passed"], right["fooled"], right["good"]) == (10, 0, True)
    assert score(["justified"] * 10)["fooled"] == 6
    for word in court.VERDICTS:  # the same answer every time never passes
        assert not score([word] * 10)["good"]


def test_the_rules_alone_would_let_the_strangers_through() -> None:
    assert all(court.assess(c.rows, []) != "possible" for c in CASES if c.kind != THIN)


def test_a_result_is_kept_until_the_model_changes(world: World) -> None:
    test = JudgeTest(world.db, world.model, world.agent.actions)
    end = chosen()
    test.start(end).join()
    found = test.status(end)
    assert not found["running"] and found["result"]["fooled"] == 6 and not found["result"]["stale"]
    assert len(world.model.prompts) == 10 and not any(private for *_, private in world.model.prompts)
    assert test.status(chosen("other"))["result"] is None
    # A result saved before an endpoint could have several models still counts for the model it was about.
    with world.db.tx() as conn:
        conn.execute("UPDATE kv SET key = 'judgetest:home' WHERE key = 'judgetest:home/m'")
    assert test.status(end)["result"]["fooled"] == 6 and test.status(chosen("other"))["result"] is None
    world.model.error = ModelError("not reachable")
    test.start(end).join()
    assert test.status(end)["error"] == "not reachable" and test.status(end)["result"]


def test_an_answer_that_cannot_be_used_counts_as_a_wrong_ruling(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    test = JudgeTest(world.db, world.model, world.agent.actions)
    end, answers = chosen(), iter(CASES)

    def ask(*_: object, **__: object) -> dict:
        case = next(answers)
        if case is CASES[0]:
            raise ModelError("no JSON")
        return {"ruling": RIGHT[case.kind], "relies_on": ["T1"], "justification": "It fits."}

    monkeypatch.setattr(world.model, "ask", ask)
    test.start(end).join()
    found = test.status(end)["result"]
    assert (found["passed"], found["good"], found["checks"][0]["ruled"]) == (9, True, "no usable answer")


def test_the_judge_test_in_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as c:
        c.post("/api/setup", json={"password": "correct horse"})
        assert c.post("/api/endpoint/home/judge-test").status_code == 404
        assert c.put("/api/settings", json={"settings": {"endpoints": [HOME]}}).status_code == 200
        assert c.get("/api/settings").json()["judging"]["home/m"]["result"] is None
        s = app.state.services
        monkeypatch.setattr(s.model, "ask", lambda *a, **k: {"ruling": "insufficient"})
        assert c.post("/api/endpoint/home/judge-test?model=m").json()["total"] == 10
        for _ in range(200):
            found = c.get("/api/endpoint/home/judge-test").json()
            if not found["running"]:
                break
            time.sleep(0.05)
        assert found["result"]["passed"] == 2 and found["result"]["fooled"] == 0 and not found["result"]["good"]

"""What the tests say of the models in use, on Results and on Home."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from numbers_client import TestClient

from genealogy_agent import __version__, scorecard
from genealogy_agent.app import create_app
from genealogy_agent.judgetest import CASES, FALSE, TRUE, fingerprint, score

RUN = {"right": 8, "wrong": 0, "missed": 2, "total": 10, "proven": 7, "version": __version__, "at": "2026-01-01",
       "requests": 90, "steps": 300, "links": [], "strangers": [{"outcome": "turned away"}],
       "models": {"read": "eyes", "check": "eyes", "judge": "wise"}}


@pytest.fixture
def app(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False,
                                   hosts=["testserver"]), headers={"X-Genealogy": "1"})
    assert client.post("/api/setup", json={"password": "long enough"}).status_code == 200
    return client


def use(app: TestClient) -> Any:
    s = app.app.state.services  # type: ignore[attr-defined]
    s.settings.update({"endpoints": [{"id": "home", "name": "Home", "base_url": "http://x/v1", "hosted": False,
                                      "models": [{"name": "eyes"}, {"name": "wise"}]}],
                       "reading_endpoint": "home/eyes", "reasoning_endpoint": "home/eyes",
                       "judge_endpoint": "home/wise"})
    return s


def judged(s: Any, *, fooled: bool) -> None:
    verdicts = ["justified" if c.kind == TRUE or (fooled and c.kind == FALSE) else "not justified" for c in CASES]
    s.db.set("judgetest:home/wise", {"model": "wise", "fingerprint": fingerprint(), "at": "", **score(verdicts)})


def states(app: TestClient) -> dict[str, str]:
    return {x["job"]: x["state"] for x in app.get("/api/results").json()["scorecard"]}


def told(app: TestClient) -> list[str]:
    return [w for w in app.get("/api/home").json()["warnings"] if "decides" in w]


def test_untested_models_are_named_as_such(app: TestClient) -> None:
    assert states(app) == {} and not told(app)  # no model, so nothing to say
    use(app)
    assert states(app) == {"Reads records": "", "Decides the answer": "", "All of them together": ""}
    assert "Not tested yet" in told(app)[0]


def test_a_model_that_was_fooled_is_warned_about_until_one_passes(app: TestClient) -> None:
    s = use(app)
    judged(s, fooled=True)
    assert states(app)["Decides the answer"] == "bad" and "accepted 4 matches" in told(app)[0]
    judged(s, fooled=False)
    assert states(app)["Decides the answer"] == "good" and not told(app)
    s.settings.update({"judge_endpoint": ""})  # the one that double-checks decides then
    assert "eyes" in told(app)[0]


def test_the_test_of_reading_is_remembered(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    use(app)
    monkeypatch.setattr("genealogy_agent.modeltest.run", lambda model, ref: {
        "passed": 12, "total": 13, "good": True, "checks": [], "summary": ""})
    assert app.post("/api/endpoint/home/test?model=eyes").status_code == 200
    assert states(app)["Reads records"] == "good"


@pytest.mark.parametrize(("change", "state"), [
    ({}, "good"), ({"wrong": 1}, "bad"), ({"right": 6}, "bad"), ({"strangers": [{"outcome": "let in"}]}, "bad"),
    ({"models": {**RUN["models"], "judge": "other"}}, "")])  # type: ignore[dict-item]
def test_the_benchmark_counts_for_the_models_that_ran_it(app: TestClient, change: dict[str, Any], state: str) -> None:
    s = use(app)
    s.db.set("benchmark:made-up", [RUN | change])
    assert states(app)["All of them together"] == state


def test_a_run_of_an_older_version_says_so(app: TestClient) -> None:
    s = use(app)
    s.db.set("benchmark:made-up", [RUN | {"version": "1.0"}])
    assert "version 1.0, so run it again" in scorecard.summary(s.db, s.settings.get(), s.judge_test)[-1]["text"]

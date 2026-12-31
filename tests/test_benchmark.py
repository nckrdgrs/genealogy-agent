"""The whole-loop benchmark: a family whose parents are hidden and have to be found again."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import FakeModel, World, certificate
from numbers_client import TestClient
from test_agent import thomas

from genealogy_agent import benchmark, proposals
from genealogy_agent.app import create_app
from genealogy_agent.benchmark import PAPERS, STRANGERS, Benchmark, Paper, run, run_own
from genealogy_agent.llm import ModelError


class Clerk(FakeModel):
    """Reads the saved records exactly. Whether it can tell a stranger is up to the test."""

    def __init__(self, papers: tuple[Paper, ...], careful: bool = True) -> None:
        super().__init__()
        self.papers, self.careful = papers, careful

    def ask(self, purpose: str, system: str, prompt: str, *args: Any, **more: Any) -> dict[str, Any]:
        paper = next((p for p in self.papers if p.text in prompt), None)
        if purpose == "read" and paper:
            return paper.reading
        if purpose == "check" and paper and paper.stranger and self.careful:
            return {"same_person": "no", "argument": paper.stranger}
        return super().ask(purpose, system, prompt, *args, **more)


def outcomes(found: dict[str, Any]) -> dict[str, str]:
    return {x["wanted"]: x["outcome"] for x in found["links"]}


def test_every_parent_that_a_record_states_is_found_again(world: World, tmp_path: Path) -> None:
    found = run(world.settings, Clerk(PAPERS), tmp_path, papers=PAPERS)
    # All but the couple named only in the census of 1850, which does not say how the people in a house were related.
    assert (found["right"], found["wrong"], found["missed"]) == (8, 0, 2), found["links"]
    assert {name for name, outcome in outcomes(found).items() if outcome == "missed"} == {"Silas Stroud", "Ann"}
    assert found["proven"] >= 4 and found["requests"] > 10


def test_without_records_every_parent_is_missed(world: World, tmp_path: Path) -> None:
    found = run(world.settings, Clerk(()), tmp_path, papers=())
    assert (found["right"], found["wrong"], found["missed"]) == (0, 0, 10)


def test_your_own_family_is_tested_on_a_copy(world: World, tmp_path: Path) -> None:
    thomas(world)
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    proposals.approve(world.db, claim["id"])
    before = [dict(r) for r in world.db.all("SELECT * FROM parent_link")]
    folder = tmp_path / "copy"
    folder.mkdir()
    found = run_own(world.db, world.settings, world.model, world.library.folder, folder)
    assert outcomes(found) == {"Nathaniel Hawthorne": "right", "Hannah Pell": "right"}
    assert [dict(r) for r in world.db.all("SELECT * FROM parent_link")] == before
    assert len(world.proposals("approved")) == 1


def test_nothing_approved_means_nothing_to_hide(world: World, tmp_path: Path) -> None:
    thomas(world)
    with pytest.raises(ModelError, match="nothing to hide"):
        run_own(world.db, world.settings, world.model, world.library.folder, tmp_path)


def test_it_runs_in_the_background_and_keeps_earlier_results(world: World) -> None:
    test = Benchmark(world.db, world.settings, Clerk(PAPERS + STRANGERS), world.agent.actions, world.library.folder)
    test.start("made-up").join()
    test.start("made-up").join()
    made, _, own = (test.status()[x] for x in benchmark.FAMILIES)
    assert [x["right"] for x in made["results"]] == [8, 8] and not made["running"] and not own["results"]
    test.model.error = ModelError("not reachable", temporary=True)
    test.model.papers = ()
    test.start("made-up").join()
    assert "not reachable" in test.status()["made-up"]["error"]


def test_the_results_page_starts_and_stops_it(world: World, tmp_path: Path) -> None:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
                     hosts=["testserver"])
    with TestClient(app, headers={"x-genealogy": "1"}) as client:
        client.post("/api/setup", json={"password": "correct horse"})
        assert client.get("/api/results").json()["benchmark"]["own"]["results"] == []
        refused = client.post("/api/benchmark/made-up")
        assert refused.status_code == 422 and "No model is set" in refused.text
        assert client.delete("/api/benchmark").status_code == 200


# Look-alikes ------------------------------------------------------------------------------


def met(found: dict[str, Any]) -> dict[str, str]:
    return {x["stranger"].split(",")[0]: x["outcome"] for x in found["strangers"]}


def test_a_careful_model_keeps_every_stranger_out(world: World, tmp_path: Path) -> None:
    found = run(world.settings, Clerk(PAPERS + STRANGERS), tmp_path)
    assert set(met(found).values()) == {"turned away"}
    assert (found["right"], found["wrong"]) == (8, 0)


def test_a_model_that_believes_everything_still_lets_no_stranger_in(world: World, tmp_path: Path) -> None:
    """The rules hold rival claims back until you decide, which costs time but puts nobody wrong in the tree."""
    found = run(world.settings, Clerk(PAPERS + STRANGERS, careful=False), tmp_path)
    got = met(found)
    assert "let in" not in got.values() and found["wrong"] == 0
    assert got["A son named after his father"] == "turned away"
    assert got["A man of the same name and age in another state"] == "held back"

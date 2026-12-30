"""What each request sent to a model, and what came back, kept beside the action log."""

from __future__ import annotations

import json

import pytest
from conftest import World, certificate
from test_agent import thomas
from test_app import client, inside  # noqa: F401
from test_costs import priced

from genealogy_agent import actions, llm
from genealogy_agent.llm import ModelError, Reply


def answering(world: World, monkeypatch) -> None:
    fake = world.model
    monkeypatch.setattr(llm, "_openai", lambda e, k, system, prompt, images, **_: Reply(json.dumps(
        fake.ask("read" if "Read this record" in prompt else "judge" if "You are the judge" in system else "check",
                 system, prompt)), 1000, 20))
    priced(world)
    world.secrets.set("endpoint:x", "sk-very-secret")


def requests(world: World) -> list[dict]:
    return [r for step in world.agent.actions.page()["steps"] for r in step["requests"]]


def test_each_request_keeps_its_text_and_the_answer(world: World, monkeypatch) -> None:
    answering(world, monkeypatch)
    thomas(world)
    world.record(*certificate())
    world.run()
    sent = [r for r in requests(world) if r["purpose"]]
    assert {"read", "check", "judge"} <= {r["purpose"] for r in sent}
    assert all((r["model"], r["tokens_in"], r["tokens_out"]) == ("m", 1000, 20) for r in sent)
    assert "prompt" not in sent[0]  # the log itself stays light
    ruling = world.agent.actions.exchange(next(r["id"] for r in sent if r["purpose"] == "judge"))
    assert "You are the judge" in ruling["system"] and "Thomas Hawthorne" in ruling["prompt"]
    assert json.loads(ruling["reply"])["ruling"] == "justified"
    assert "sk-very-secret" not in json.dumps([world.agent.actions.exchange(r["id"]) for r in sent])


def test_a_request_that_failed_still_shows_what_was_sent(world: World, monkeypatch) -> None:
    answering(world, monkeypatch)

    def down(*_, **__):
        raise ModelError("It is down.")
    monkeypatch.setattr(llm, "_openai", down)
    with pytest.raises(ModelError):
        world.agent.model.ask("check", "S", "P", [b"picture"])
    [row] = world.db.all("SELECT * FROM exchange")
    assert (row["system"], row["prompt"], row["images"], row["reply"]) == ("S", "P", 1, "")


def test_only_the_latest_are_kept(world: World, monkeypatch) -> None:
    answering(world, monkeypatch)
    monkeypatch.setattr(actions, "EXCHANGES", 2)
    for n in range(4):
        world.agent.model.ask("check", "", f"Question {n}")
    assert [r["prompt"] for r in world.db.all("SELECT prompt FROM exchange ORDER BY action_id")] == [
        "Question 2", "Question 3"]


def test_deleting_a_record_drops_what_was_said_about_it(world: World, monkeypatch) -> None:
    answering(world, monkeypatch)
    thomas(world)
    did = world.record(*certificate())
    world.run()
    with world.agent.actions.run("Judge test", "Made up"):
        world.agent.model.ask("judge", "", "Nothing to do with it")
    assert world.db.value("SELECT count(*) FROM exchange") > 3
    world.agent.actions.forget(did)
    assert [r["prompt"] for r in world.db.all("SELECT prompt FROM exchange")] == ["Nothing to do with it"]


def test_the_page_can_open_one(inside) -> None:  # noqa: F811
    assert inside.get("/api/action/1/exchange").status_code == 404

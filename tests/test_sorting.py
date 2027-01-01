"""A decision model that sorts search results."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from conftest import World
from test_agent import thomas
from test_loop import Shelf

from genealogy_agent import leads, llm
from genealogy_agent.connectors.base import Lead
from genealogy_agent.llm import ModelClient, ModelError, NotAvailable
from genealogy_agent.settings import Endpoint
from genealogy_agent.tree import known

MEANS = {"true": "It is.", "false": "It is not."}


def client(world: World, monkeypatch: pytest.MonkeyPatch, reply: httpx.Response,
           **more: Any) -> tuple[ModelClient, list[httpx.Request]]:
    """A model client in front of a server with one decision model."""
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return reply

    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "post", lambda url, **k: real(
        transport=httpx.MockTransport(answer)).post(url, **k))
    home = Endpoint(**{"id": "m", "name": "M", "base_url": "http://home:11434/v1", "hosted": False,
                       "models": [{"name": "nimble", "price_in": 1}], **more})
    world.settings.save(world.settings.get().model_copy(update={"endpoints": [home], "sorting_endpoint": "m/nimble"}))
    world.secrets.set("endpoint:m", "k")
    return ModelClient(world.db, world.settings, world.secrets), sent


def test_a_decision_model_is_asked_in_its_own_format(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    model, sent = client(world, monkeypatch, httpx.Response(200, json={
        "answers": {"r1": {"type": "noul", "noul": 0.9}, "r2": {"type": "noul", "noul": 0}, "r3": {"type": "refusal"},
                    "r4": {"type": "noul", "noul": 7}, "other": {"type": "noul", "noul": 1}},
        "usage": {"input_tokens": 2_000_000, "output_tokens": 0}}))
    asked = {f"r{n}": f"Is it {n}?" for n in range(1, 5)}
    found = model.decide("plan", {"person": ["Name: Thomas"]}, asked, MEANS, endpoint_id="m/nimble")
    assert found == {"r1": 0.9, "r2": 0}
    body = json.loads(sent[0].content)
    assert str(sent[0].url) == "http://home:11434/v1/systemone" and sent[0].headers["authorization"] == "Bearer k"
    assert body["model"] == "nimble" and body["state"] == {"person": ["Name: Thomas"]}
    assert body["questions"]["r1"] == {"type": "noul", "instructions": "Is it 1?", "criteria": MEANS}
    assert world.db.value("SELECT cost FROM usage") == 2
    kept = world.db.need("SELECT * FROM exchange")
    assert "Name: Thomas" in kept["prompt"] and "0.9" in kept["reply"]


@pytest.mark.parametrize("reply", [
    httpx.Response(400, json={"error": "not a decision model"}), httpx.Response(200, text="hello"),
    httpx.Response(200, json=[]), httpx.Response(200, json={"answers": []})])
def test_a_model_of_another_kind_is_an_error(world: World, monkeypatch: pytest.MonkeyPatch,
                                             reply: httpx.Response) -> None:
    model, _ = client(world, monkeypatch, reply)
    with pytest.raises(ModelError):
        model.decide("plan", {}, {"r1": "Is it?"}, MEANS, endpoint_id="m/nimble")


def test_the_privacy_rule_holds_for_a_decision_model(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    model, sent = client(world, monkeypatch, httpx.Response(200, json={"answers": {}}), hosted=True)
    with pytest.raises(NotAvailable, match="living"):
        model.decide("plan", {}, {"r1": "Is it?"}, MEANS, private=True, endpoint_id="m/nimble")
    client(world, monkeypatch, httpx.Response(200), provider="anthropic")
    with pytest.raises(NotAvailable, match="no decision models"):
        model.decide("plan", {}, {"r1": "Is it?"}, MEANS, endpoint_id="m/nimble")
    assert not sent


@pytest.mark.parametrize(("chances", "small", "last"), [
    ({"r1": 0.05, "r2": 0.2, "r3": 0.9}, "", ["0"]),  # one in doubt, and one without an answer, keep their place
    ({"r1": 0.5}, "m/small", []),  # the small model is not asked as well
    ({}, "m/small", ["1"]),
    (ModelError("Not a decision model."), "m/small", ["1"]),
    (ModelError("It is down.", temporary=True), "m/small", ["1"]),
    (ModelError("Not a decision model."), "", []),
])
def test_leads_a_decision_model_finds_unlikely_are_opened_last(world: World, chances: Any, small: str,
                                                               last: list[str]) -> None:
    child = thomas(world)
    found = [Lead(str(n), f"Thomas Hawthorne {n}", f"https://shelf/{n}") for n in range(4)]
    world.registry.add(Shelf({"Thomas Hawthorne 0": found}))
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "nimble"}, {"name": "small"}])],
        "sorting_endpoint": "m/nimble", "small_endpoint": small}))
    world.model.chances, world.model.screen = chances, {"unlikely": [2]}
    world.agent.step()  # the search
    world.agent.step()  # the look through its leads
    promising, doubtful = leads.ranked(world.db, known(world.db, child))
    assert [r["external_id"] for r in doubtful] == last and len(promising) + len(doubtful) == 4
    assert "Thomas Hawthorne 3" in world.model.prompts[0][1] and "`results.r4`" in world.model.prompts[0][1]
    assert world.db.value("SELECT count(*) FROM lead WHERE screen = ''") == 0

"""What a proven link costs, and who and what it was spent on."""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import costs, llm
from genealogy_agent.benchmark import PAPERS, SavedRecords
from genealogy_agent.llm import ModelClient, NotAvailable, Reply


def priced(world: World) -> None:
    """A real client whose requests are answered by the test, at a cent each."""
    world.settings.update({"endpoints": [{"id": "x", "name": "X", "base_url": "http://x/v1", "models": [
        {"name": "m", "price_in": 10, "price_out": 0}]}], "reading_endpoint": "x/m", "reasoning_endpoint": "x/m",
        "withhold_living": False})
    world.agent.model = ModelClient(world.db, world.settings, world.secrets, world.agent.actions)


def test_costs_are_told_by_person_source_and_link(world: World, monkeypatch) -> None:
    fake = world.model
    monkeypatch.setattr(llm, "_openai", lambda e, k, system, prompt, images, **_: Reply(json.dumps(
        fake.ask("read" if "Read this record" in prompt else "judge" if "You are the judge" in system else "check",
                 system, prompt)), 1000, 0))
    priced(world)
    tid = thomas(world)
    with world.db.tx() as conn:
        conn.execute("INSERT INTO usage (at, endpoint, model, purpose, tokens_in, tokens_out, cost) "
                     "VALUES ('2025-01-01', 'x', 'm', 'read', 1, 1, 0.5)")
    world.record(*certificate())
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    found = costs.summary(world.db, {})
    assert found["proven"] == 2 and found["requests"] == 6
    assert found["people"][0]["person_id"] == tid
    assert (found["people"][0]["requests"], found["people"][0]["dollars"]) == (5, 0.05)
    assert found["before"] == {"requests": 1, "dollars": 0.5}
    assert found["per_link"] == {"requests": 3.0, "searches": 0.0, "dollars": 0.275}
    [source] = found["sources"]
    assert (source["name"], source["artifacts"], source["links"], source["dollars"]) == ("Added by you", 2, 1, 0.02)


def test_requests_to_sources_are_counted(world: World) -> None:
    thomas(world)
    world.registry.connectors = {"saved-records": SavedRecords(PAPERS)}
    world.run()
    found = costs.summary(world.db, {"saved-records": "Saved records"})
    assert found["searches"] == found["sources"][0]["searches"] > 0 and found["sources"][0]["name"] == "Saved records"
    assert found["per_link"] is None


@pytest.mark.parametrize(("usage", "tokens", "said"), [
    (None, (3100, 5), "3,100 tokens in, 5 out, estimated"),
    ({"prompt_tokens": 7, "completion_tokens": 3}, (7, 3), "7 tokens in, 3 out")])
def test_a_service_that_reports_no_usage_still_counts_towards_the_limit(
        world: World, monkeypatch, usage, tokens, said) -> None:
    text = "twenty characters..."
    body = {"choices": [{"message": {"content": text}}], **({"usage": usage} if usage else {})}
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **_: httpx.Response(200, json=body))
    world.settings.update({"endpoints": [{"id": "x", "name": "X", "base_url": "https://x.example/v1", "hosted": True,
                                          "models": [{"name": "m", "price_in": 10, "price_out": 20}]}],
                           "reasoning_endpoint": "x/m", "monthly_limit": 0.0001})
    client = ModelClient(world.db, world.settings, world.secrets)
    client._send(client.check("check"), "check", "s" * 100, "p" * 300, [b"one", b"two"])
    used = world.db.one("SELECT * FROM usage")
    assert (used["tokens_in"], used["tokens_out"]) == tokens
    assert used["cost"] == pytest.approx((tokens[0] * 10 + tokens[1] * 20) / 1e6)
    assert world.db.value("SELECT detail FROM action WHERE phase = 'Request'") == said
    with pytest.raises(NotAvailable, match="spending limit"):
        client.check("check")

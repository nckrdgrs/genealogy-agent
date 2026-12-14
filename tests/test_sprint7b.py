"""Sprint 7b: tool-calling, hybrid, D7 harness (GEN-095/096/097/141-143)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from genealogy_agent.architectures import (
    IMPLEMENTED_ARCHITECTURES,
    ArchitectureNotImplementedError,
    architecture_status,
    get_architecture,
)
from genealogy_agent.architectures.harness import (
    FakeD7LLM,
    apply_decision_rule,
    run_harness,
)
from genealogy_agent.cli import app
from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import (
    FakeLLMClient,
    LLMToolCall,
    OpenAICompatibleClient,
    ToolChatResponse,
)
from genealogy_agent.llm.config import LLMConfig
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)

runner = CliRunner()


def _birth_result() -> SearchResult:
    return SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        source="Parish register",
        snippet="Samuel Hawthorne was born in 1880 in Millbrook.",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )


def _setup_tree(store):  # type: ignore[no-untyped-def]
    root = store.create_person(PersonCreate(
        given_names="Elias", surname="Hawthorne", sex="M", status="deceased"))
    samuel = store.create_person(PersonCreate(
        given_names="Samuel", surname="Hawthorne", sex="M", status="deceased"))
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(PersonFamilyCreate(
        person_id=root.id, family_id=family.id, role="child"))
    store.add_person_to_family(PersonFamilyCreate(
        person_id=samuel.id, family_id=family.id, role="spouse"))
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    for claim_type, year in (("birth", "1850"), ("death", "1920")):
        claim = store.add_claim(ClaimCreate(
            subject_id=root.id, claim_type=claim_type, date_raw=year,
            status="approved", confidence=90))
        store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    return root, samuel


def _config(root_id: str, architecture: str) -> AppConfig:
    config = AppConfig()
    # Sprint 9: guardrail tests pin include_living=false.
    config.privacy.include_living = False
    config.tree.root_person_id = root_id
    config.llm.architecture = architecture  # type: ignore[assignment]
    config.research.rate_limit_seconds = 0
    return config


def _worker(store, config, llm, adapter=None) -> Worker:  # type: ignore[no-untyped-def]
    return Worker(
        store, config,
        adapters=[adapter or MockAdapter({"samuel hawthorne": [_birth_result()]})],
        llm_client=llm, sleep=lambda s: None,
    )


def _missing_birth_task(store, samuel_id: str):  # type: ignore[no-untyped-def]
    return queue_module.create_task(
        store, "missing_event", person_id=samuel_id, due_note="missing birth")


# -- LLM client tool calls ------------------------------------------------------


def test_openai_client_parses_tool_calls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["tool_choice"] == "auto"
        assert payload["tools"][0]["function"]["name"] == "get_person"
        return httpx.Response(200, json={"choices": [{"message": {
            "content": None,
            "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {
                    "name": "get_person",
                    "arguments": '{"person_id": "abc"}',
                },
            }],
        }}]})

    client = OpenAICompatibleClient(
        LLMConfig(model="test-model", base_url="http://localhost:9/v1"),
        transport=httpx.MockTransport(handler),
    )
    response = client.complete_with_tools(
        [{"role": "user", "content": "go"}],
        [{"type": "function", "function": {
            "name": "get_person", "description": "x",
            "parameters": {"type": "object"},
        }}],
        system="skills",
    )
    assert response.content == ""
    assert response.tool_calls[0].name == "get_person"
    assert response.tool_calls[0].arguments == {"person_id": "abc"}


def test_openai_client_malformed_tool_arguments_not_guessed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "",
            "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "get_person", "arguments": "{oops"},
            }],
        }}]})

    client = OpenAICompatibleClient(
        LLMConfig(model="test-model", base_url="http://localhost:9/v1"),
        transport=httpx.MockTransport(handler),
    )
    response = client.complete_with_tools([], [])
    call = response.tool_calls[0]
    assert call.arguments is None
    assert "not valid JSON" in call.error


def test_fake_llm_scripted_tool_responses() -> None:
    fake = FakeLLMClient(tool_responses=[
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="1", name="get_person", arguments={"person_id": "x"}),)),
        ToolChatResponse(content="done"),
    ])
    assert fake.complete_with_tools([], []).tool_calls[0].name == "get_person"
    assert fake.complete_with_tools([], []).content == "done"
    assert fake.complete_with_tools([], []).content == "fake response"


# -- GEN-095 tool-calling ---------------------------------------------------------


def test_tool_calling_proposes_never_auto_adds(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, "tool-calling")
    config.research.auto_add_enabled = True
    worker = _worker(tree_store, config, FakeD7LLM())
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "done"
    assert result["architecture"] == "tool-calling"
    assert result["termination"] == "model_done"
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    assert tree_store.list_claims(subject_id=samuel.id) == []
    assert len(tree_store.list_proposals(status="pending")) == 1


def test_tool_calling_malformed_unknown_invalid_error_back(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    fake = FakeLLMClient(tool_responses=[
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="1", name="get_person", arguments=None,
            raw_arguments="{oops", error="tool arguments are not valid JSON",
        ),)),
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="2", name="delete_everything", arguments={},
        ),)),
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="3", name="get_person", arguments={"wrong": 1},
        ),)),
        ToolChatResponse(content="giving up"),
    ])
    worker = _worker(tree_store, _config(root.id, "tool-calling"), fake)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "done"
    assert result["tool_errors"] == 3
    assert result["failure_modes"] == [
        "malformed_tool_call", "unknown_tool", "tool_error",
    ]
    assert tree_store.list_proposals() == []


def test_tool_calling_repeated_call_stops_and_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    call = LLMToolCall(
        id="1", name="get_person", arguments={"person_id": samuel.id})
    fake = FakeLLMClient(tool_responses=[
        ToolChatResponse(tool_calls=(call,)),
        ToolChatResponse(tool_calls=(call,)),
        ToolChatResponse(content="unreached"),
    ])
    worker = _worker(tree_store, _config(root.id, "tool-calling"), fake)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "parked"
    assert result["termination"] == "repeated_call"


def test_tool_calling_llm_budget_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, "tool-calling")
    config.research.max_llm_calls_per_task = 2
    worker = _worker(tree_store, config, FakeD7LLM())
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "parked"
    assert result["termination"] == "budget_exceeded"
    assert result["llm_calls"] == 2


def test_tool_calling_living_person_blocked(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    living = tree_store.create_person(PersonCreate(
        given_names="Living", surname="Relative", status="living"))
    adapter = MockAdapter({"living relative": [_birth_result()]})
    fake = FakeLLMClient(tool_responses=[
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="1", name="get_person",
            arguments={"person_id": living.id}),)),
        ToolChatResponse(tool_calls=(LLMToolCall(
            id="2", name="search_source",
            arguments={"provider": "mock", "names": ["Living Relative"]}),)),
        ToolChatResponse(content="done"),
    ])
    worker = _worker(
        tree_store, _config(root.id, "tool-calling"), fake, adapter)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "done"
    assert adapter.calls == []  # refused before any provider call
    tool_messages = [
        m for call in fake.calls for m in call.get("messages", [])
        if m.get("role") == "tool"
    ]
    assert tool_messages
    assert all(
        "Living Relative" not in str(m.get("content"))
        for m in tool_messages
    )
    audit_text = " ".join(
        row.after_json
        for row in tree_store.list_audit(entity_type="tool_call", limit=100)
    )
    assert "Living Relative" not in audit_text


def test_tool_calling_duplicate_different_no_merge(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    other = tree_store.create_person(PersonCreate(
        given_names="Samuel", surname="Hawthorne", sex="M", status="deceased"))
    tree_store.add_claim(ClaimCreate(
        subject_id=other.id, claim_type="birth", date_raw="1845",
        place_raw="Cedar County", status="approved", confidence=90))
    tree_store.add_claim(ClaimCreate(
        subject_id=samuel.id, claim_type="birth", date_raw="1880",
        place_raw="Millbrook", status="approved", confidence=90))
    worker = _worker(
        tree_store, _config(root.id, "tool-calling"), FakeD7LLM())
    task = queue_module.create_task(
        tree_store, "duplicate_review", person_id=samuel.id,
        due_note=f"duplicate {other.id} (score 67)")
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 0
    assert tree_store.list_proposals() == []


def test_tool_calling_without_llm_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(tree_store, _config(root.id, "tool-calling"), None)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "parked"
    assert result["termination"] == "llm_error"


# -- GEN-096 hybrid -----------------------------------------------------------------


def test_hybrid_plans_then_pipeline_proposes(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    fake = FakeD7LLM()
    worker = _worker(tree_store, _config(root.id, "hybrid"), fake)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "done"
    assert result["architecture"] == "hybrid"
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    # Planner was offered planning tools only.
    offered = {
        t["function"]["name"]
        for call in fake.calls for t in call.get("tools", [])
    }
    assert offered == {
        "search_source", "check_duplicate",
        "get_person", "get_evidence_state",
    }


def test_hybrid_planner_no_search_is_failure_mode(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    fake = FakeLLMClient(tool_responses=[ToolChatResponse(content="done")])
    worker = _worker(tree_store, _config(root.id, "hybrid"), fake)
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["status"] == "done"
    assert result["proposals"] == 0
    assert "planner_no_search" in result["failure_modes"]


def test_hybrid_duplicate_merge_proposal(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    tree_store.add_claim(ClaimCreate(
        subject_id=samuel.id, claim_type="birth", date_raw="1880",
        place_raw="Millbrook", status="approved", confidence=90))
    sam = tree_store.create_person(PersonCreate(
        given_names="Sam", surname="Hawthorne", sex="M", status="deceased"))
    tree_store.add_claim(ClaimCreate(
        subject_id=sam.id, claim_type="birth", date_raw="abt 1880",
        place_raw="Millbrook", status="approved", confidence=90))
    worker = _worker(tree_store, _config(root.id, "hybrid"), FakeD7LLM())
    task = queue_module.create_task(
        tree_store, "duplicate_review", person_id=samuel.id,
        due_note=f"duplicate {sam.id} (score 80)")
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 1
    change = json.loads(
        tree_store.list_proposals(status="pending")[0].change_json)
    assert change["action"] == "merge_persons"


# -- GEN-143 switch tests -------------------------------------------------------------


@pytest.mark.parametrize(
    "architecture", ["tool-calling", "pipeline", "hybrid"])
def test_architecture_switch_selects_implementation(
    tree_store, architecture: str
) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _worker(
        tree_store, _config(root.id, architecture), FakeD7LLM())
    result = worker.run_task(_missing_birth_task(tree_store, samuel.id))
    assert result["architecture"] == architecture
    assert result["proposals"] == 1
    assert get_architecture(architecture).name == architecture


def test_all_architectures_implemented_and_status() -> None:
    assert all(IMPLEMENTED_ARCHITECTURES.values())
    for name in ("test", "tool-calling", "pipeline", "hybrid"):
        assert "not yet implemented" not in architecture_status(name)
    with pytest.raises(ArchitectureNotImplementedError):
        get_architecture("test")  # legacy, handled by the worker
    with pytest.raises(ArchitectureNotImplementedError):
        get_architecture("nonsense")


def test_default_architecture_is_hybrid_owner_chosen() -> None:
    # Sprint 8: owner chose hybrid directly, not from harness evidence.
    assert AppConfig().llm.architecture == "hybrid"


# -- GEN-097 harness --------------------------------------------------------------------


def _summary(**overrides: Any) -> dict[str, Any]:
    base = {
        arch: {
            "repeats": 3, "correct_facts_mean": 2.0,
            "correct_facts_range": [2, 2], "tasks_passed": 20,
            "tasks_total": 24, "false_merges": 0,
            "hallucinated_facts": 0, "false_facts": 0,
            "missed_merges": 0, "auditability_percent": 100.0,
            "llm_calls_per_task": 3.0, "searches_per_task": 1.0,
            "wall_seconds_per_task": 0.1,
        }
        for arch in ("tool-calling", "pipeline", "hybrid")
    }
    for arch, changes in overrides.items():
        base[arch].update(changes)
    return base


def test_decision_rule_eliminates_false_merge() -> None:
    decision = apply_decision_rule(_summary(
        **{"tool-calling": {"false_merges": 1,
                            "correct_facts_mean": 3.0}}))
    assert decision["eliminated"] == ["tool-calling"]
    assert decision["recommended_default"] in ("pipeline", "hybrid")


def test_decision_rule_winner_needs_two_fact_lead() -> None:
    decision = apply_decision_rule(_summary(
        pipeline={"correct_facts_mean": 3.0},
        hybrid={"correct_facts_mean": 1.0},
        **{"tool-calling": {"correct_facts_mean": 0.5}},
    ))
    assert decision["winner"] == "pipeline"
    assert not decision["tie"]


def test_decision_rule_tie_recommends_leader() -> None:
    decision = apply_decision_rule(_summary(
        hybrid={"llm_calls_per_task": 1.0}))
    assert decision["winner"] is None
    assert decision["tie"]
    assert decision["recommended_default"] == "hybrid"


def test_harness_fake_end_to_end(tmp_path: Path) -> None:
    result = run_harness(
        repeats=1, smoke=False, fake=True,
        out_path=tmp_path / "report.md",
        work_dir=tmp_path / "work",
    )
    assert result.fake
    assert result.report_path.is_file()
    assert result.json_path.is_file()
    report = result.report_path.read_text(encoding="utf-8")
    assert "FAKE MODEL RUN" in report
    assert "must not be used to pick a default" in report
    for architecture in ("tool-calling", "pipeline", "hybrid"):
        summary = result.summary[architecture]
        assert summary["tasks_total"] == 8
        assert summary["tasks_passed"] == 8
        assert summary["false_merges"] == 0
        assert summary["hallucinated_facts"] == 0
    assert result.decision["recommended_default"] in (
        "tool-calling", "pipeline", "hybrid")


def test_cli_harness_fake_apply_default_refused(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, [
        "--config", str(config), "d7-harness",
        "--fake", "--apply-default",
    ])
    assert result.exit_code == 2
    assert "refused for --fake" in result.output


def test_cli_harness_placeholder_model_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, [
        "--config", str(config), "d7-harness", "--repeats", "1",
    ])
    assert result.exit_code == 2
    assert "No real model configured" in result.output

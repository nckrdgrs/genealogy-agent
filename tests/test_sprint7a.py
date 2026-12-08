"""Sprint 7a: skills, guarded tools, pipeline, verifier (GEN-092/093/094/098)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from genealogy_agent.architectures import (
    ArchitectureNotImplementedError,
    BudgetExceeded,
    SkillLoadError,
    TaskBudget,
    load_skill,
    verify_extracted_claim,
)
from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.research.worker import Worker
from genealogy_agent.runner.core import SharedRunner
from genealogy_agent.tools import (
    TOOL_NAMES,
    CheckDuplicateInput,
    ExtractedClaim,
    ExtractFieldsInput,
    FetchEvidenceInput,
    GetEvidenceStateInput,
    GetPersonInput,
    ProposeClaimInput,
    ScoreEvidenceInput,
    SearchSourceInput,
    ToolContext,
    ToolPrivacyError,
    ToolRegistry,
)
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    HypothesisCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)


class ScriptedLLM(FakeLLMClient):
    """FakeLLMClient returning a scripted sequence of JSON answers."""

    def __init__(self, responses: list[Any]) -> None:
        super().__init__()
        self.responses = list(responses)

    def complete_json(self, prompt, *, system=None, schema=None):  # type: ignore[no-untyped-def]
        self.calls.append({"prompt": prompt, "system": system, "json_mode": True})
        if not self.responses:
            raise AssertionError("scripted LLM ran out of responses")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return dict(response)


def _birth_result() -> SearchResult:
    return SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        source="Parish register",
        snippet="Samuel Hawthorne was born in 1880 in Millbrook.",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )


def _supporting_extraction() -> dict[str, Any]:
    return {
        "supports": True,
        "contradicts": False,
        "reason": "register states the birth",
        "claim": {
            "claim_type": "birth",
            "value_raw": "",
            "date_raw": "1880",
            "place_raw": "Millbrook",
            "quote": "Samuel Hawthorne was born in 1880 in Millbrook",
        },
    }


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


def _config(root_id: str, architecture: str = "pipeline") -> AppConfig:
    config = AppConfig()
    config.tree.root_person_id = root_id
    config.llm.architecture = architecture  # type: ignore[assignment]
    config.research.rate_limit_seconds = 0
    return config


def _tools(store, config, *, llm=None, adapter=None, budget=None) -> ToolRegistry:  # type: ignore[no-untyped-def]
    return ToolRegistry(ToolContext(
        store=store,
        config=config,
        adapters=[adapter or MockAdapter({"samuel hawthorne": [_birth_result()]})],
        llm_client=llm,
        budget=budget or TaskBudget(
            max_searches=5, max_llm_calls=10, deadline=1e18,
            clock=lambda: 0.0,
        ),
        skill=load_skill(),
        actor="test",
        clock=lambda: 0.0,
        sleep=lambda s: None,
    ))


def _search_birth(tools: ToolRegistry, samuel_id: str) -> str:
    searched = tools.search_source(SearchSourceInput(
        provider="mock", person_id=samuel_id,
        names=["Samuel Hawthorne"], variants=["Samuel Hawthorne"],
        event_type="birth",
    ))
    assert len(searched.results) == 1
    return searched.results[0].result_ref


# -- GEN-092 skills -----------------------------------------------------------


def test_skills_file_loads_versioned() -> None:
    skill = load_skill()
    assert skill.name == "genealogy-research"
    assert skill.version == "v1"
    assert "propose_claim" in skill.text
    assert "never a source of fact" in skill.text
    assert skill.version in skill.system_prompt()
    assert skill.sha256[:12] in skill.system_prompt()


def test_skills_missing_or_unversioned_fails_clearly(tmp_path: Path) -> None:
    with pytest.raises(SkillLoadError, match="not found"):
        load_skill(tmp_path / "nope.md")
    bad = tmp_path / "SKILL.md"
    bad.write_text("# no frontmatter\n", encoding="utf-8")
    with pytest.raises(SkillLoadError, match="frontmatter"):
        load_skill(bad)


def test_changing_skills_file_changes_prompt(tree_store, tmp_path: Path) -> None:
    root, samuel = _setup_tree(tree_store)
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text(
        "---\nname: genealogy-research\nversion: v9-test\n"
        "description: test\n---\n\nCUSTOM-RULE-MARKER: always quote exactly.\n",
        encoding="utf-8",
    )
    llm = FakeLLMClient(json_response=_supporting_extraction())
    worker = Worker(
        tree_store, _config(root.id),
        adapters=[MockAdapter({"samuel hawthorne": [_birth_result()]})],
        llm_client=llm, sleep=lambda s: None, skill_path=skill_file,
    )
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["skill_version"] == "v9-test"
    assert llm.calls
    assert "CUSTOM-RULE-MARKER" in (llm.calls[0]["system"] or "")


# -- GEN-098 verifier -----------------------------------------------------------


def test_verifier_accepts_cited_exact_claim() -> None:
    result = verify_extracted_claim(
        claim_type="birth", date_raw="1880", place_raw="Millbrook",
        quote="Samuel Hawthorne was born in 1880 in Millbrook",
        citation={"source_title": "Parish register"},
        source_text="Samuel Hawthorne was born in 1880 in Millbrook.",
    )
    assert result.accepted, result.reasons


def test_verifier_rejects_hallucinated_date() -> None:
    result = verify_extracted_claim(
        claim_type="birth", date_raw="1881", place_raw="Millbrook",
        quote="Samuel Hawthorne was born in 1880 in Millbrook",
        citation={"source_title": "Parish register"},
        source_text="Samuel Hawthorne was born in 1880 in Millbrook.",
    )
    assert not result.accepted
    assert any("1881" in reason for reason in result.reasons)


def test_verifier_rejects_uncited_and_misquoted_claims() -> None:
    uncited = verify_extracted_claim(
        claim_type="birth", date_raw="1880",
        quote="born in 1880", citation=None,
        source_text="Samuel was born in 1880.",
    )
    assert not uncited.accepted
    misquoted = verify_extracted_claim(
        claim_type="birth", date_raw="1880",
        quote="born in the spring of 1880",
        citation={"source_title": "Register"},
        source_text="Samuel was born in 1880.",
    )
    assert not misquoted.accepted
    no_document = verify_extracted_claim(
        claim_type="birth", date_raw="1880", quote="born in 1880",
        citation={"source_title": "Register"}, source_text="",
    )
    assert not no_document.accepted


# -- GEN-093 tools ---------------------------------------------------------------


def test_tool_registry_exposes_eight_schemas(tree_store) -> None:
    root, _samuel = _setup_tree(tree_store)
    tools = _tools(tree_store, _config(root.id))
    assert tools.tool_names() == list(TOOL_NAMES)
    schemas = tools.tool_schemas()
    assert [s["name"] for s in schemas] == list(TOOL_NAMES)
    assert all(s["input_schema"] and s["output_schema"] for s in schemas)


def test_tools_search_fetch_extract_score_propose(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    llm = FakeLLMClient(json_response=_supporting_extraction())
    tools = _tools(tree_store, _config(root.id), llm=llm)
    result_ref = _search_birth(tools, samuel.id)
    fetched = tools.fetch_evidence(FetchEvidenceInput(result_ref=result_ref))
    assert "born in 1880" in fetched.transcription
    assert fetched.citation["source_title"] == "Parish register"
    extracted = tools.extract_fields(ExtractFieldsInput(
        evidence_ref=fetched.evidence_ref, person_id=samuel.id,
        hypothesis_statement="Samuel Hawthorne's birth is recorded in Millbrook.",
    ))
    assert extracted.supports
    assert extracted.verifier["accepted"]
    assert extracted.prompt_version == "v1"
    assert "genealogy-research" in (llm.calls[0]["system"] or "")
    scored = tools.score_evidence(ScoreEvidenceInput(
        result_ref=result_ref, person_id=samuel.id, verdict="supports"))
    assert scored.score >= 60
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id,
        due_note="missing birth")
    hypothesis = tree_store.add_hypothesis(HypothesisCreate(
        task_id=task.id,
        statement="Samuel Hawthorne's birth is recorded in Millbrook.",
    ))
    assert extracted.claim is not None
    proposed = tools.propose_claim(ProposeClaimInput(
        person_id=samuel.id, hypothesis_id=hypothesis.id,
        source_ref=fetched.evidence_ref, score_id=scored.score_id,
        claim=extracted.claim,
    ))
    assert proposed.status == "created"
    assert len(tree_store.list_proposals(status="pending")) == 1
    # Propose-only: no claim landed in the tree.
    assert tree_store.list_claims(subject_id=samuel.id) == []
    change = json.loads(
        tree_store.list_proposals(status="pending")[0].change_json)
    assert change["citation"]["source_title"] == "Parish register"
    assert "1880" in change["citation"]["quote"]
    # Every tool call audited, sanitised.
    audit = tree_store.list_audit(entity_type="tool_call", limit=100)
    assert len(audit) == tools.call_count
    assert {row.action for row in audit} >= {
        "tool:search_source", "tool:fetch_evidence", "tool:extract_fields",
        "tool:score_evidence", "tool:propose_claim",
    }


def test_propose_claim_refuses_invented_score_and_source(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    tools = _tools(tree_store, _config(root.id))
    result_ref = _search_birth(tools, samuel.id)
    fetched = tools.fetch_evidence(FetchEvidenceInput(result_ref=result_ref))
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    hypothesis = tree_store.add_hypothesis(HypothesisCreate(
        task_id=task.id, statement="birth recorded"))
    claim = ExtractedClaim(
        claim_type="birth", date_raw="1880", place_raw="Millbrook",
        quote="Samuel Hawthorne was born in 1880 in Millbrook")
    with pytest.raises(Exception, match="score_id"):
        tools.propose_claim(ProposeClaimInput(
            person_id=samuel.id, hypothesis_id=hypothesis.id,
            source_ref=fetched.evidence_ref, score_id="score:invented",
            claim=claim))
    scored = tools.score_evidence(ScoreEvidenceInput(
        result_ref=result_ref, person_id=samuel.id, verdict="supports"))
    with pytest.raises(Exception, match="source_ref"):
        tools.propose_claim(ProposeClaimInput(
            person_id=samuel.id, hypothesis_id=hypothesis.id,
            source_ref="mock:invented", score_id=scored.score_id, claim=claim))
    assert tree_store.list_proposals() == []


def test_tools_living_person_guards(tree_store) -> None:
    root, _samuel = _setup_tree(tree_store)
    living = tree_store.create_person(PersonCreate(
        given_names="Living", surname="Relative", status="living"))
    adapter = MockAdapter({"living relative": [_birth_result()]})
    llm = FakeLLMClient(json_response=_supporting_extraction())
    tools = _tools(tree_store, _config(root.id), llm=llm, adapter=adapter)
    person = tools.get_person(GetPersonInput(person_id=living.id))
    assert person.redacted and person.name == "" and person.claims == []
    with pytest.raises(ToolPrivacyError):
        tools.search_source(SearchSourceInput(
            provider="mock", names=["Living Relative"]))
    assert adapter.calls == []  # refused before any provider call
    checked = tools.check_duplicate(CheckDuplicateInput(
        person_a_id=root.id, person_b_id=living.id))
    assert checked.blocked and checked.pair is None
    # Audit rows must not leak the living name.
    audit_text = " ".join(
        row.after_json
        for row in tree_store.list_audit(entity_type="tool_call", limit=100)
    )
    assert "Living Relative" not in audit_text


def test_extract_refuses_living_subject_without_llm_call(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    living = tree_store.create_person(PersonCreate(
        given_names="Living", surname="Relative", status="living"))
    llm = FakeLLMClient(json_response=_supporting_extraction())
    tools = _tools(tree_store, _config(root.id), llm=llm)
    result_ref = _search_birth(tools, samuel.id)
    fetched = tools.fetch_evidence(FetchEvidenceInput(result_ref=result_ref))
    with pytest.raises(ToolPrivacyError):
        tools.extract_fields(ExtractFieldsInput(
            evidence_ref=fetched.evidence_ref, person_id=living.id,
            hypothesis_statement="a birth is recorded"))
    assert llm.calls == []


def test_tool_budgets_search_llm_wall_clock(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    budget = TaskBudget(
        max_searches=1, max_llm_calls=1, deadline=100.0, clock=lambda: 0.0)
    llm = ScriptedLLM([{"bad": "schema"}, _supporting_extraction()])
    tools = _tools(tree_store, _config(root.id), llm=llm, budget=budget)
    result_ref = _search_birth(tools, samuel.id)
    # Cache hit is free; a different uncached query hits the bound.
    again = tools.search_source(SearchSourceInput(
        provider="mock", person_id=samuel.id,
        names=["Samuel Hawthorne"], variants=["Samuel Hawthorne"],
        event_type="birth"))
    assert again.results and again.results[0].from_cache
    with pytest.raises(BudgetExceeded, match="search bound"):
        tools.search_source(SearchSourceInput(
            provider="mock", person_id=samuel.id,
            names=["Samuel Hawthorne"], variants=["S. Hawthorne"],
            event_type="birth"))
    fetched = tools.fetch_evidence(FetchEvidenceInput(result_ref=result_ref))
    # First extraction attempt is invalid; the retry would exceed
    # the LLM bound, so the budget error surfaces (task parks).
    with pytest.raises(BudgetExceeded, match="LLM-call bound"):
        tools.extract_fields(ExtractFieldsInput(
            evidence_ref=fetched.evidence_ref, person_id=samuel.id,
            hypothesis_statement="birth recorded"))
    expired = _tools(
        tree_store, _config(root.id),
        budget=TaskBudget(
            max_searches=5, max_llm_calls=5, deadline=10.0,
            clock=lambda: 11.0),
    )
    with pytest.raises(BudgetExceeded, match="wall-clock"):
        expired.get_person(GetPersonInput(person_id=samuel.id))


def test_get_evidence_state_reports_distance(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    tools = _tools(tree_store, _config(root.id))
    state = tools.get_evidence_state(
        GetEvidenceStateInput(person_id=samuel.id))
    assert state.approved_evidence_distance == 1
    assert state.within_evidence_limit
    root_state = tools.get_evidence_state(
        GetEvidenceStateInput(person_id=root.id))
    assert root_state.sourced_approved_claims == 2
    assert root_state.unsourced_approved_claims == 0


# -- GEN-094 pipeline ---------------------------------------------------------------


def _pipeline_worker(store, config, llm) -> Worker:  # type: ignore[no-untyped-def]
    return Worker(
        store, config,
        adapters=[MockAdapter({"samuel hawthorne": [_birth_result()]})],
        llm_client=llm, sleep=lambda s: None,
    )


def test_pipeline_proposes_never_auto_adds(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    config.research.auto_add_enabled = True  # pipeline still proposes only
    llm = FakeLLMClient(json_response=_supporting_extraction())
    worker = _pipeline_worker(tree_store, config, llm)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["architecture"] == "pipeline"
    assert result["proposals"] == 1
    assert result["auto_added"] == 0
    assert len(tree_store.list_proposals(status="pending")) == 1
    assert tree_store.list_claims(subject_id=samuel.id) == []


def test_pipeline_invalid_json_retries_once_then_lead(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    llm = ScriptedLLM([{"nonsense": True}] * 20)
    worker = _pipeline_worker(tree_store, _config(root.id), llm)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["proposals"] == 0
    assert tree_store.list_proposals() == []
    assert result["findings"] >= 1  # leads recorded, nothing guessed


def test_pipeline_retry_recovers_valid_extraction(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    llm = ScriptedLLM(
        [{"nonsense": True}, _supporting_extraction()]
        + [_supporting_extraction()] * 10
    )
    worker = _pipeline_worker(tree_store, _config(root.id), llm)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["proposals"] == 1


def test_pipeline_hallucinated_date_never_proposed(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    hallucinated = _supporting_extraction()
    hallucinated["claim"] = {
        **hallucinated["claim"], "date_raw": "1881",
    }
    llm = FakeLLMClient(json_response=hallucinated)
    worker = _pipeline_worker(tree_store, _config(root.id), llm)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["proposals"] == 0
    assert tree_store.list_proposals() == []
    assert tree_store.list_claims(subject_id=samuel.id) == []


def test_pipeline_without_llm_records_leads(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    worker = _pipeline_worker(tree_store, _config(root.id), None)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["proposals"] == 0
    assert result["llm_calls"] == 0
    assert result["findings"] >= 1


def test_pipeline_duplicate_judge_different_no_merge(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    other = tree_store.create_person(PersonCreate(
        given_names="Samuel", surname="Hawthorne", sex="M", status="deceased"))
    tree_store.add_claim(ClaimCreate(
        subject_id=other.id, claim_type="birth", date_raw="1845",
        place_raw="Cedar County", status="approved", confidence=90))
    llm = FakeLLMClient(json_response={
        "verdict": "different",
        "justification": "different birth years and counties",
    })
    worker = _pipeline_worker(tree_store, _config(root.id), llm)
    task = queue_module.create_task(
        tree_store, "duplicate_review", person_id=samuel.id,
        due_note=f"duplicate {other.id} (score 67)")
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 0
    assert tree_store.list_proposals() == []
    assert tree_store.get_person(other.id) is not None


def test_default_test_architecture_is_legacy(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, architecture="test")
    llm = FakeLLMClient(json_response={
        "supports": True, "contradicts": False, "reason": "matches"})
    worker = _pipeline_worker(tree_store, config, llm)
    task = queue_module.create_task(
        tree_store, "missing_event", person_id=samuel.id, due_note="missing birth")
    result = worker.run_task(task)
    assert result["proposals"] == 1
    assert "architecture" not in result  # legacy result shape unchanged


@pytest.mark.parametrize("architecture", ["tool-calling", "hybrid"])
def test_unimplemented_architectures_fail_clearly(tree_store, architecture) -> None:  # type: ignore[no-untyped-def]
    root, _samuel = _setup_tree(tree_store)
    with pytest.raises(
        ArchitectureNotImplementedError, match="not yet implemented.*Sprint 7b"
    ):
        Worker(
            tree_store, _config(root.id, architecture=architecture),
            adapters=[], llm_client=None, sleep=lambda s: None,
        )


def test_runner_reports_unimplemented_architecture(tree_store, tmp_path: Path) -> None:
    root, _samuel = _setup_tree(tree_store)
    runner = SharedRunner(
        tree_store, _config(root.id, architecture="hybrid"),
        tmp_path / "logs", adapters=[], llm_client=None,
        sleep=lambda s: None,
    )
    result = runner.run_sprint(mode="manual", max_tasks=1)
    assert result.errors == 1
    assert "not yet implemented" in result.summary["task_results"][0]["error"]
    assert result.report_path.is_file()
    assert "not yet implemented" in result.report_path.read_text(encoding="utf-8")

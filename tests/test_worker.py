"""Worker (GEN-048/050): bounded, resumable, idempotent, never auto-adds."""

from __future__ import annotations

from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import hypotheses as hyp_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    AdapterRateLimited,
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


class FakeClock:
    """A controllable clock for wall-clock bound tests."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _birth_result():
    return SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )


def _setup_tree(store):
    """Root Elias (approved+cited birth) + Samuel (no birth claim)."""
    root = store.create_person(
        PersonCreate(given_names="Elias", surname="Hawthorne", sex="M", status="deceased")
    )
    samuel = store.create_person(
        PersonCreate(given_names="Samuel", surname="Hawthorne", sex="M", status="deceased")
    )
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=root.id, family_id=family.id, role="child")
    )
    store.add_person_to_family(
        PersonFamilyCreate(person_id=samuel.id, family_id=family.id, role="spouse")
    )
    claim = store.add_claim(
        ClaimCreate(
            subject_id=root.id, claim_type="birth", date_raw="1850",
            status="approved", confidence=90,
        )
    )
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    # Elias is deceased, so give him a cited death claim too —
    # otherwise the gap scan opens a "missing death" task for him
    # that outranks Samuel's missing birth.
    death = store.add_claim(
        ClaimCreate(
            subject_id=root.id, claim_type="death", date_raw="1920",
            status="approved", confidence=90,
        )
    )
    store.add_citation(CitationCreate(claim_id=death.id, source_id=source.id))
    return root, samuel


def _config(root_id, **overrides):
    config = AppConfig()
    # Sprint 8: shipped default is hybrid; these tests exercise
    # the legacy worker judge with a JSON-only fake.
    config.llm.architecture = "test"
    # Sprint 9: shipped default include_living=true; these tests
    # assert the guardrail behaviour (include_living=false).
    config.privacy.include_living = False
    config.tree.root_person_id = root_id
    for key, value in overrides.items():
        setattr(config.research, key, value)
    return config


def _supporting_llm():
    return FakeLLMClient(
        json_response={
            "supports": True, "contradicts": False,
            "confidence": 80, "reason": "matches name and place",
        }
    )


def _worker(store, config, **kwargs):
    kwargs.setdefault("adapters", [MockAdapter({"samuel hawthorne": [_birth_result()]})])
    kwargs.setdefault("llm_client", _supporting_llm())
    kwargs.setdefault("clock", FakeClock())
    kwargs.setdefault("sleep", lambda s: None)
    return Worker(store, config, **kwargs)


def _missing_birth_task(store, person_id):
    return queue_module.create_task(
        store, "missing_event", person_id=person_id, due_note="missing birth"
    )


def test_worker_proposes_but_never_auto_adds(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert result["proposals"] == 1
    assert result["findings"] >= 1
    # A proposal is waiting for review — but no claim was auto-added.
    assert len(tree_store.list_proposals(status="pending")) == 1
    assert tree_store.list_claims(subject_id=samuel.id) == []
    # The hypothesis was supported, the finding recorded incrementally.
    hypotheses = tree_store.list_hypotheses(task.id)
    assert any(h.status == "supported" for h in hypotheses)


def test_worker_rerun_is_idempotent(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    worker.run_task(task)
    findings_first = len(tree_store.list_proposals())
    assert findings_first == 1
    # Re-open the finished task and run it again: nothing duplicates.
    tree_store.set_task_status(task.id, "open")
    result = worker.run_task(task)
    assert result["status"] == "parked"  # all hypotheses resolved
    assert len(tree_store.list_proposals()) == 1
    assert len(tree_store.list_claims(subject_id=samuel.id)) == 0


def test_worker_search_bound_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, max_searches_per_task=1)
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["status"] == "parked"
    assert "search bound" in result["park_reason"]
    assert result["searches"] == 1
    assert tree_store.get_research_task(task.id).status == "parked"


def test_worker_llm_bound_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, max_llm_calls_per_task=1)
    adapter = MockAdapter(
        {"samuel hawthorne": [_birth_result(), _birth_result()]}
    )
    worker = _worker(tree_store, config, adapters=[adapter])
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["status"] == "parked"
    assert "LLM-call bound" in result["park_reason"]
    assert result["llm_calls"] == 1


def test_worker_wall_clock_bound_parks(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, max_task_minutes=10)
    clock = FakeClock()
    worker = _worker(tree_store, config, clock=clock)
    task = _missing_birth_task(tree_store, samuel.id)
    # The clock reads 0 when the deadline is set, then jumps past
    # the 10-minute deadline mid-task.
    calls = {"n": 0}

    def jumping_clock():
        calls["n"] += 1
        return 0.0 if calls["n"] == 1 else 1000.0

    worker.clock = jumping_clock
    result = worker.run_task(task)
    assert result["status"] == "parked"
    assert "wall-clock bound" in result["park_reason"]


def test_worker_crash_resume(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    crashing = MockAdapter(
        {"samuel hawthorne": [_birth_result()]},
        fail_on={"s. hawthorne": RuntimeError("boom")},
    )
    worker = _worker(tree_store, config, adapters=[crashing])
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    # The crash left the task in progress with a partial log.
    assert result["status"] == "in_progress"
    assert "boom" in result["error"]
    assert result["findings"] == 1  # first variant's finding survived
    assert tree_store.get_research_task(task.id).status == "in_progress"
    # Resume with a working adapter: no duplicate findings or proposals.
    worker2 = _worker(tree_store, config)
    resumed = worker2.run_task(tree_store.get_research_task(task.id))
    assert resumed["status"] == "done"
    assert resumed["proposals"] == 0  # the first run's proposal stands
    assert len(tree_store.list_proposals()) == 1


def test_worker_blocked_adapter_is_skipped(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    adapter = MockAdapter(
        fail_on={"hawthorne": AdapterRateLimited("mock")},
    )
    worker = _worker(tree_store, config, adapters=[adapter])
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["status"] in ("in_progress", "done")
    assert "mock" in worker._blocked_adapters
    assert result["findings"] == 0  # nothing came back, nothing invented


def test_worker_blocks_living_person(tree_store) -> None:
    living = tree_store.create_person(
        PersonCreate(given_names="Ada", surname="Hawthorne", sex="F", status="living")
    )
    config = _config(living.id)
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, living.id)
    result = worker.run_task(task)
    assert result["status"] == "blocked"
    assert tree_store.get_research_task(task.id).status == "blocked"
    assert len(worker.adapters[0].calls) == 0  # nothing was sent out


def test_max_attempts_parks_with_next_try_note(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id, max_attempts_per_hypothesis=3)
    worker = _worker(tree_store, config)
    task = _missing_birth_task(tree_store, samuel.id)
    hypotheses = hyp_module.generate_hypotheses(tree_store, task.id)
    for _ in range(3):
        tree_store.bump_hypothesis_attempts(hypotheses[0].id)
    result = worker.run_task(task)
    assert result["status"] == "parked"
    assert "next try" in result["park_reason"]
    assert "3 attempts" in result["park_reason"]


def test_run_once_works_top_task(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(tree_store, config)
    summary = worker.run_once(max_tasks=1)
    assert summary["tasks_attempted"] == 1
    assert summary["proposals"] == 1
    assert summary["errors"] == 0


def test_no_judge_means_leads_only(tree_store) -> None:
    root, samuel = _setup_tree(tree_store)
    config = _config(root.id)
    worker = _worker(tree_store, config, llm_client=None)
    task = _missing_birth_task(tree_store, samuel.id)
    result = worker.run_task(task)
    assert result["proposals"] == 0
    assert result["findings"] >= 1
    assert tree_store.list_proposals() == []

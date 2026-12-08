"""Conflict detection (GEN-032, SPEC §8 conflict rule)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from genealogy_agent.cli import app
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FindingCreate,
    HypothesisCreate,
    PersonCreate,
    ResearchTaskCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

runner = CliRunner()


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "tree:\n  generations_target: 4\n"
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    return config


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _person_with_conflicting_births(tree_store: TreeStore) -> str:
    """John Smith with two different approved, cited birth years."""
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    census = tree_store.add_source(
        SourceCreate(title="1850 US Census", type="census")
    )
    parish = tree_store.add_source(
        SourceCreate(title="Parish register", type="register")
    )
    for date_raw, source in (("1842", census), ("1845", parish)):
        claim = tree_store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="birth", date_raw=date_raw,
                status="approved", confidence=85,
            )
        )
        tree_store.add_citation(
            CitationCreate(claim_id=claim.id, source_id=source.id)
        )
    return person.id


def test_direct_contradiction_detected_with_both_sources(tree_store) -> None:
    person_id = _person_with_conflicting_births(tree_store)
    conflicts = conflicts_module.detect_conflicts(tree_store)
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict.subject_id == person_id
    assert conflict.claim_type == "birth"
    assert len(conflict.claims) == 2
    sources = conflicts_module.conflict_sources(tree_store, conflict)
    titles = {t for titles in sources.values() for t in titles}
    assert titles == {"1850 US Census", "Parish register"}
    assert "1842" in conflict.describe() and "1845" in conflict.describe()


def test_same_value_twice_is_not_a_conflict(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    for _ in range(2):
        tree_store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="birth", date_raw="1842",
                status="approved", confidence=85,
            )
        )
    assert conflicts_module.detect_conflicts(tree_store) == []


def test_proposed_claims_do_not_create_conflicts(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=85,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1845",
            status="proposed", confidence=70,
        )
    )
    assert conflicts_module.detect_conflicts(tree_store) == []


def test_multi_valued_facts_never_conflict(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    for place in ("Ohio", "Indiana"):
        tree_store.add_claim(
            ClaimCreate(
                subject_id=person.id, claim_type="residence", value_raw=place,
                date_raw="1870", status="approved", confidence=80,
            )
        )
    assert conflicts_module.detect_conflicts(tree_store) == []


def test_conflict_forces_finding_to_propose(tree_store) -> None:
    person_id = _person_with_conflicting_births(tree_store)
    task = tree_store.create_research_task(
        ResearchTaskCreate(type="missing_event", person_id=person_id, priority=50)
    )
    hypothesis = tree_store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="John was born 1842")
    )
    finding = tree_store.add_finding(
        FindingCreate(
            hypothesis_id=hypothesis.id, confidence=95, outcome="auto_add",
            summary="strong match",
        )
    )
    proposal = review_module.force_propose_on_conflict(
        tree_store,
        finding.id,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1842",
            },
        },
    )
    assert proposal is not None
    assert proposal.status == "pending"
    assert tree_store.get_finding(finding.id).outcome == "propose"
    assert proposal.finding_id == finding.id


def test_no_conflict_nothing_forced(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    task = tree_store.create_research_task(
        ResearchTaskCreate(type="missing_event", person_id=person.id, priority=50)
    )
    hypothesis = tree_store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="John was born 1842")
    )
    finding = tree_store.add_finding(
        FindingCreate(
            hypothesis_id=hypothesis.id, confidence=95, outcome="auto_add",
            summary="strong match",
        )
    )
    assert (
        review_module.force_propose_on_conflict(
            tree_store, finding.id, {"action": "keep_separate"}
        )
        is None
    )
    assert tree_store.get_finding(finding.id).outcome == "auto_add"


def test_conflict_tasks_synced_and_resolved(tree_store) -> None:
    person_id = _person_with_conflicting_births(tree_store)
    synced = conflicts_module.sync_conflict_tasks(tree_store)
    assert synced == {"created": 1, "resolved": 0}
    assert conflicts_module.sync_conflict_tasks(tree_store) == {
        "created": 0, "resolved": 0,
    }  # idempotent
    tasks = tree_store.list_research_tasks(status="open")
    assert len(tasks) == 1 and tasks[0].type == "conflict"
    # Resolve the conflict by rejecting one side; the task closes.
    claims = tree_store.list_claims(subject_id=person_id, claim_type="birth")
    tree_store.reject_claim(claims[0].id)
    assert conflicts_module.detect_conflicts(tree_store) == []
    synced = conflicts_module.sync_conflict_tasks(tree_store)
    assert synced == {"created": 0, "resolved": 1}
    assert tree_store.list_research_tasks(status="open") == []


def test_cli_conflicts(isolated: Path) -> None:
    config = _write_config(isolated)
    _person_with_conflicting_births(TreeStore(isolated / "data"))
    result = runner.invoke(app, ["--config", str(config), "conflicts"])
    assert result.exit_code == 0, result.output
    assert "John Smith" in result.output
    assert "1842" in result.output and "1845" in result.output
    assert "1 created" in result.output
    result = runner.invoke(app, ["--config", str(config), "queue"])
    assert result.exit_code == 0, result.output
    assert "conflict" in result.output

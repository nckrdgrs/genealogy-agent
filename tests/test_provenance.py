"""Full provenance tables (GEN-014): tasks, hypotheses, findings,
proposals, audit log, runs."""

from __future__ import annotations

import json

from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FindingCreate,
    HypothesisCreate,
    PersonCreate,
    ProposalCreate,
    ResearchTaskCreate,
    RunCreate,
)


def test_research_task_hypothesis_finding_chain(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    task = tree_store.create_research_task(
        ResearchTaskCreate(type="missing_event", person_id=person.id, priority=10)
    )
    assert task.status == "open"
    assert task.attempts == 0
    hypothesis = tree_store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="John Smith was born in 1842 in Ohio")
    )
    assert hypothesis.status == "open"
    finding = tree_store.add_finding(
        FindingCreate(
            hypothesis_id=hypothesis.id,
            confidence=72,
            outcome="propose",
            summary="Census lists John Smith, age 28, in Ohio",
            score_breakdown={"source_type": 30, "directness": 25, "consistency": 17},
        )
    )
    assert finding.outcome == "propose"
    assert json.loads(finding.score_breakdown_json)["directness"] == 25
    tree_store.set_hypothesis_status(hypothesis.id, "supported")
    tree_store.set_task_status(task.id, "done")
    assert len(tree_store.list_research_tasks(status="done")) == 1
    assert len(tree_store.list_research_tasks(status="open")) == 0


def test_proposal_review_flow(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    task = tree_store.create_research_task(ResearchTaskCreate(type="missing_event"))
    hypothesis = tree_store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="John was born 1842")
    )
    finding = tree_store.add_finding(
        FindingCreate(hypothesis_id=hypothesis.id, confidence=70, outcome="propose")
    )
    proposal = tree_store.add_proposal(
        ProposalCreate(
            finding_id=finding.id,
            change={"action": "add_claim", "subject_id": person.id,
                    "claim_type": "birth", "date_raw": "1842"},
        )
    )
    assert proposal.status == "pending"
    assert json.loads(proposal.change_json)["claim_type"] == "birth"
    reviewed = tree_store.review_proposal(
        proposal.id, "approved", reviewed_by="owner", review_note="matches the Bible record"
    )
    assert reviewed is not None
    assert reviewed.status == "approved"
    assert reviewed.reviewed_by == "owner"
    assert reviewed.reviewed_at is not None
    assert len(tree_store.list_proposals(status="pending")) == 0
    assert len(tree_store.list_proposals(status="approved")) == 1


def test_every_tree_change_has_before_after_audit(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    tree_store.update_claim(claim.id, confidence=80)
    tree_store.approve_claim(claim.id)
    audit = tree_store.list_audit(entity_type="claim", entity_id=claim.id)
    by_action = {row.action: row for row in audit}
    assert "add_claim" in by_action
    assert json.loads(by_action["add_claim"].before_json) == {}
    assert json.loads(by_action["add_claim"].after_json)["date_norm"] == "1842"
    assert "update_claim" in by_action
    update = by_action["update_claim"]
    assert json.loads(update.before_json)["confidence"] == 0
    assert json.loads(update.after_json)["confidence"] == 80
    assert "approve_claim" in by_action
    person_audit = tree_store.list_audit(entity_type="person", entity_id=person.id)
    assert any(row.action == "create_person" for row in person_audit)


def test_audit_rows_carry_run_id_and_actor(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith"), actor="agent"
    )
    audit = tree_store.list_audit(entity_type="person", entity_id=person.id)
    assert len(audit) == 1
    assert audit[0].actor == "agent"
    assert audit[0].run_id == tree_store.run_id


def test_runs_start_and_finish(tree_store) -> None:
    run = tree_store.start_run(RunCreate(run_id="test-run-1"))
    assert run.ended_at is None
    finished = tree_store.finish_run(
        "test-run-1", tasks_attempted=3, findings_count=2, errors=0
    )
    assert finished is not None
    assert finished.ended_at is not None
    assert finished.tasks_attempted == 3
    assert finished.findings_count == 2
    assert tree_store.finish_run("no-such-run") is None
    assert len(tree_store.list_runs()) == 1


def test_finding_rejects_unknown_hypothesis(tree_store) -> None:
    import pytest

    with pytest.raises(ValueError, match="no such hypothesis"):
        tree_store.add_finding(
            FindingCreate(hypothesis_id="x" * 32, confidence=50, outcome="lead")
        )

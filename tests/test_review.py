"""Human review actions (GEN-112, FR-V2/V3)."""

from __future__ import annotations

import json

import pytest

from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    PersonCreate,
    ProposalCreate,
)
from genealogy_agent.tree.store import TreeStore


def _person(store: TreeStore, given: str = "John") -> str:
    return store.create_person(
        PersonCreate(given_names=given, surname="Smith", sex="M", status="deceased")
    ).id


def _propose_add_birth(store: TreeStore, person_id: str, date_raw: str = "1842"):
    return review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person_id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": date_raw,
                "confidence": 80,
            },
        },
    )


def _propose_merge(store: TreeStore, keep_id: str, remove_id: str):
    return review_module.propose_change(
        store,
        {
            "action": "merge_persons",
            "keep_person_id": keep_id,
            "remove_person_id": remove_id,
        },
    )


def test_approve_applies_change_and_keeps_reason(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    result = review_module.review_action(
        tree_store, proposal.id, "approve",
        reason="matches the parish register", reviewed_by="owner",
    )
    assert result["status"] == "approved"
    assert result["applied"]["applied"] == "add_claim"
    claims = tree_store.list_claims(subject_id=person_id, claim_type="birth")
    assert len(claims) == 1
    assert claims[0].status == "preferred"  # approved → preferred by the selector
    assert claims[0].date_raw == "1842"
    reviewed = tree_store.get_proposal(proposal.id)
    assert reviewed is not None
    assert reviewed.review_note == "matches the parish register"
    assert reviewed.reviewed_by == "owner"
    assert reviewed.reviewed_at is not None
    audit = tree_store.list_audit(entity_type="proposal", entity_id=proposal.id)
    assert any(row.action == "review_proposal" for row in audit)


def test_approve_requires_reason(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    with pytest.raises(ValueError, match="reason is required"):
        review_module.review_action(tree_store, proposal.id, "approve", reason="  ")
    with pytest.raises(ValueError, match="unknown review action"):
        review_module.review_action(
            tree_store, proposal.id, "shred", reason="nope"
        )


def test_reject_keeps_reason_and_is_not_reproposed(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    review_module.review_action(
        tree_store, proposal.id, "reject", reason="wrong person"
    )
    assert tree_store.get_proposal(proposal.id).status == "rejected"
    # The tree is unchanged.
    assert tree_store.list_claims(subject_id=person_id) == []
    # The identical change cannot be proposed again.
    with pytest.raises(ValueError, match="already rejected: wrong person"):
        _propose_add_birth(tree_store, person_id)
    # A different change still can.
    _propose_add_birth(tree_store, person_id, date_raw="1843")


def test_deferred_proposal_can_be_reviewed_later(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    review_module.review_action(
        tree_store, proposal.id, "defer", reason="check the census first"
    )
    assert tree_store.get_proposal(proposal.id).status == "deferred"
    result = review_module.review_action(
        tree_store, proposal.id, "approve", reason="census confirms it"
    )
    assert result["status"] == "approved"
    assert len(tree_store.list_claims(subject_id=person_id)) == 1


def test_reviewed_proposal_cannot_be_reviewed_again(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    review_module.review_action(tree_store, proposal.id, "reject", reason="no")
    with pytest.raises(ValueError, match="not open for review"):
        review_module.review_action(tree_store, proposal.id, "approve", reason="yes")


def test_approve_with_edit_overrides_fields(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id, date_raw="1842")
    review_module.review_action(
        tree_store, proposal.id, "approve_with_edit",
        reason="year was misread", edits={"date_raw": "1843"},
    )
    claims = tree_store.list_claims(subject_id=person_id, claim_type="birth")
    assert claims[0].date_raw == "1843"
    with pytest.raises(ValueError, match="approve_with_edit needs edits"):
        proposal2 = _propose_add_birth(tree_store, person_id, date_raw="1844")
        review_module.review_action(
            tree_store, proposal2.id, "approve_with_edit", reason="x"
        )


def test_merge_duplicate_moves_everything(tree_store) -> None:
    keep_id = _person(tree_store, "John")
    remove_id = _person(tree_store, "Jon")
    tree_store.add_claim(
        ClaimCreate(
            subject_id=remove_id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=remove_id, claim_type="residence", value_raw="Ohio",
            date_raw="1870", status="approved", confidence=70,
        )
    )
    proposal = _propose_merge(tree_store, keep_id, remove_id)
    result = review_module.review_action(
        tree_store, proposal.id, "merge_duplicate", reason="same person"
    )
    assert result["status"] == "approved"
    assert tree_store.get_person(remove_id) is None
    assert tree_store.get_person(keep_id) is not None
    claims = tree_store.list_claims(subject_id=keep_id)
    assert {c.claim_type for c in claims} == {"birth", "residence"}
    variants = tree_store.list_name_variants(keep_id)
    assert any(v.value_raw == "Jon Smith" for v in variants)


def test_merge_duplicate_wrong_proposal_type(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    with pytest.raises(ValueError, match="needs a merge_persons proposal"):
        review_module.review_action(
            tree_store, proposal.id, "merge_duplicate", reason="x"
        )


def test_keep_separate_records_the_decision(tree_store) -> None:
    keep_id = _person(tree_store, "John")
    remove_id = _person(tree_store, "Jon")
    proposal = _propose_merge(tree_store, keep_id, remove_id)
    result = review_module.review_action(
        tree_store, proposal.id, "keep_separate",
        reason="different birth counties",
    )
    assert result["status"] == "approved"
    assert result["applied"]["applied"] == "keep_separate"
    # Nobody was merged.
    assert tree_store.get_person(keep_id) is not None
    assert tree_store.get_person(remove_id) is not None
    reviewed = tree_store.get_proposal(proposal.id)
    assert reviewed is not None
    assert reviewed.review_note == "different birth counties"


def test_proposal_diff_and_person_resolution(tree_store) -> None:
    person_id = _person(tree_store)
    proposal = _propose_add_birth(tree_store, person_id)
    assert review_module.proposal_person_id(tree_store, proposal) == person_id
    diff = review_module.proposal_diff(tree_store, proposal)
    assert "John Smith" in diff and "1842" in diff
    merge = _propose_merge(tree_store, person_id, _person(tree_store, "Jon"))
    assert "Merge Jon Smith into John Smith" in review_module.proposal_diff(
        tree_store, merge
    )


def test_unknown_change_action_fails_on_apply(tree_store) -> None:
    proposal = tree_store.add_proposal(
        ProposalCreate(change={"action": "teleport", "where": "moon"})
    )
    with pytest.raises(ValueError, match="unknown proposal change action"):
        review_module.review_action(
            tree_store, proposal.id, "approve", reason="ok"
        )
    # The proposal is still pending (apply failed before the review).
    assert tree_store.get_proposal(proposal.id).status == "pending"
    assert json.loads(tree_store.get_proposal(proposal.id).change_json)["action"] == "teleport"

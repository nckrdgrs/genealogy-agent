"""Undo from the audit log (GEN-113, FR-T7)."""

from __future__ import annotations

import pytest

from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    PersonCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore


def _audit_for(store: TreeStore, action: str, entity_id: str):
    for row in store.list_audit(entity_type="claim", limit=1000):
        if row.action == action and row.entity_id == entity_id:
            return row
    for row in store.list_audit(limit=1000):
        if row.action == action and row.entity_id == entity_id:
            return row
    raise AssertionError(f"no audit row for {action} {entity_id}")


def test_undo_add_claim_removes_it(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    assert tree_store.get_claim(claim.id) is not None
    entry = _audit_for(tree_store, "add_claim", claim.id)
    result = tree_store.revert_audit_entry(entry.id, actor="user")
    assert result["result"] == "reverted"
    assert tree_store.get_claim(claim.id) is None
    # The revert itself is logged.
    revert_rows = [
        r for r in tree_store.list_audit(limit=1000)
        if r.action == "revert_audit_entry" and r.entity_id == entry.id
    ]
    assert len(revert_rows) == 1


def test_undo_update_claim_restores_before_values(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    tree_store.update_claim(claim.id, date_raw="1843")
    assert tree_store.get_claim(claim.id).date_raw == "1843"
    entry = _audit_for(tree_store, "update_claim", claim.id)
    tree_store.revert_audit_entry(entry.id, actor="user")
    assert tree_store.get_claim(claim.id).date_raw == "1842"


def test_undo_approve_claim_restores_proposed(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="proposed", confidence=80,
        )
    )
    tree_store.approve_claim(claim.id)
    assert tree_store.get_claim(claim.id).status in ("approved", "preferred")
    entry = _audit_for(tree_store, "approve_claim", claim.id)
    tree_store.revert_audit_entry(entry.id, actor="user")
    assert tree_store.get_claim(claim.id).status == "proposed"


def test_undo_delete_claim_restores_it(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    tree_store.delete_claim(claim.id)
    assert tree_store.get_claim(claim.id) is None
    entry = _audit_for(tree_store, "delete_claim", claim.id)
    tree_store.revert_audit_entry(entry.id, actor="user")
    restored = tree_store.get_claim(claim.id)
    assert restored is not None
    assert restored.date_raw == "1842"


def test_undo_twice_reports_already_gone(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    entry = _audit_for(tree_store, "add_claim", claim.id)
    tree_store.revert_audit_entry(entry.id, actor="user")
    result = tree_store.revert_audit_entry(entry.id, actor="user")
    assert result["result"] == "already_gone"


def test_undo_irreversible_action_fails(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    entry = _audit_for(tree_store, "create_person", person.id)
    # create_person IS reversible while nothing references the person…
    tree_store.revert_audit_entry(entry.id, actor="user")
    assert tree_store.get_person(person.id) is None
    # …but a revert entry cannot itself be reverted.
    revert_rows = [
        r for r in tree_store.list_audit(limit=1000)
        if r.action == "revert_audit_entry"
    ]
    assert revert_rows
    with pytest.raises(ValueError, match="cannot itself be reverted"):
        tree_store.revert_audit_entry(revert_rows[0].id, actor="user")
    with pytest.raises(ValueError, match="no such audit entry"):
        tree_store.revert_audit_entry("missing", actor="user")


def test_undo_create_person_refused_when_claims_reference_it(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    entry = _audit_for(tree_store, "create_person", person.id)
    with pytest.raises(ValueError, match="claims or family memberships"):
        tree_store.revert_audit_entry(entry.id, actor="user")


def test_undo_add_citation_removes_it(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    source = tree_store.add_source(
        SourceCreate(title="Parish register", type="register")
    )
    citation = tree_store.add_citation(
        CitationCreate(claim_id=claim.id, source_id=source.id, page="3")
    )
    entry = _audit_for(tree_store, "add_citation", citation.id)
    tree_store.revert_audit_entry(entry.id, actor="user")
    assert tree_store.list_citations(claim_id=claim.id) == []

"""Evidence-distance decay (D10, SPEC §10.1)."""

from __future__ import annotations

import pytest

from genealogy_agent.tree import distance as distance_module
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore


def _family_chain(store: TreeStore) -> tuple[str, str, str]:
    """root — parent — grandparent, linked by families."""
    root = store.create_person(
        PersonCreate(given_names="Elias", surname="Hawthorne", sex="M", status="deceased")
    )
    parent = store.create_person(
        PersonCreate(given_names="Samuel", surname="Hawthorne", sex="M", status="deceased")
    )
    grand = store.create_person(
        PersonCreate(
            given_names="Thomas", surname="Hawthorne", sex="M", status="deceased"
        )
    )
    f1 = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=root.id, family_id=f1.id, role="child")
    )
    store.add_person_to_family(
        PersonFamilyCreate(person_id=parent.id, family_id=f1.id, role="spouse")
    )
    f2 = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=parent.id, family_id=f2.id, role="child")
    )
    store.add_person_to_family(
        PersonFamilyCreate(person_id=grand.id, family_id=f2.id, role="spouse")
    )
    return root.id, parent.id, grand.id


def _give_approved_evidence(store: TreeStore, person_id: str) -> None:
    claim = store.add_claim(
        ClaimCreate(
            subject_id=person_id, claim_type="birth", date_raw="1880",
            status="approved", confidence=90,
        )
    )
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))


def test_distance_zero_for_person_with_approved_evidence(tree_store) -> None:
    root_id, _, _ = _family_chain(tree_store)
    _give_approved_evidence(tree_store, root_id)
    assert distance_module.approved_evidence_distance(tree_store, root_id) == 0


def test_distance_counts_family_steps(tree_store) -> None:
    root_id, parent_id, grand_id = _family_chain(tree_store)
    _give_approved_evidence(tree_store, root_id)
    assert distance_module.approved_evidence_distance(tree_store, parent_id) == 1
    assert distance_module.approved_evidence_distance(tree_store, grand_id) == 2


def test_proposed_evidence_does_not_count(tree_store) -> None:
    root_id, parent_id, _ = _family_chain(tree_store)
    store = tree_store
    claim = store.add_claim(
        ClaimCreate(
            subject_id=root_id, claim_type="birth", date_raw="1880",
            status="proposed", confidence=90,
        )
    )
    source = store.add_source(SourceCreate(title="Parish register", type="register"))
    store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
    assert distance_module.approved_evidence_distance(store, parent_id) is None


def test_no_approved_evidence_anywhere_is_none(tree_store) -> None:
    root_id, _, _ = _family_chain(tree_store)
    assert distance_module.approved_evidence_distance(tree_store, root_id) is None
    with pytest.raises(ValueError, match="no such person"):
        distance_module.approved_evidence_distance(tree_store, "missing")


def test_decayed_priority(tree_store) -> None:
    assert distance_module.decayed_priority(100.0, 0, 0.85) == 100.0
    assert distance_module.decayed_priority(100.0, 1, 0.85) == pytest.approx(85.0)
    assert distance_module.decayed_priority(100.0, 2, 0.85) == pytest.approx(72.25)
    assert distance_module.decayed_priority(100.0, None, 0.85) == 0.0  # parked

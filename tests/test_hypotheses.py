"""Hypothesis generation (GEN-041): logged before searching, falsifiable."""

from __future__ import annotations

import pytest

from genealogy_agent.research import hypotheses as hyp_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
)


def _family(store):
    """Root with parents, so templates have relatives to draw on."""
    root = store.create_person(
        PersonCreate(given_names="Elias", surname="Hawthorne", sex="M", status="deceased")
    )
    father = store.create_person(
        PersonCreate(given_names="Samuel", surname="Hawthorne", sex="M", status="deceased")
    )
    mother = store.create_person(
        PersonCreate(given_names="Ruth", surname="Hawthorne", sex="F", status="deceased")
    )
    family = store.create_family(FamilyCreate(type="married"))
    store.add_person_to_family(
        PersonFamilyCreate(person_id=root.id, family_id=family.id, role="child")
    )
    store.add_person_to_family(
        PersonFamilyCreate(person_id=father.id, family_id=family.id, role="spouse")
    )
    store.add_person_to_family(
        PersonFamilyCreate(person_id=mother.id, family_id=family.id, role="spouse")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=father.id, claim_type="birth", date_raw="1880",
            place_raw="Millbrook", status="approved", confidence=90,
        )
    )
    return root, father, mother


def _missing_birth_task(store, person_id):
    return queue_module.create_task(
        store, "missing_event", person_id=person_id, due_note="missing birth"
    )


def test_one_to_three_hypotheses(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    made = hyp_module.generate_hypotheses(tree_store, task.id)
    assert 1 <= len(made) <= 3
    assert all(h.status == "open" for h in made)


def test_hypotheses_use_relatives_facts(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    made = hyp_module.generate_hypotheses(tree_store, task.id)
    joined = " ".join(h.statement for h in made)
    # Father born 1880 in Millbrook: range 1895–1925, place Millbrook.
    assert "Millbrook" in joined
    assert "1895" in joined and "1925" in joined


def test_regeneration_reuses_open_ones(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    first = hyp_module.generate_hypotheses(tree_store, task.id)
    second = hyp_module.generate_hypotheses(tree_store, task.id)
    assert [h.id for h in first] == [h.id for h in second]
    assert len(tree_store.list_hypotheses(task.id)) == len(first)


def test_contradicted_hypothesis_is_not_researched(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    made = hyp_module.generate_hypotheses(tree_store, task.id)
    hyp_module.mark_hypothesis(tree_store, made[0].id, "contradicted")
    assert hyp_module.has_contradicted_hypothesis(
        tree_store, task.id, made[0].statement
    )
    again = hyp_module.generate_hypotheses(tree_store, task.id)
    assert all(h.statement != made[0].statement for h in again)


def test_mark_hypothesis_validates_status(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    made = hyp_module.generate_hypotheses(tree_store, task.id)
    with pytest.raises(ValueError, match="unknown hypothesis status"):
        hyp_module.mark_hypothesis(tree_store, made[0].id, "maybe")
    for status in ("supported", "contradicted", "inconclusive"):
        assert hyp_module.mark_hypothesis(tree_store, made[0].id, status) is not None


def test_all_contradicted_returns_nothing_new(tree_store) -> None:
    root, _, _ = _family(tree_store)
    task = _missing_birth_task(tree_store, root.id)
    made = hyp_module.generate_hypotheses(tree_store, task.id)
    for item in made:
        hyp_module.mark_hypothesis(tree_store, item.id, "contradicted")
    again = hyp_module.generate_hypotheses(tree_store, task.id)
    # No open hypothesis, and no duplicate of the generic fallback.
    assert again == []
    assert len(tree_store.list_hypotheses(task.id)) == len(made)


def test_generate_for_missing_task(tree_store) -> None:
    with pytest.raises(ValueError, match="no such task"):
        hyp_module.generate_hypotheses(tree_store, "missing")

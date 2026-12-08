"""Privacy: living persons private by default (GEN-016)."""

from __future__ import annotations

from datetime import date

import pytest

from genealogy_agent.tree.privacy import (
    PrivacyError,
    assert_safe_for_adapter,
    filter_for_export,
    is_possibly_living,
    persons_safe_for_adapter,
)
from genealogy_agent.tree.schemas import ClaimCreate, PersonCreate

TODAY = date(2026, 12, 7)


def _person_with_birth(tree_store, year: int, **kwargs):
    person = tree_store.create_person(PersonCreate(**kwargs))
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw=str(year),
            status="approved", confidence=90,
        )
    )
    return person


def _claims_for(tree_store, person_id: str):
    return tree_store.list_claims(subject_id=person_id)


def test_born_recently_no_death_is_living(tree_store) -> None:
    person = _person_with_birth(tree_store, 1950, given_names="John", surname="Smith")
    assert is_possibly_living(person, _claims_for(tree_store, person.id), today=TODAY)


def test_born_over_cutoff_ago_is_not_living(tree_store) -> None:
    person = _person_with_birth(tree_store, 1900, given_names="John", surname="Smith")
    assert not is_possibly_living(person, _claims_for(tree_store, person.id), today=TODAY)


def test_cutoff_boundary(tree_store) -> None:
    # 2026 - 110 = 1916: born 1916 is exactly 110 → not living;
    # born 1917 is 109 → possibly living.
    older = _person_with_birth(tree_store, 1916, given_names="A", surname="Smith")
    younger = _person_with_birth(tree_store, 1917, given_names="B", surname="Smith")
    assert not is_possibly_living(older, _claims_for(tree_store, older.id), today=TODAY)
    assert is_possibly_living(younger, _claims_for(tree_store, younger.id), today=TODAY)


def test_death_claim_overrides_recent_birth(tree_store) -> None:
    person = _person_with_birth(tree_store, 1950, given_names="John", surname="Smith")
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="death", date_raw="2020",
            status="approved", confidence=95,
        )
    )
    assert not is_possibly_living(person, _claims_for(tree_store, person.id), today=TODAY)


def test_deceased_status_overrides(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", status="deceased")
    )
    assert not is_possibly_living(person, [], today=TODAY)


def test_no_birth_no_death_is_conservatively_living(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    assert is_possibly_living(person, [], today=TODAY)


def test_privacy_flag_forces_private(tree_store) -> None:
    person = _person_with_birth(
        tree_store, 1800, given_names="John", surname="Smith", privacy_flag=True
    )
    assert is_possibly_living(person, _claims_for(tree_store, person.id), today=TODAY)


def test_proposed_death_claim_does_not_count(tree_store) -> None:
    person = _person_with_birth(tree_store, 1950, given_names="John", surname="Smith")
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="death", date_raw="2020",
            status="proposed", confidence=95,
        )
    )
    assert is_possibly_living(person, _claims_for(tree_store, person.id), today=TODAY)


def test_export_filter_excludes_living(tree_store) -> None:
    living = _person_with_birth(tree_store, 1950, given_names="Young", surname="Smith")
    dead = _person_with_birth(tree_store, 1850, given_names="Old", surname="Smith")
    persons = tree_store.list_persons()
    claims_by_person = {
        p.id: _claims_for(tree_store, p.id) for p in persons
    }
    kept = filter_for_export(
        persons, claims_by_person, include_living=False, today=TODAY
    )
    assert {p.id for p in kept} == {dead.id}
    assert living.id not in {p.id for p in kept}
    kept_all = filter_for_export(
        persons, claims_by_person, include_living=True, today=TODAY
    )
    assert {p.id for p in kept_all} == {living.id, dead.id}


def test_adapter_guard(tree_store) -> None:
    living = _person_with_birth(tree_store, 1950, given_names="Young", surname="Smith")
    dead = _person_with_birth(tree_store, 1850, given_names="Old", surname="Smith")
    with pytest.raises(PrivacyError, match="possibly living"):
        assert_safe_for_adapter(living, _claims_for(tree_store, living.id), today=TODAY)
    assert_safe_for_adapter(dead, _claims_for(tree_store, dead.id), today=TODAY)
    safe = persons_safe_for_adapter(
        tree_store.list_persons(),
        {p.id: _claims_for(tree_store, p.id) for p in tree_store.list_persons()},
        today=TODAY,
    )
    assert {p.id for p in safe} == {dead.id}

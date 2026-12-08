"""Person/family entities + fact-centric claims (GEN-010, GEN-011)."""

from __future__ import annotations

import pytest

from genealogy_agent.tree.dates import DateParseError
from genealogy_agent.tree.models import Person
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    ExternalIdCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
)


def test_person_has_no_birth_or_death_columns() -> None:
    columns = {c.name for c in Person.__table__.columns}
    assert "birth_date" not in columns
    assert "death_date" not in columns
    assert "birth" not in columns and "death" not in columns


def test_create_and_get_person(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    assert person.id
    assert len(person.id) == 32  # uuid hex, no dashes
    fetched = tree_store.get_person(person.id)
    assert fetched is not None
    assert fetched.given_names == "John"
    assert fetched.surname == "Smith"
    assert fetched.sex == "M"
    assert fetched.status == "deceased"
    assert fetched.privacy_flag is False


def test_person_defaults(tree_store) -> None:
    person = tree_store.create_person(PersonCreate())
    assert person.sex == "U"
    assert person.status == "unknown"


def test_update_person_cannot_set_dates(tree_store) -> None:
    # update_person takes no date arguments at all — dates live in claims.
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    updated = tree_store.update_person(person.id, surname="Jones", notes="renamed")
    assert updated is not None
    assert updated.surname == "Jones"
    assert updated.notes == "renamed"


def test_external_ids_are_not_the_pk(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    row = tree_store.add_external_id(
        person.id, ExternalIdCreate(provider="familysearch", external_id="ABCD-123")
    )
    assert row.person_id == person.id
    assert row.id != "ABCD-123"
    assert row.provider == "familysearch"
    assert tree_store.get_person(person.id) is not None
    ids = tree_store.list_external_ids(person.id)
    assert len(ids) == 1 and ids[0].external_id == "ABCD-123"


def test_external_id_unique_per_person_provider(tree_store) -> None:
    from sqlalchemy.exc import IntegrityError

    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    tree_store.add_external_id(
        person.id, ExternalIdCreate(provider="ancestry", external_id="X1")
    )
    with pytest.raises(IntegrityError):
        tree_store.add_external_id(
            person.id, ExternalIdCreate(provider="ancestry", external_id="X1")
        )


def test_family_and_roles(tree_store) -> None:
    father = tree_store.create_person(PersonCreate(given_names="John", surname="Smith", sex="M"))
    mother = tree_store.create_person(PersonCreate(given_names="Mary", surname="Smith", sex="F"))
    child = tree_store.create_person(PersonCreate(given_names="Ann", surname="Smith", sex="F"))
    family = tree_store.create_family(FamilyCreate(type="married"))
    tree_store.add_person_to_family(
        PersonFamilyCreate(person_id=father.id, family_id=family.id, role="spouse")
    )
    tree_store.add_person_to_family(
        PersonFamilyCreate(person_id=mother.id, family_id=family.id, role="spouse")
    )
    tree_store.add_person_to_family(
        PersonFamilyCreate(person_id=child.id, family_id=family.id, role="child")
    )
    members = tree_store.list_family_members(family.id)
    assert {m.person_id: m.role for m in members} == {
        father.id: "spouse",
        mother.id: "spouse",
        child.id: "child",
    }
    assert len(tree_store.list_person_families(child.id)) == 1


def test_delete_person_refuses_when_claims_exist(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    with pytest.raises(ValueError, match="claims or family memberships"):
        tree_store.delete_person(person.id)
    assert tree_store.get_person(person.id) is not None


def test_delete_person_with_no_references(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    assert tree_store.delete_person(person.id) is True
    assert tree_store.get_person(person.id) is None
    assert tree_store.delete_person(person.id) is False


def test_conflicting_birth_claims_coexist(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    first = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    second = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=70,
        )
    )
    claims = tree_store.list_claims(subject_id=person.id, claim_type="birth")
    assert len(claims) == 2
    assert {c.date_norm for c in claims} == {"1842", "1843"}
    assert {c.id for c in claims} == {first.id, second.id}


def test_claim_defaults_to_proposed(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    assert claim.status == "proposed"
    assert claim.confidence == 0


def test_claim_rejects_unparseable_date(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    with pytest.raises(DateParseError):
        tree_store.add_claim(
            ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="yesterday")
        )
    assert tree_store.list_claims(subject_id=person.id) == []


def test_preferred_selector_highest_confidence_wins(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    low = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=70,
        )
    )
    high = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=90,
        )
    )
    preferred = tree_store.preferred_claim(person.id, "person", "birth")
    assert preferred is not None and preferred.id == high.id
    assert tree_store.get_claim(high.id).status == "preferred"
    assert tree_store.get_claim(low.id).status == "approved"


def test_preferred_selector_tie_breaks_by_creation_order(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    first = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=80,
        )
    )
    second = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=80,
        )
    )
    # Equal confidence: the most recently *created* claim wins.
    assert tree_store.preferred_claim(person.id, "person", "birth").id == second.id
    # The selector is idempotent: re-running it, re-approving, or
    # editing the losing claim must not flip the result. (A recency
    # rule on updated_at would flip, because the selector's own status
    # writes bump updated_at — see store.py.)
    tree_store.approve_claim(first.id)
    assert tree_store.preferred_claim(person.id, "person", "birth").id == second.id
    tree_store.update_claim(first.id, place_raw="Ohio, USA")
    assert tree_store.preferred_claim(person.id, "person", "birth").id == second.id
    assert tree_store.get_claim(first.id).status == "approved"


def test_approve_promotes_and_reject_demotes(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    first = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=90,
        )
    )
    assert tree_store.get_claim(first.id).status == "preferred"
    tree_store.reject_claim(first.id)
    assert tree_store.get_claim(first.id).status == "rejected"
    assert tree_store.preferred_claim(person.id, "person", "birth") is None
    second = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=60,
        )
    )
    assert tree_store.get_claim(second.id).status == "preferred"


def test_proposed_claim_never_preferred(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="proposed", confidence=99,
        )
    )
    assert tree_store.preferred_claim(person.id, "person", "birth") is None


def test_preferred_change_is_logged(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    first = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=70,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=90,
        )
    )
    audit = tree_store.list_audit(entity_type="claim", entity_id=first.id)
    actions = {row.action for row in audit}
    assert "preferred_claim_set" in actions
    assert "preferred_claim_demoted" in actions


def test_claim_crud(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="residence",
            value_raw="Ohio", place_raw="Ohio, USA", confidence=50,
        )
    )
    updated = tree_store.update_claim(
        claim.id, value_raw="Columbus, Ohio", confidence=75
    )
    assert updated is not None
    assert updated.value_raw == "Columbus, Ohio"
    assert updated.confidence == 75
    assert tree_store.delete_claim(claim.id) is True
    assert tree_store.get_claim(claim.id) is None
    assert tree_store.delete_claim(claim.id) is False


def test_claim_on_family_subject(tree_store) -> None:
    family = tree_store.create_family(FamilyCreate(type="married"))
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=family.id, subject_kind="family", claim_type="marriage",
            date_raw="1865", place_raw="Ohio, USA", status="approved",
            confidence=85,
        )
    )
    assert claim.subject_kind == "family"
    preferred = tree_store.preferred_claim(family.id, "family", "marriage")
    assert preferred is not None and preferred.id == claim.id


def test_migration_001_recorded(tree_store) -> None:
    from genealogy_agent.tree.migrations import applied_migrations

    assert "001" in applied_migrations(tree_store._engine)
    # Re-running migrations is a no-op.
    assert tree_store.init_db() == []

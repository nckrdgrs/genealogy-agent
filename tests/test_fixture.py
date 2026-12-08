"""Golden fixture tests (GEN-140): 30 people, 4 generations, distractor."""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.gedcom_import import import_gedcom
from genealogy_agent.tree.store import TreeStore

FIXTURE_GEDCOM = Path(__file__).parent / "fixtures" / "golden_family.ged"


def _ancestors(store: TreeStore, person_id: str) -> list[str]:
    """Person ids of all direct ancestors (breadth-first up families)."""
    seen: list[str] = []
    frontier = [person_id]
    visited = {person_id}
    while frontier:
        current = frontier.pop()
        for membership in store.list_person_families(current):
            if membership.role != "child":
                continue
            for member in store.list_family_members(membership.family_id):
                if member.role == "spouse" and member.person_id not in visited:
                    visited.add(member.person_id)
                    seen.append(member.person_id)
                    frontier.append(member.person_id)
    return seen


def test_fixture_counts_and_generations(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = build_golden_fixture(store)
    assert result.persons == 30
    assert result.families == 10
    assert result.claims == 115
    assert result.citations == 115
    assert result.sources == 7
    # Root → father → grandfather → great-grandfather: 4 generations.
    ancestors = _ancestors(store, result.root_person_id)
    assert len(ancestors) >= 14  # 2 + 4 + 8 direct ancestors
    names = {
        store.get_person(pid).given_names for pid in ancestors  # type: ignore[union-attr]
    }
    assert {"Samuel", "Thomas", "Nathaniel"} <= names


def test_fixture_distractor_stays_separate(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = build_golden_fixture(store)
    # Two people share the normalised name "thomas hawthorne".
    from genealogy_agent.tree.places import normalise_name

    thomases = [
        p for p in store.list_persons()
        if normalise_name(f"{p.given_names} {p.surname}") == "thomas hawthorne"
    ]
    assert len(thomases) == 2
    assert {p.id for p in thomases} == {
        result.real_thomas_id, result.distractor_id,
    }
    real = store.get_person(result.real_thomas_id)
    fake = store.get_person(result.distractor_id)
    assert real is not None and fake is not None
    # Different birth years and counties — the D5 trap.
    real_birth = next(
        c for c in store.list_claims(subject_id=real.id, claim_type="birth")
    )
    fake_birth = next(
        c for c in store.list_claims(subject_id=fake.id, claim_type="birth")
    )
    assert real_birth.date_raw == "1842"
    assert fake_birth.date_raw == "1845"
    assert "Alder County" in real_birth.place_raw
    assert "Cedar County" in fake_birth.place_raw
    # No family link between them, and the distractor has no family at all.
    assert store.list_person_families(result.distractor_id) == []
    real_families = {m.family_id for m in store.list_person_families(real.id)}
    fake_families = {m.family_id for m in store.list_person_families(fake.id)}
    assert not real_families & fake_families


def test_fixture_gedcom_import_reproduces_fixture(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, FIXTURE_GEDCOM)
    assert result.persons_created == 30
    assert result.families_created == 10
    # The distractor is still a separate person after import.
    from genealogy_agent.tree.places import normalise_name

    thomases = [
        p for p in store.list_persons()
        if normalise_name(f"{p.given_names} {p.surname}") == "thomas hawthorne"
    ]
    assert len(thomases) == 2
    assert store.list_person_families(
        next(p for p in thomases if p.notes and "distractor" in p.notes.lower()).id
    ) == []


def test_fixture_refuses_non_empty_tree(tmp_path: Path) -> None:
    from genealogy_agent.tree.schemas import PersonCreate

    store = TreeStore(tmp_path / "data")
    store.create_person(PersonCreate(given_names="Someone", surname="Else"))
    with pytest.raises(ValueError, match="empty tree"):
        build_golden_fixture(store)

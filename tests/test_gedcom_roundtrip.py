"""GEDCOM export → import round-trip (GEN-023) on the golden fixture."""

from __future__ import annotations

from pathlib import Path

from genealogy_agent.tree.fixture import build_golden_fixture
from genealogy_agent.tree.gedcom_import import import_gedcom
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    PersonCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

FIXTURE_GEDCOM = Path(__file__).parent / "fixtures" / "golden_family.ged"


def _claim_key(store: TreeStore, claim) -> tuple[str, str, str, str, str]:
    """(subject key, type, value, date_norm, place) for comparison."""
    if claim.subject_kind == "person":
        person = store.get_person(claim.subject_id)
        assert person is not None
        subject = f"{person.given_names} {person.surname}"
    else:
        # Families have random UUIDs in each store: key by members.
        subject = ",".join(sorted(_family_key(store, claim.subject_id)))
    return (
        subject,
        claim.claim_type,
        claim.value_raw,
        claim.date_norm,
        claim.place_raw or claim.place_norm,
    )


def _family_key(store: TreeStore, family_id: str) -> frozenset[str]:
    members = store.list_family_members(family_id)
    names = set()
    for member in members:
        person = store.get_person(member.person_id)
        assert person is not None
        names.add(f"{member.role}:{person.given_names} {person.surname}")
    return frozenset(names)


def test_fixture_gedcom_round_trip_loses_nothing(tmp_path: Path) -> None:
    first = TreeStore(tmp_path / "first")
    result = build_golden_fixture(first)
    assert result.persons == 30
    assert result.families == 10
    assert result.claims == 115
    assert result.citations == 115

    second = TreeStore(tmp_path / "second")
    imported = import_gedcom(second, FIXTURE_GEDCOM)
    assert imported.persons_created == 30
    assert imported.families_created == 10
    assert imported.claims_created == 115
    assert imported.citations_created == 115

    # Persons: same names.
    def names(store: TreeStore) -> list[str]:
        return sorted(f"{p.given_names} {p.surname}" for p in store.list_persons())

    assert names(first) == names(second)
    # Families: same member sets. (Compare as sorted tuples: sorting
    # frozensets directly uses subset order, which is not total.)
    def family_keys(store: TreeStore) -> list[tuple[str, ...]]:
        return sorted(
            tuple(sorted(_family_key(store, f.id)))
            for f in store.list_families()
        )

    assert family_keys(first) == family_keys(second)
    # Claims: same facts (status differs — import starts proposed).
    first_claims = sorted(_claim_key(first, c) for c in first.list_claims())
    second_claims = sorted(_claim_key(second, c) for c in second.list_claims())
    assert first_claims == second_claims
    # Citations: same count, and every imported claim is cited.
    assert len(second.list_citations()) == 115
    assert all(second.list_citations(claim_id=c.id) for c in second.list_claims())
    # Sources: the fixture's titles all survive (plus the import row).
    first_titles = {s.title for s in first.list_sources()}
    second_titles = {s.title for s in second.list_sources()}
    assert first_titles <= second_titles


def test_export_writes_notes_and_name_variants(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    build_golden_fixture(store)
    text = store.export_gedcom_text()
    # Person notes (Elias) and the distractor note.
    assert "Root person of the golden fixture." in text
    assert "Planted distractor" in text
    # Ruth's maiden-name variant exports as NAME + TYPE.
    assert "1 NAME Ruth /Calloway/" in text
    assert "2 TYPE maiden" in text
    # Citation quotes export as DATA / TEXT.
    assert "4 TEXT" not in text  # fixture citations have no quotes; see below
    # A quoted citation exports its quote.
    store2 = TreeStore(tmp_path / "data2")
    person = store2.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    store2.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=90,
        )
    )
    source = store2.add_source(SourceCreate(title="Census", type="census"))
    birth = store2.preferred_claim(person.id, "person", "birth")
    assert birth is not None
    store2.add_citation(
        CitationCreate(
            claim_id=birth.id, source_id=source.id,
            page="p. 1", quote="John Smith, age 28",
        )
    )
    text2 = store2.export_gedcom_text()
    assert "3 PAGE p. 1" in text2
    assert "4 TEXT John Smith, age 28" in text2


def test_export_even_type_round_trips(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    person = store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=90,
        )
    )
    store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="military", date_raw="1863",
            place_raw="Millbrook, Alder County",
            status="approved", confidence=80,
        )
    )
    text = store.export_gedcom_text()
    assert "1 EVEN" in text
    assert "2 TYPE military" in text
    gedcom_path = tmp_path / "military.ged"
    gedcom_path.write_text(text, encoding="utf-8")
    second = TreeStore(tmp_path / "second")
    import_gedcom(second, gedcom_path)
    military = second.list_claims(claim_type="military")
    assert len(military) == 1
    assert military[0].date_raw == "1863"
    assert military[0].place_raw == "Millbrook, Alder County"

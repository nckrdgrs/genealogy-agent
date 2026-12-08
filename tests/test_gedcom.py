"""GEDCOM 7 export (GEN-015/016): preferred claims only, living excluded."""

from __future__ import annotations

from datetime import date

from genealogy_agent.tree.schemas import (
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)

TODAY = date(2026, 12, 7)


def _family_tree(tree_store):
    john = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    mary = tree_store.create_person(
        PersonCreate(given_names="Mary", surname="Smith", sex="F", status="deceased")
    )
    child = tree_store.create_person(
        PersonCreate(given_names="Ann", surname="Smith", sex="F", status="deceased")
    )
    family = tree_store.create_family(FamilyCreate(type="married"))
    for person, role in ((john, "spouse"), (mary, "spouse"), (child, "child")):
        tree_store.add_person_to_family(
            PersonFamilyCreate(person_id=person.id, family_id=family.id, role=role)
        )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="birth", date_raw="abt 1842",
            place_raw="Ohio, USA", status="approved", confidence=85,
        )
    )
    # Mary and Ann need old birth years too: a person with no birth
    # fact and no death fact is conservatively treated as possibly
    # living, and is excluded from exports (GEN-016).
    tree_store.add_claim(
        ClaimCreate(
            subject_id=mary.id, claim_type="birth", date_raw="1845",
            status="approved", confidence=80,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=child.id, claim_type="birth", date_raw="1870",
            status="approved", confidence=80,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="death", date_raw="1910",
            status="approved", confidence=90,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="birth", date_raw="1843",
            status="approved", confidence=60,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=family.id, subject_kind="family", claim_type="marriage",
            date_raw="1865", place_raw="Ohio, USA", status="approved",
            confidence=80,
        )
    )
    return john, mary, child, family


def test_gedcom_header_and_structure(tree_store) -> None:
    _family_tree(tree_store)
    text = tree_store.export_gedcom_text(include_living=False)
    lines = text.splitlines()
    assert lines[0] == "0 HEAD"
    assert "1 GEDC" in lines
    assert "2 VERS 7.0" in lines
    assert "1 CHAR UTF-8" in lines
    assert lines[-1] == "0 TRLR"
    assert text.count("0 @I") == 3  # three INDI records
    assert text.count("0 @F") == 1  # one FAM record


def test_gedcom_uses_preferred_claim_only(tree_store) -> None:
    _family_tree(tree_store)
    text = tree_store.export_gedcom_text(include_living=False)
    # The preferred birth (1842, confidence 85) is exported...
    assert "2 DATE ABT 1842" in text
    assert "2 PLAC Ohio, USA" in text
    # ...the rival 1843 claim (confidence 60) is not.
    assert "1843" not in text
    assert "2 DATE 1910" in text
    assert "1 MARR" in text
    assert "2 DATE 1865" in text


def _xref_for_name(text: str, name: str) -> str:
    """The @I…@ xref of the INDI record with this NAME line."""
    import re

    match = re.search(r"0 (@I\d+@) INDI\n1 NAME " + re.escape(name), text)
    assert match is not None, f"no INDI record for {name}"
    return match.group(1)


def test_gedcom_names_and_relationships(tree_store) -> None:
    _family_tree(tree_store)
    text = tree_store.export_gedcom_text(include_living=False)
    assert "1 NAME John /Smith/" in text
    assert "1 NAME Mary /Smith/" in text
    assert "1 NAME Ann /Smith/" in text
    assert "1 SEX M" in text
    assert "1 SEX F" in text
    john_xref = _xref_for_name(text, "John /Smith/")
    mary_xref = _xref_for_name(text, "Mary /Smith/")
    ann_xref = _xref_for_name(text, "Ann /Smith/")
    # Xrefs are assigned in sorted person-UUID order, so resolve them
    # from the NAME lines instead of assuming @I1@ is John.
    assert f"1 HUSB {john_xref}" in text
    assert f"1 WIFE {mary_xref}" in text
    assert f"1 CHIL {ann_xref}" in text
    assert "1 FAMS @F1@" in text
    assert "1 FAMC @F1@" in text


def test_gedcom_quarter_date(tree_store) -> None:
    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="Q1 1871",
            status="approved", confidence=80,
        )
    )
    text = tree_store.export_gedcom_text(include_living=False)
    assert "2 DATE BET JAN 1871 AND MAR 1871" in text


def test_gedcom_excludes_living_by_default(tree_store) -> None:
    john, _mary, _child, _family = _family_tree(tree_store)
    young = tree_store.create_person(
        PersonCreate(given_names="Baby", surname="Smith", sex="F")
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=young.id, claim_type="birth", date_raw="2020",
            status="approved", confidence=90,
        )
    )
    text = tree_store.export_gedcom_text(include_living=False)
    assert "Baby /Smith/" not in text
    assert text.count("0 @I") == 3
    text_all = tree_store.export_gedcom_text(include_living=True)
    assert "Baby /Smith/" in text_all
    assert text_all.count("0 @I") == 4


def test_gedcom_cites_sources(tree_store) -> None:
    john, _mary, _child, _family = _family_tree(tree_store)
    source = tree_store.add_source(
        SourceCreate(title="1870 US Census", type="census", repository="NARA")
    )
    from genealogy_agent.tree.schemas import CitationCreate

    birth = tree_store.preferred_claim(john.id, "person", "birth")
    assert birth is not None
    tree_store.add_citation(
        CitationCreate(
            claim_id=birth.id, source_id=source.id, page="p. 12",
            quote="John Smith, age 28",
        )
    )
    text = tree_store.export_gedcom_text(include_living=False)
    assert "2 SOUR @S1@" in text
    assert "3 PAGE p. 12" in text
    assert "0 @S1@ SOUR" in text
    assert "1 TITL 1870 US Census" in text


def test_gedcom_name_claim_exports_without_double_slash(tree_store) -> None:
    """Regression: a name claim in GEDCOM form must not gain a slash."""
    from genealogy_agent.tree.schemas import ClaimCreate, PersonCreate

    person = tree_store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="name", value_raw="John /Smith/",
            status="approved", confidence=90,
        )
    )
    tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="birth", date_raw="1842",
            status="approved", confidence=90,
        )
    )
    text = tree_store.export_gedcom_text(include_living=False)
    assert "1 NAME John /Smith/" in text
    assert "John /Smith//" not in text

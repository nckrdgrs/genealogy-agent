"""GEDCOM import tests (GEN-021/022): import, undo, 5.5.1, Ancestry."""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy_agent.tree.gedcom_import import (
    import_gedcom,
    undo_import_run,
)
from genealogy_agent.tree.store import TreeStore

GEDCOM_7 = """\
0 HEAD
1 SOUR genealogy-agent
2 VERS 0.1.0
1 GEDC
2 VERS 7.0
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 SEX M
1 BIRT
2 DATE 12 MAR 1842
2 PLAC Millbrook, Alder County
2 SOUR @S1@
3 PAGE p. 3
1 DEAT
2 DATE 1910
2 PLAC Millbrook, Alder County
1 FAMS @F1@
0 @I2@ INDI
1 NAME Mary /Smith/
1 SEX F
1 BIRT
2 DATE 1845
1 FAMS @F1@
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 MARR
2 DATE 1865
2 PLAC Millbrook, Alder County
0 @S1@ SOUR
1 TITL Millbrook parish register (births)
1 TYPE register
0 TRLR
"""

ANCESTRY_551 = """\
0 HEAD
1 SOUR Ancestry.com
2 NAME Ancestry.com Family Trees
2 VERS 2024.1
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME John /Smith/
1 _UID ABC123
1 _APID 1,12345::67890
1 SEX M
1 BIRT
2 DATE ABT 1842
2 PLAC Ohio, USA
1 OBJE
2 FILE photo.jpg
0 TRLR
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_import_gedcom7_creates_tree(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "tree.ged", GEDCOM_7))
    assert result.version == "7.0"
    assert not result.ancestry
    assert result.persons_created == 2
    assert result.families_created == 1
    # name x2, birth x2, death x1, marriage x1
    assert result.claims_created == 6
    assert result.citations_created == 6  # every claim cited
    stats = store.stats()
    assert stats["persons"] == 2
    assert stats["families"] == 1
    assert stats["claims"] == 6
    # Imported facts are proposed, never verified on import.
    claims = store.list_claims()
    assert all(c.status == "proposed" for c in claims)
    assert all(c.confidence == 50 for c in claims)
    john = next(
        p for p in store.list_persons() if p.given_names == "John"
    )
    birth = next(
        c for c in store.list_claims(subject_id=john.id, claim_type="birth")
    )
    assert birth.date_raw == "12 MAR 1842"
    assert birth.date_norm == "1842-03-12"
    assert birth.place_raw == "Millbrook, Alder County"
    # The explicit SOUR link became a citation with its page.
    citations = store.list_citations(claim_id=birth.id)
    assert len(citations) == 1
    assert citations[0].page == "p. 3"
    source = store.get_source(citations[0].source_id)
    assert source is not None and "parish register" in source.title
    # GEDCOM xrefs are kept as external ids (never primary keys).
    assert any(
        e.provider == "gedcom" and e.external_id == "@I1@"
        for e in store.list_external_ids(john.id)
    )


def test_import_is_idempotent(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    path = _write(tmp_path, "tree.ged", GEDCOM_7)
    first = import_gedcom(store, path)
    second = import_gedcom(store, path)
    assert second.persons_created == 0
    assert second.persons_reused == 2
    assert second.families_reused == 1
    assert second.claims_created == 0
    assert store.stats()["persons"] == first.persons_created == 2
    assert store.stats()["claims"] == first.claims_created == 6


def test_import_undo_removes_everything(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "tree.ged", GEDCOM_7))
    assert store.stats()["persons"] == 2
    undone = undo_import_run(store, result.run_id)
    assert undone.deleted.get("persons") == 2
    assert undone.deleted.get("families") == 1
    assert undone.deleted.get("claims") == 6
    assert undone.skipped == []
    stats = store.stats()
    assert stats["persons"] == 0
    assert stats["families"] == 0
    assert stats["claims"] == 0
    assert stats["sources"] == 0
    assert stats["citations"] == 0
    # The undo itself is audited.
    actions = {row.action for row in store.list_audit(limit=1000)}
    assert "gedcom_import_undone" in actions


def test_import_undo_unknown_run_raises(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    with pytest.raises(ValueError, match="no import run"):
        undo_import_run(store, "import-nope")


def test_import_undo_keeps_later_work(tmp_path: Path) -> None:
    from genealogy_agent.tree.schemas import ClaimCreate

    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "tree.ged", GEDCOM_7))
    john = next(p for p in store.list_persons() if p.given_names == "John")
    # Later work adds a new claim to John (not from the import).
    store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="occupation", value_raw="Farmer",
            status="approved", confidence=80,
        )
    )
    undone = undo_import_run(store, result.run_id)
    # John survives (he has a later claim); Mary is removed.
    assert store.get_person(john.id) is not None
    assert any("person" in s and john.id in s for s in undone.skipped)
    assert store.stats()["persons"] == 1


def test_import_551_best_effort_with_warnings(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "ancestry.ged", ANCESTRY_551))
    assert result.version == "5.5.1"
    assert result.ancestry
    assert result.persons_created == 1
    assert any("OBJE" in w for w in result.warnings)
    assert any("5.5.1" in w for w in result.warnings)
    john = store.list_persons()[0]
    # _APID kept as an Ancestry external id; _UID as a GEDCOM uid.
    providers = {
        (e.provider, e.external_id) for e in store.list_external_ids(john.id)
    }
    assert ("ancestry", "1,12345::67890") in providers
    assert ("gedcom_uid", "ABC123") in providers


def test_import_ancestry_facts_not_verified(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "ancestry.ged", ANCESTRY_551))
    assert result.ancestry
    # The import source itself is labelled Ancestry.
    sources = store.list_sources()
    assert any("Ancestry" in s.title for s in sources)
    # No imported claim is approved: Ancestry facts are claims with
    # source Ancestry, not verified facts.
    assert all(c.status == "proposed" for c in store.list_claims())
    # ...but every one is cited, so its origin is traceable.
    assert all(store.list_citations(claim_id=c.id) for c in store.list_claims())


def test_import_unparseable_date_kept_verbatim(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    text = (
        "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
        "0 @I1@ INDI\n1 NAME John /Smith/\n"
        "1 BIRT\n2 DATE CAL 1842\n0 TRLR\n"
    )
    result = import_gedcom(store, _write(tmp_path, "cal.ged", text))
    assert any("CAL 1842" in w for w in result.warnings)
    claim = store.list_claims(claim_type="birth")[0]
    assert claim.date_raw == "CAL 1842"
    assert claim.date_norm == ""  # never guessed


def test_import_tolerates_utf8_bom_file(tmp_path: Path) -> None:
    """Regression: import failed with "not a GEDCOM line: '\\ufeff0 HEAD'"."""
    store = TreeStore(tmp_path / "data")
    path = tmp_path / "bom.ged"
    path.write_bytes(b"\xef\xbb\xbf" + GEDCOM_7.encode("utf-8"))
    result = import_gedcom(store, path)
    assert result.persons_created == 2
    assert result.families_created == 1


def test_import_sprint8_tag_support(tmp_path: Path) -> None:
    """_FSFTID/REFN external ids, ALIA/NICK variants, _MILT, EVEN synonym."""
    text = (
        "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
        "0 @I1@ INDI\n1 NAME John /Smith/\n2 NICK Johnny\n"
        "1 ALIA Jack Smith\n1 _FSFTID ABCD-123\n1 REFN R-42\n"
        "1 _MILT\n2 DATE 1917\n2 PLAC France\n"
        "1 EVEN\n2 TYPE Military Service\n2 DATE 1918\n"
        "1 FACT\n2 TYPE Something Novel\n2 DATE 1920\n"
        "0 TRLR\n"
    )
    store = TreeStore(tmp_path / "data")
    result = import_gedcom(store, _write(tmp_path, "tags.ged", text))
    person = store.list_persons()[0]
    providers = {
        (e.provider, e.external_id) for e in store.list_external_ids(person.id)
    }
    assert ("familysearch", "ABCD-123") in providers
    assert ("gedcom_refn", "R-42") in providers
    variants = {v.value_raw for v in store.list_name_variants(person.id)}
    assert {"Johnny", "Jack Smith"} <= variants
    military = store.list_claims(claim_type="military")
    assert {c.date_raw for c in military} == {"1917", "1918"}
    # Unmapped TYPE still warns (never silently mints a claim type).
    assert any("something novel" in w for w in result.warnings)

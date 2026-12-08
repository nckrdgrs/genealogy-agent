"""Sources, citations & evidence vault (GEN-013)."""

from __future__ import annotations

import hashlib

import pytest

from genealogy_agent.evidence.vault import EvidenceHashMismatch, hash_file
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    EvidenceCreate,
    PersonCreate,
    SourceCreate,
)


def _write_source_file(tmp_path, name="census-1870.txt", content=b"John Smith, age 28, Ohio\n"):
    path = tmp_path / name
    path.write_bytes(content)
    return path


def test_add_evidence_copies_and_hashes(tree_store, tmp_path) -> None:
    src = tree_store.add_source(
        SourceCreate(title="1870 US Census", type="census", repository="NARA")
    )
    original = _write_source_file(tmp_path)
    row = tree_store.add_evidence(src.id, original, EvidenceCreate(extracted_text="John Smith"))
    assert row.sha256 == hashlib.sha256(b"John Smith, age 28, Ohio\n").hexdigest()
    assert row.mime == "text/plain"
    assert row.extracted_text == "John Smith"
    # The original is untouched; the vault holds a copy.
    assert original.read_bytes() == b"John Smith, age 28, Ohio\n"
    stored = tree_store.evidence_dir / row.file_path
    assert stored.is_file()
    assert stored.read_bytes() == b"John Smith, age 28, Ohio\n"
    assert tree_store.verify_evidence(row.id) is True
    assert tree_store.read_evidence(row.id) == b"John Smith, age 28, Ohio\n"


def test_same_content_stored_once(tree_store, tmp_path) -> None:
    src = tree_store.add_source(SourceCreate(title="Census"))
    first = _write_source_file(tmp_path, "a.txt")
    second = _write_source_file(tmp_path, "b.txt")
    row1 = tree_store.add_evidence(src.id, first)
    row2 = tree_store.add_evidence(src.id, second)
    assert row1.file_path == row2.file_path
    assert row1.sha256 == row2.sha256
    assert row1.id != row2.id  # two rows, one stored file


def test_tampered_evidence_detected(tree_store, tmp_path) -> None:
    src = tree_store.add_source(SourceCreate(title="Census"))
    original = _write_source_file(tmp_path)
    row = tree_store.add_evidence(src.id, original)
    stored = tree_store.evidence_dir / row.file_path
    stored.write_bytes(b"forged content\n")
    assert tree_store.verify_evidence(row.id) is False
    with pytest.raises(EvidenceHashMismatch):
        tree_store.read_evidence(row.id)


def test_missing_stored_file_detected(tree_store, tmp_path) -> None:
    src = tree_store.add_source(SourceCreate(title="Census"))
    original = _write_source_file(tmp_path)
    row = tree_store.add_evidence(src.id, original)
    (tree_store.evidence_dir / row.file_path).unlink()
    assert tree_store.verify_evidence(row.id) is False
    with pytest.raises(FileNotFoundError):
        tree_store.read_evidence(row.id)


def test_add_evidence_rejects_missing_source_file(tree_store, tmp_path) -> None:
    src = tree_store.add_source(SourceCreate(title="Census"))
    with pytest.raises(FileNotFoundError):
        tree_store.add_evidence(src.id, tmp_path / "nope.txt")


def test_hash_file_matches_hashlib(tmp_path) -> None:
    path = _write_source_file(tmp_path)
    assert hash_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_citation_links_fact_to_source_to_evidence(tree_store, tmp_path) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    source = tree_store.add_source(
        SourceCreate(title="1870 US Census", type="census", repository="NARA")
    )
    original = _write_source_file(tmp_path)
    evidence = tree_store.add_evidence(source.id, original)
    citation = tree_store.add_citation(
        CitationCreate(
            claim_id=claim.id, source_id=source.id, evidence_id=evidence.id,
            page="p. 12", quote="John Smith, age 28",
        )
    )
    assert citation.claim_id == claim.id
    assert citation.source_id == source.id
    assert citation.evidence_id == evidence.id
    assert citation.page == "p. 12"
    assert len(tree_store.list_citations(claim_id=claim.id)) == 1
    assert len(tree_store.list_citations(source_id=source.id)) == 1


def test_citation_without_evidence(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    source = tree_store.add_source(SourceCreate(title="Family Bible"))
    citation = tree_store.add_citation(
        CitationCreate(claim_id=claim.id, source_id=source.id, quote="b. 1842")
    )
    assert citation.evidence_id is None


def test_citation_rejects_unknown_ids(tree_store) -> None:
    source = tree_store.add_source(SourceCreate(title="Census"))
    with pytest.raises(ValueError, match="no such claim"):
        tree_store.add_citation(CitationCreate(claim_id="x" * 32, source_id=source.id))

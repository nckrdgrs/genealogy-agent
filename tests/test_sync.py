"""Hybrid SQLite + files sync (GEN-015, D1)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    EvidenceCreate,
    PersonCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore


def _build_rich_tree(store: TreeStore, tmp_path: Path):
    """A small tree with persons, conflicting claims, citations, evidence."""
    john = store.create_person(
        PersonCreate(given_names="John", surname="Smith", sex="M", status="deceased")
    )
    mary = store.create_person(
        PersonCreate(given_names="Mary", surname="Smith", sex="F", status="deceased")
    )
    birth = store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="birth", date_raw="1842",
            place_raw="Ohio, USA", status="approved", confidence=85,
        )
    )
    rival = store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="birth", date_raw="1843",
            place_raw="Ohio, USA", status="approved", confidence=60,
        )
    )
    proposed = store.add_claim(
        ClaimCreate(
            subject_id=john.id, claim_type="death", date_raw="1910",
            status="proposed", confidence=40,
        )
    )
    source = store.add_source(
        SourceCreate(title="1870 US Census", type="census", repository="NARA")
    )
    original = tmp_path / "census.txt"
    original.write_bytes(b"John Smith, age 28, Ohio\n")
    evidence = store.add_evidence(
        source.id, original, EvidenceCreate(extracted_text="John Smith")
    )
    citation = store.add_citation(
        CitationCreate(
            claim_id=birth.id, source_id=source.id, evidence_id=evidence.id,
            page="p. 12", quote="John Smith, age 28",
        )
    )
    return {
        "john": john, "mary": mary, "birth": birth, "rival": rival,
        "proposed": proposed, "source": source, "evidence": evidence,
        "citation": citation,
    }


def _snapshot(store: TreeStore):
    persons = sorted(
        (p.id, p.given_names, p.surname, p.sex, p.status, p.privacy_flag)
        for p in store.list_persons()
    )
    claims = sorted(
        (
            c.id, c.subject_id, c.subject_kind, c.claim_type, c.value_raw,
            c.value_norm, c.date_raw, c.date_norm, c.date_qualifier,
            c.place_raw, c.place_norm, c.status, c.confidence,
        )
        for c in store.list_claims()
    )
    citations = sorted(
        (c.id, c.claim_id, c.source_id, c.evidence_id, c.page, c.quote)
        for c in store.list_citations()
    )
    sources = sorted(
        (s.id, s.title, s.type, s.repository)
        for s in store.list_sources()
    )
    evidence = sorted(
        (e.id, e.source_id, e.file_path, e.sha256, e.mime, e.extracted_text)
        for e in store.list_evidence()
    )
    return {
        "persons": persons, "claims": claims, "citations": citations,
        "sources": sources, "evidence": evidence,
    }


def test_files_written_after_approved_change(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    json_path = tree_store.data_dir / "tree.json"
    gedcom_path = tree_store.data_dir / "tree.ged"
    assert json_path.is_file()
    assert gedcom_path.is_file()
    canonical = json.loads(json_path.read_text(encoding="utf-8"))
    assert canonical["format_version"] == 1
    assert canonical["revision"] >= 1
    assert canonical["last_approved_change"]
    assert any(p["id"] == person.id for p in canonical["tables"]["persons"])


def test_proposed_claim_in_json_but_no_revision_bump(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    before = json.loads((tree_store.data_dir / "tree.json").read_text(encoding="utf-8"))
    tree_store.add_claim(
        ClaimCreate(subject_id=person.id, claim_type="birth", date_raw="1842")
    )
    after = json.loads((tree_store.data_dir / "tree.json").read_text(encoding="utf-8"))
    assert after["revision"] == before["revision"]
    assert len(after["tables"]["claims"]) == 1
    assert after["tables"]["claims"][0]["status"] == "proposed"


def test_divergence_file_newer_wins(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    json_path = tree_store.data_dir / "tree.json"
    canonical = json.loads(json_path.read_text(encoding="utf-8"))
    # Simulate a hand-edit in git: rename the person, bump revision and
    # timestamp into the future.
    canonical["tables"]["persons"][0]["given_names"] = "Jonathan"
    canonical["revision"] = canonical["revision"] + 1
    canonical["last_approved_change"] = (
        datetime.now(UTC) + timedelta(days=1)
    ).isoformat()
    json_path.write_text(json.dumps(canonical, indent=2, sort_keys=True), encoding="utf-8")
    check = tree_store.sync_status()
    assert check.status == "file_newer"
    tree_store.sync_now()
    assert tree_store.get_person(person.id).given_names == "Jonathan"


def test_divergence_db_newer_wins(tree_store) -> None:
    tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    # A second store with auto_sync off mutates the DB without writing files.
    quiet = TreeStore(tree_store.data_dir, auto_sync=False)
    quiet.create_person(PersonCreate(given_names="Mary", surname="Smith"))
    check = quiet.sync_status()
    assert check.status == "db_newer"
    quiet.sync_now()
    canonical = json.loads((tree_store.data_dir / "tree.json").read_text(encoding="utf-8"))
    assert {p["given_names"] for p in canonical["tables"]["persons"]} == {"John", "Mary"}
    assert quiet.sync_status().status == "in_sync"


def test_divergence_both_changed_db_wins(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    json_path = tree_store.data_dir / "tree.json"
    canonical = json.loads(json_path.read_text(encoding="utf-8"))
    # File hand-edited (same revision/timestamp, different content)...
    canonical["tables"]["persons"][0]["given_names"] = "Jonathan"
    json_path.write_text(json.dumps(canonical, indent=2, sort_keys=True), encoding="utf-8")
    # ...and the DB changed too, via a *proposed* claim — which does
    # not bump the revision/timestamp, so the timestamp rule ties and
    # the content-hash rule decides: both sides changed, DB wins.
    quiet = TreeStore(tree_store.data_dir, auto_sync=False)
    quiet.add_claim(
        ClaimCreate(
            subject_id=person.id, claim_type="death", date_raw="1910",
            status="proposed", confidence=40,
        )
    )
    check = quiet.sync_status()
    assert check.status == "db_newer"
    assert "both sides changed" in check.detail
    quiet.sync_now()
    # The DB's John (not the file's Jonathan) is what survives.
    assert tree_store.get_person(person.id).given_names == "John"
    canonical = json.loads(json_path.read_text(encoding="utf-8"))
    assert canonical["tables"]["persons"][0]["given_names"] == "John"
    assert len(canonical["tables"]["claims"]) == 1


def test_file_only_rebuild_reproduces_tree(tree_store, tmp_path) -> None:
    _build_rich_tree(tree_store, tmp_path)
    before = _snapshot(tree_store)
    assert len(before["persons"]) == 2
    assert len(before["claims"]) == 3
    assert len(before["citations"]) == 1
    # Simulate losing the DB entirely: only the files survive.
    tree_store.db_path.unlink()
    rebuilt = TreeStore(tree_store.data_dir)
    counts = rebuilt.rebuild_from_files()
    assert counts["persons"] == 2
    assert counts["claims"] == 3
    assert counts["citations"] == 1
    after = _snapshot(rebuilt)
    assert after == before
    # The rebuilt store is in sync again.
    assert rebuilt.sync_status().status in ("in_sync", "db_newer")


def test_empty_db_adopts_canonical_file(tree_store, tmp_path) -> None:
    _build_rich_tree(tree_store, tmp_path)
    # Fresh empty DB in the same data dir, files intact.
    tree_store.db_path.unlink()
    fresh = TreeStore(tree_store.data_dir)
    assert fresh.sync_status().status == "file_newer"
    fresh.sync_now()
    assert len(fresh.list_persons()) == 2
    assert len(fresh.list_claims()) == 3


def test_no_files_status(tree_store) -> None:
    tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    assert (tree_store.data_dir / "tree.json").is_file()
    (tree_store.data_dir / "tree.json").unlink()
    (tree_store.data_dir / "tree.ged").unlink()
    assert tree_store.sync_status().status == "no_files"
    tree_store.sync_now()
    assert (tree_store.data_dir / "tree.json").is_file()
    assert tree_store.sync_status().status == "in_sync"

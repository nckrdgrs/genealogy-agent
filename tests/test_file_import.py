"""Local file import tests (GEN-024): hash, transcription, undo."""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy_agent.tree.file_import import import_local_file
from genealogy_agent.tree.gedcom_import import undo_import_run
from genealogy_agent.tree.store import TreeStore

GEDCOM_7 = (
    "0 HEAD\n1 GEDC\n2 VERS 7.0\n"
    "0 @I1@ INDI\n1 NAME John /Smith/\n1 BIRT\n2 DATE 1842\n0 TRLR\n"
)


def test_import_text_file_verbatim_and_normalised(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    note = tmp_path / "note.txt"
    note.write_text("John Smith\nborn 1842\n\nMillbrook.\n", encoding="utf-8")
    result = import_local_file(store, note)
    assert result.kind == "file"
    assert result.transcription_method == "verbatim"
    assert result.warnings == []
    evidence = store.get_evidence(result.evidence_id)
    assert evidence is not None
    assert evidence.sha256 == result.file_sha256
    assert evidence.original_filename == "note.txt"
    assert store.verify_evidence(result.evidence_id)
    transcriptions = store.list_transcriptions(result.evidence_id)
    assert len(transcriptions) == 1
    transcription = transcriptions[0]
    assert transcription.text == "John Smith\nborn 1842\n\nMillbrook.\n"
    assert transcription.normalised_text == "John Smith born 1842 Millbrook."
    assert transcription.method == "verbatim"
    # The original file was not modified.
    assert note.read_text(encoding="utf-8") == "John Smith\nborn 1842\n\nMillbrook.\n"


@pytest.mark.parametrize("suffix,content", [
    (".md", "# Notes\nJohn Smith\n"),
    (".csv", "name,birth\nJohn Smith,1842\n"),
])
def test_import_text_types(tmp_path: Path, suffix: str, content: str) -> None:
    store = TreeStore(tmp_path / "data")
    path = tmp_path / f"file{suffix}"
    path.write_text(content, encoding="utf-8")
    result = import_local_file(store, path)
    assert result.transcription_method == "verbatim"
    assert store.list_transcriptions(result.evidence_id)[0].text == content


@pytest.mark.parametrize("suffix", [".pdf", ".jpg", ".png", ".tiff"])
def test_import_binary_file_has_no_extraction(tmp_path: Path, suffix: str) -> None:
    store = TreeStore(tmp_path / "data")
    path = tmp_path / f"scan{suffix}"
    path.write_bytes(b"\x00\x01\x02fake binary")
    result = import_local_file(store, path)
    assert result.transcription_method == "none"
    assert any("no text extraction" in w for w in (result.warnings or []))
    transcription = store.list_transcriptions(result.evidence_id)[0]
    assert transcription.text == ""
    assert transcription.normalised_text == ""
    assert transcription.method == "none"


def test_import_unsupported_type_refused(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    path = tmp_path / "program.exe"
    path.write_bytes(b"MZ")
    with pytest.raises(ValueError, match="unsupported file type"):
        import_local_file(store, path)


def test_import_gedcom_delegates_to_tree_import(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    path = tmp_path / "tree.ged"
    path.write_text(GEDCOM_7, encoding="utf-8")
    result = import_local_file(store, path)
    assert result.kind == "gedcom"
    assert result.gedcom_result is not None
    assert result.gedcom_result.persons_created == 1
    assert store.stats()["persons"] == 1


def test_import_file_is_reversible(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    note = tmp_path / "note.txt"
    note.write_text("hello\n", encoding="utf-8")
    result = import_local_file(store, note)
    assert store.stats()["sources"] == 1
    assert store.stats()["evidence"] == 1
    undone = undo_import_run(store, result.run_id)
    assert undone.deleted.get("sources") == 1
    assert undone.deleted.get("evidence") == 1
    assert undone.deleted.get("transcriptions") == 1
    assert store.stats()["sources"] == 0
    assert store.stats()["evidence"] == 0

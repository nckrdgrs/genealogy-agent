"""Local file import (GEN-024, Sprint 2).

Imports scans, PDFs, images, CSVs, and notes into the evidence vault
as first-class sources. Rules, decided here (the owner may correct
them):

- Supported: ``.ged .csv .pdf .jpg .jpeg .png .tiff .tif .txt .md``.
  Anything else is refused with a clear error — never silently
  skipped, never force-imported as a mystery blob.
- A ``.ged`` file is not vaulted as a blob: it is routed to the
  GEDCOM import (``gedcom_import.import_gedcom``) so the tree is
  built, not just stored.
- Every other file is hashed (SHA-256) and copied into the vault by
  the Sprint 1 vault code — the original is never modified, the
  stored copy is hash-verified on read. One ``Source`` row and one
  ``Evidence`` row per file.
- **Transcriptions are stored verbatim + normalised, and labelled.**
  ``.txt`` / ``.md`` / ``.csv`` are read as text: ``text`` is the
  file verbatim, ``normalised_text`` is the same text with whitespace
  collapsed, and ``method`` is ``verbatim``. Binary files (``.pdf``,
  images, ``.tiff``) get ``method="none"`` and empty text — there is
  no OCR / PDF text extraction in v1, and nothing is invented to
  fill the gap. A human can add a ``manual`` transcription later.
- **Reversible.** Like a GEDCOM import, the import writes a manifest
  audit row (``action=file_import``, ``entity_type=import_run``) and
  every created row's audit entry carries the import run id, so
  :func:`genealogy_agent.tree.gedcom_import.undo_import_run` undoes
  it. Vault files stay on disk on undo (content-addressed, possibly
  shared) — only the rows are removed.
- Bulk mode, as with GEDCOM import: ``auto_sync`` off during the
  import, canonical files written once at the end.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from genealogy_agent.evidence.vault import hash_file
from genealogy_agent.tree.gedcom_import import (
    ImportResult,
    import_gedcom,
)
from genealogy_agent.tree.models import new_uuid
from genealogy_agent.tree.schemas import EvidenceCreate, RunCreate, SourceCreate
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "FileImportResult",
    "SUPPORTED_SUFFIXES",
    "import_local_file",
    "normalise_extraction",
]

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = frozenset(
    {".ged", ".csv", ".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".txt", ".md"}
)

_TEXT_SUFFIXES = frozenset({".txt", ".md", ".csv"})

_TYPE_BY_SUFFIX = {
    ".ged": "gedcom",
    ".csv": "csv",
    ".pdf": "pdf",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".tiff": "image",
    ".tif": "image",
    ".txt": "text",
    ".md": "note",
}


@dataclass
class FileImportResult:
    """What importing one local file did."""

    run_id: str
    kind: str  # "gedcom" (routed to the GEDCOM import) or "file"
    path: str
    file_sha256: str
    source_id: str = ""
    evidence_id: str = ""
    transcription_id: str = ""
    transcription_method: str = ""
    warnings: list[str] | None = None
    gedcom_result: ImportResult | None = None


def normalise_extraction(text: str) -> str:
    """Normalised extraction: whitespace collapsed, ends stripped.

    The verbatim text is always kept alongside (``Transcription.text``),
    so normalisation never destroys the original wording.
    """
    return re.sub(r"\s+", " ", text).strip()


def import_local_file(
    store: TreeStore,
    path: str | Path,
    *,
    source_title: str | None = None,
    run_id: str | None = None,
) -> FileImportResult:
    """Import one local file (GEN-024)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"file not found: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(
            f"unsupported file type {suffix!r} for {file_path.name}; "
            f"supported: {sorted(SUPPORTED_SUFFIXES)}"
        )
    if suffix == ".ged":
        # A GEDCOM is a tree, not a blob: build the tree from it.
        result = import_gedcom(store, file_path, run_id=run_id)
        return FileImportResult(
            run_id=result.run_id,
            kind="gedcom",
            path=str(file_path),
            file_sha256=result.file_sha256,
            gedcom_result=result,
        )

    run = run_id or f"fileimport-{new_uuid()[:12]}"
    warnings: list[str] = []
    old_run_id = store.run_id
    old_auto_sync = store.auto_sync
    store.run_id = run
    store.auto_sync = False
    try:
        store.start_run(RunCreate(run_id=run))
        source = store.add_source(
            SourceCreate(
                title=source_title or file_path.name,
                type=_TYPE_BY_SUFFIX[suffix],
                url_or_path=str(file_path),
                notes=(
                    f"Local file import {datetime.now(UTC).isoformat()}; "
                    f"file SHA-256 {hash_file(file_path)}"
                ),
            )
        )
        if suffix in _TEXT_SUFFIXES:
            text = file_path.read_text(encoding="utf-8", errors="replace")
            if "\ufffd" in text:
                warnings.append(
                    "file had undecodable bytes; they were replaced with "
                    "U+FFFD in the transcription — check the original"
                )
            method = "verbatim"
            normalised = normalise_extraction(text)
        else:
            text = ""
            normalised = ""
            method = "none"
            warnings.append(
                "binary file: no text extraction in v1 (no OCR / PDF "
                "extraction); add a manual transcription if needed"
            )
        evidence = store.add_evidence(
            source.id,
            file_path,
            EvidenceCreate(extracted_text=text),
        )
        transcription = store.add_transcription(
            evidence.id,
            text=text,
            normalised_text=normalised,
            method=method,
        )
        created = {
            "sources": [source.id],
            "evidence": [evidence.id],
            "transcriptions": [transcription.id],
        }
        store.record_audit(
            action="file_import",
            entity_type="import_run",
            entity_id=run,
            after={
                "file": str(file_path),
                "file_sha256": hash_file(file_path),
                "created": created,
                "warnings": warnings,
            },
        )
        store.finish_run(run, tasks_attempted=1, findings_count=0)
    finally:
        store.run_id = old_run_id
        store.auto_sync = old_auto_sync
    store.write_files()
    logger.info("local file import %s: %s (%s)", run, file_path.name, method)
    return FileImportResult(
        run_id=run,
        kind="file",
        path=str(file_path),
        file_sha256=hash_file(file_path),
        source_id=source.id,
        evidence_id=evidence.id,
        transcription_id=transcription.id,
        transcription_method=method,
        warnings=warnings,
    )

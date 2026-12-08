"""Evidence vault (GEN-013, SPEC §7.2 FR-E3).

- The original file is **never modified**: the vault copies it into
  ``<evidence_dir>/`` and only ever reads the copy.
- The stored file is named ``<sha256[:16]><original extension>`` so
  the same content stored twice is the same file (idempotent import).
  The original filename is kept on the ``Evidence`` row.
- The SHA-256 of the copied bytes is stored on the ``Evidence`` row
  and verified on every read. A mismatch raises
  :class:`EvidenceHashMismatch` — the file was changed or corrupted
  after import, and the tree must not silently trust it.
- MIME type is guessed from the filename; unknown types fall back to
  ``application/octet-stream``.
"""

from __future__ import annotations

import hashlib
import mimetypes
import shutil
from pathlib import Path

from sqlalchemy.orm import Session

from genealogy_agent.tree.models import Evidence

__all__ = [
    "EvidenceHashMismatch",
    "add_evidence_file",
    "hash_file",
    "read_evidence_bytes",
    "verify_evidence_file",
]

_CHUNK = 1024 * 1024


class EvidenceHashMismatch(ValueError):
    """Stored evidence file no longer matches its recorded SHA-256."""


def hash_file(path: str | Path) -> str:
    """SHA-256 hex digest of a file's bytes."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def add_evidence_file(
    session: Session,
    *,
    source_id: str,
    src_path: str | Path,
    evidence_dir: str | Path,
    extracted_text: str = "",
) -> Evidence:
    """Copy ``src_path`` into the vault and record it.

    The source file is only read, never written or moved. Returns the
    ``Evidence`` row (committed by the caller). If identical content
    is already in the vault, the existing file is reused and a new row
    still records the (source, file) link.
    """
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"evidence file not found: {src}")
    vault_dir = Path(evidence_dir)
    vault_dir.mkdir(parents=True, exist_ok=True)
    sha = hash_file(src)
    stored_name = f"{sha[:16]}{src.suffix}"
    stored_path = vault_dir / stored_name
    if not stored_path.is_file():
        shutil.copyfile(src, stored_path)
        if hash_file(stored_path) != sha:
            stored_path.unlink(missing_ok=True)
            raise OSError(f"copy of {src} failed hash check; not stored")
    mime, _ = mimetypes.guess_type(src.name)
    row = Evidence(
        source_id=source_id,
        file_path=stored_name,
        original_filename=src.name,
        sha256=sha,
        mime=mime or "application/octet-stream",
        extracted_text=extracted_text,
    )
    session.add(row)
    return row


def verify_evidence_file(row: Evidence, evidence_dir: str | Path) -> bool:
    """True when the stored file still matches the recorded SHA-256."""
    stored_path = Path(evidence_dir) / row.file_path
    if not stored_path.is_file():
        return False
    return hash_file(stored_path) == row.sha256


def read_evidence_bytes(row: Evidence, evidence_dir: str | Path) -> bytes:
    """Read a stored evidence file, verifying its hash first.

    Raises :class:`EvidenceHashMismatch` when the bytes no longer
    match the hash recorded at import.
    """
    stored_path = Path(evidence_dir) / row.file_path
    if not stored_path.is_file():
        raise FileNotFoundError(f"stored evidence file missing: {stored_path}")
    data = stored_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != row.sha256:
        raise EvidenceHashMismatch(
            f"evidence {row.id} ({row.original_filename}) no longer "
            f"matches its recorded SHA-256; the file was changed after import"
        )
    return data

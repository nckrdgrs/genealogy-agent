"""Evidence vault (GEN-013, SPEC §7.2 FR-E3).

Evidence files live under ``data/evidence/`` and are never modified:
the vault copies a file in, stores the SHA-256 of the bytes it copied,
and verifies that hash on every read.
"""

from genealogy_agent.evidence.vault import (
    EvidenceHashMismatch,
    add_evidence_file,
    hash_file,
    read_evidence_bytes,
    verify_evidence_file,
)

__all__ = [
    "EvidenceHashMismatch",
    "add_evidence_file",
    "hash_file",
    "read_evidence_bytes",
    "verify_evidence_file",
]

"""Audit log (GEN-004 / SPEC §8).

Every CLI action that changes state appends one JSON line to
``<logs_dir>/audit.jsonl`` with the run ID, actor, action, entity, and a
before/after payload. Read-only commands (e.g. ``status``) write nothing.

In Sprint 0 there is no tree yet, so no state-changing command exists;
this module is the hook later sprints will call.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

__all__ = ["append_audit"]


def append_audit(
    *,
    logs_dir: str | Path,
    run_id: str,
    actor: str,
    action: str,
    entity: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> Path:
    """Append one audit entry and return the audit file path."""
    logs_path = Path(logs_dir)
    logs_path.mkdir(parents=True, exist_ok=True)
    audit_file = logs_path / "audit.jsonl"
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "run_id": run_id,
        "actor": actor,
        "action": action,
        "entity": entity,
        "before": before or {},
        "after": after or {},
    }
    with audit_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return audit_file

"""Hybrid SQLite + files sync (GEN-015, D1, SPEC §8).

Two canonical artefacts live in the data directory:

- ``tree.json`` — the **full canonical copy**. Every table, every
  claim (proposed, approved, rejected, preferred), every citation,
  every audit row. Rebuilding SQLite from this file alone must
  reproduce the same persons/claims/citations.
- ``tree.ged`` — the **export view**: GEDCOM 7, preferred claims
  only, living persons excluded unless the export asked for them.
  It is a view, not a backup; GEDCOM import is GEN-021 (Sprint 2).

Sync rule (SPEC §8 open sub-decision, decided here for Sprint 1 —
the owner may correct it):

- SQLite is authoritative *during a run*. After every approved
  change (and on export/backup) both files are written.
- ``meta`` holds ``last_approved_change`` (ISO timestamp of the
  newest approved change), ``revision`` (integer, bumped on every
  approved change), and ``content_sha256`` (hash of the canonical
  tables at the last write). ``tree.json`` embeds the same three
  values.
- On divergence the **newer approved-change timestamp wins**; if
  the timestamps tie, the higher revision wins; if those tie too,
  the content hash decides which side changed since the last write
  (a file hand-edited in git counts as changed). If *both* sides
  changed, SQLite wins — it is the working store during a run —
  and the divergence is logged. Nothing is ever silently
  overwritten: every resolution is logged and written to the
  audit log.
- A file-only rebuild drops and re-creates every table from
  ``tree.json`` (evidence *files* stay in ``data/evidence/``; only
  their metadata rows are rebuilt).

Atomicity: files are written to ``<name>.tmp`` and renamed into
place, so a crash mid-write never leaves a half-written canonical
file.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from sqlalchemy import DateTime, Engine, Table
from sqlalchemy.orm import Session

from genealogy_agent.tree import gedcom_io
from genealogy_agent.tree.models import (
    AuditLog,
    Base,
    Citation,
    Claim,
    Event,
    Evidence,
    ExternalId,
    Family,
    Finding,
    Hypothesis,
    Meta,
    NameVariant,
    Person,
    PersonFamily,
    Proposal,
    ResearchTask,
    Run,
    SchemaMigration,
    Source,
    Transcription,
    new_uuid,
    row_to_dict,
)

__all__ = [
    "FORMAT_VERSION",
    "SyncCheck",
    "SyncStatus",
    "build_canonical_dict",
    "canonical_write_lock",
    "check_divergence",
    "content_hash",
    "gedcom_filename",
    "json_filename",
    "read_canonical_dict",
    "rebuild_database_from_files",
    "resolve_divergence",
    "write_canonical_files",
]

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
json_filename = "tree.json"
gedcom_filename = "tree.ged"

SyncStatus = Literal["in_sync", "db_newer", "file_newer", "no_files", "no_db"]

# Delete children before parents; insert in the reverse order.
_INSERT_ORDER: list[type[Base]] = [
    SchemaMigration,
    Meta,
    Source,
    Family,
    Person,
    Claim,
    ExternalId,
    NameVariant,
    PersonFamily,
    Event,
    Evidence,
    Transcription,
    ResearchTask,
    Hypothesis,
    Finding,
    Citation,
    Proposal,
    AuditLog,
    Run,
]
_DELETE_ORDER: list[type[Base]] = list(reversed(_INSERT_ORDER))

# Tables excluded from the content hash: sync bookkeeping, not tree content.
_HASH_EXCLUDED = {"meta", "schema_migrations"}

# --- cross-process canonical-write lock (Sprint 6) -------------------
# Daemon + web UI + CLI can flush canonical files concurrently; an
# unlocked older snapshot could rename over a newer one. The lock
# is a file lock (fcntl on POSIX, msvcrt on Windows) held for the
# whole snapshot+write, re-entrant per thread so resolve_divergence
# can call write_canonical_files inside it.
_LOCK_GUARD = threading.Lock()
_LOCK_STATE: dict[str, tuple[int, int, Any]] = {}


@contextmanager
def canonical_write_lock(data_dir: str | Path) -> Iterator[None]:
    """Hold the per-data-dir canonical write lock (re-entrant)."""
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    key = str(data_path.resolve())
    ident = threading.get_ident()
    with _LOCK_GUARD:
        held = _LOCK_STATE.get(key)
        if held is not None and held[0] == ident:
            _LOCK_STATE[key] = (ident, held[1] + 1, held[2])
            handle = None
        else:
            handle = open(data_path / ".canonical.lock", "a+b")  # noqa: SIM115
    if handle is not None:
        try:
            handle.seek(0)
            if os.name == "nt":  # Windows: lock the first byte.
                msvcrt: Any = importlib.import_module("msvcrt")

                if handle.tell() == 0 and os.fstat(handle.fileno()).st_size == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except BaseException:
            handle.close()
            raise
        with _LOCK_GUARD:
            _LOCK_STATE[key] = (ident, 1, handle)
    try:
        yield
    finally:
        held_handle = None
        with _LOCK_GUARD:
            current = _LOCK_STATE.get(key)
            if current is not None and current[0] == ident:
                if current[1] > 1:
                    _LOCK_STATE[key] = (ident, current[1] - 1, current[2])
                else:
                    del _LOCK_STATE[key]
                    held_handle = current[2]
        if held_handle is not None:
          try:
            if os.name == "nt":
                msvcrt = importlib.import_module("msvcrt")

                held_handle.seek(0)
                msvcrt.locking(held_handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(held_handle.fileno(), fcntl.LOCK_UN)
          finally:
            held_handle.close()


@dataclass(frozen=True)
class SyncCheck:
    """Result of comparing the DB sync state with the canonical files."""

    status: SyncStatus
    db_revision: int
    file_revision: int | None
    db_last_change: str | None
    file_last_change: str | None
    detail: str


def _meta(session: Session) -> dict[str, str]:
    return {row.key: row.value for row in session.query(Meta).all()}


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def content_hash(tables: dict[str, list[dict[str, Any]]]) -> str:
    """Hash of the tree-content tables (meta/migrations excluded)."""
    content = {k: v for k, v in tables.items() if k not in _HASH_EXCLUDED}
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _row_from_dict(model: type[Base], data: dict[str, Any]) -> Base:
    kwargs: dict[str, Any] = {}
    for column in model.__table__.columns:
        if column.name not in data:
            continue
        value = data[column.name]
        if isinstance(column.type, DateTime) and isinstance(value, str):
            value = datetime.fromisoformat(value)
        kwargs[column.name] = value
    return model(**kwargs)


def _table_key(model: type[Base]) -> str:
    return str(model.__tablename__)


def _ordered_rows(session: Session, model: type[Base]) -> list[Base]:
    """All rows of a table, in primary-key order (deterministic output)."""
    table = cast(Table, model.__table__)
    return list(session.query(model).order_by(*table.primary_key.columns).all())


def build_canonical_dict(session: Session) -> dict[str, Any]:
    """Serialise the whole DB (every table) into the canonical dict."""
    meta = _meta(session)
    tables: dict[str, list[dict[str, Any]]] = {}
    for model in _INSERT_ORDER:
        rows = _ordered_rows(session, model)
        tables[_table_key(model)] = [row_to_dict(row) for row in rows]
    return {
        "format_version": FORMAT_VERSION,
        "last_approved_change": meta.get("last_approved_change"),
        "revision": int(meta.get("revision", "0")),
        "content_sha256": content_hash(tables),
        "tables": tables,
    }


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_canonical_files_locked(
    engine: Engine,
    data_dir: str | Path,
    *,
    include_living: bool = False,
    cutoff_years: int = 110,
) -> tuple[Path, Path]:
    """Write ``tree.json`` (full) and ``tree.ged`` (export view).

    Returns ``(json_path, gedcom_path)``. Records the new content
    hash in ``meta`` first, so a later divergence check can tell
    which side changed. Does not change the revision — the revision
    is bumped by approved mutations, not by writing.
    """
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    with Session(engine) as session:
        canonical = build_canonical_dict(session)
        content = canonical["content_sha256"]
        row = session.get(Meta, "content_sha256")
        if row is None:
            row = Meta(key="content_sha256", value=content)
        else:
            row.value = content
        session.add(row)
        session.commit()
        canonical = build_canonical_dict(session)
        gedcom_text = gedcom_io.export_gedcom(
            session, include_living=include_living, cutoff_years=cutoff_years
        )
    json_path = data_path / json_filename
    _atomic_write(json_path, json.dumps(canonical, indent=2, sort_keys=True) + "\n")
    gedcom_path = data_path / gedcom_filename
    _atomic_write(gedcom_path, gedcom_text)
    return json_path, gedcom_path


def write_canonical_files(
    engine: Engine,
    data_dir: str | Path,
    *,
    include_living: bool = False,
    cutoff_years: int = 110,
) -> tuple[Path, Path]:
    """Write canonical files under the cross-process write lock."""
    with canonical_write_lock(data_dir):
        return _write_canonical_files_locked(
            engine, data_dir,
            include_living=include_living, cutoff_years=cutoff_years,
        )


def read_canonical_dict(path: str | Path) -> dict[str, Any]:
    """Read and validate a canonical JSON file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"not a genealogy-agent canonical file (v{FORMAT_VERSION}): {path}")
    tables = raw.get("tables")
    if not isinstance(tables, dict):
        raise ValueError(f"canonical file has no tables: {path}")
    return raw


def rebuild_database_from_files(
    engine: Engine,
    data_dir: str | Path,
    *,
    actor: str = "sync",
    run_id: str = "-",
) -> dict[str, int]:
    """Drop every table's rows and re-create them from ``tree.json``.

    Returns a per-table row count. Evidence *files* are untouched —
    only their metadata rows are rebuilt. The rebuild itself is
    recorded in the audit log (so the rebuilt DB has one more audit
    row than the file it was rebuilt from, which is correct: the
    rebuild is a new event).
    """
    from genealogy_agent.tree.migrations import apply_migrations

    data_path = Path(data_dir)
    canonical = read_canonical_dict(data_path / json_filename)
    tables = canonical["tables"]
    counts: dict[str, int] = {}
    apply_migrations(engine)
    with Session(engine) as session:
        for model in _DELETE_ORDER:
            session.query(model).delete()
        for model in _INSERT_ORDER:
            key = _table_key(model)
            rows = tables.get(key, [])
            for row_data in rows:
                if not isinstance(row_data, dict):
                    continue
                session.add(_row_from_dict(model, row_data))
            # Flush per table (GEN-156): with foreign_keys=ON the
            # insert order must be real, not whatever order the
            # unit of work chooses at commit time.
            session.flush()
            counts[key] = len(rows)
        session.add(
            AuditLog(
                id=new_uuid(),
                run_id=run_id,
                actor=actor,
                action="sync_rebuild",
                entity_type="tree",
                entity_id="*",
                before_json=json.dumps({"source": "tree.json"}),
                after_json=json.dumps(
                    {"rebuilt_tables": counts, "revision": canonical.get("revision")}
                ),
            )
        )
        session.commit()
    logger.warning(
        "rebuilt SQLite from %s (revision %s)",
        data_path / json_filename, canonical.get("revision"),
    )
    return counts


def _db_is_empty(session: Session) -> bool:
    """True when the DB holds no tree content at all.

    Every content table counts — a DB with only sources (no persons
    yet) is *not* empty; adopting the file over it would destroy the
    sources.
    """
    for model in _INSERT_ORDER:
        if model in (Meta, SchemaMigration):
            continue
        if session.query(model).count() > 0:
            return False
    return True


def check_divergence(engine: Engine, data_dir: str | Path) -> SyncCheck:
    """Compare DB sync state with the canonical files (read-only)."""
    data_path = Path(data_dir)
    db_path = data_path / "tree.db"
    json_path = data_path / json_filename
    if not db_path.is_file():
        return SyncCheck("no_db", 0, None, None, None, "no tree.db yet")
    if not json_path.is_file():
        return SyncCheck("no_files", 0, None, None, None, "no canonical tree.json yet")
    try:
        canonical = read_canonical_dict(json_path)
    except (ValueError, json.JSONDecodeError) as exc:
        return SyncCheck(
            "db_newer", 0, None, None, None,
            f"canonical file unreadable ({exc}); DB wins",
        )
    file_revision = int(canonical.get("revision") or 0)
    file_ts = canonical.get("last_approved_change")
    file_hash = content_hash(canonical["tables"])
    try:
        with Session(engine) as session:
            meta = _meta(session)
            db_revision = int(meta.get("revision", "0"))
            db_ts = meta.get("last_approved_change")
            meta_hash = meta.get("content_sha256")
            db_empty = _db_is_empty(session)
            db_tables: dict[str, list[dict[str, Any]]] = {}
            for model in _INSERT_ORDER:
                rows = _ordered_rows(session, model)
                db_tables[_table_key(model)] = [row_to_dict(row) for row in rows]
            db_hash = content_hash(db_tables)
    except Exception:
        # The DB file exists but has no schema yet (e.g. a 0-byte file):
        # treat it as "no DB" rather than crashing the check.
        return SyncCheck("no_db", 0, None, None, None, "tree.db has no schema yet")
    if db_empty and file_hash != content_hash({}):
        return SyncCheck(
            "file_newer", db_revision, file_revision, db_ts, file_ts,
            "DB is empty; adopting the canonical file",
        )
    db_time = _parse_ts(db_ts)
    file_time = _parse_ts(file_ts)
    if db_time is not None and file_time is not None:
        if file_time > db_time:
            return SyncCheck(
                "file_newer", db_revision, file_revision, db_ts, file_ts,
                "canonical file has a newer approved change",
            )
        if db_time > file_time:
            return SyncCheck(
                "db_newer", db_revision, file_revision, db_ts, file_ts,
                "DB has a newer approved change",
            )
    if file_revision > db_revision:
        return SyncCheck(
            "file_newer", db_revision, file_revision, db_ts, file_ts,
            "canonical file has a higher revision",
        )
    if db_revision > file_revision:
        return SyncCheck(
            "db_newer", db_revision, file_revision, db_ts, file_ts,
            "DB has a higher revision",
        )
    db_changed = meta_hash is None or db_hash != meta_hash
    file_changed = meta_hash is None or file_hash != meta_hash
    if file_changed and not db_changed:
        return SyncCheck(
            "file_newer", db_revision, file_revision, db_ts, file_ts,
            "canonical file changed since the last write (e.g. hand-edited)",
        )
    if db_changed and not file_changed:
        return SyncCheck(
            "db_newer", db_revision, file_revision, db_ts, file_ts,
            "DB changed since the last write",
        )
    if db_changed and file_changed:
        return SyncCheck(
            "db_newer", db_revision, file_revision, db_ts, file_ts,
            "both sides changed since the last write; DB wins (working store)",
        )
    return SyncCheck(
        "in_sync", db_revision, file_revision, db_ts, file_ts, "in sync"
    )


def _resolve_divergence_locked(
    engine: Engine,
    data_dir: str | Path,
    *,
    actor: str = "sync",
    run_id: str = "-",
    include_living: bool = False,
    cutoff_years: int = 110,
) -> SyncCheck:
    """Apply the newer-wins rule; log what happened. Never silent."""
    check = check_divergence(engine, data_dir)
    if check.status == "in_sync" or check.status == "no_db":
        return check
    if check.status == "file_newer":
        logger.warning(
            "sync divergence: %s — rebuilding SQLite from tree.json", check.detail
        )
        rebuild_database_from_files(engine, data_dir, actor=actor, run_id=run_id)
        return check
    # db_newer / no_files / unreadable file: rewrite the files from the DB.
    # "no files yet" is bootstrap, not a divergence — log it quietly.
    if check.status == "no_files":
        logger.info("no canonical files yet — writing them from SQLite")
    else:
        logger.warning(
            "sync divergence: %s — rewriting files from SQLite", check.detail
        )
    write_canonical_files(
        engine, data_dir, include_living=include_living, cutoff_years=cutoff_years
    )
    with Session(engine) as session:
        session.add(
            AuditLog(
                id=new_uuid(),
                run_id=run_id,
                actor=actor,
                action="sync_divergence_resolved",
                entity_type="tree",
                entity_id="*",
                before_json=json.dumps({"status": check.status, "detail": check.detail}),
                after_json=json.dumps({"resolution": "files rewritten from SQLite"}),
            )
        )
        session.commit()
    # The audit row just added changes the DB content hash; rewrite the
    # files once more so the canonical copy includes the resolution.
    write_canonical_files(
        engine, data_dir, include_living=include_living, cutoff_years=cutoff_years
    )
    return check


def resolve_divergence(
    engine: Engine,
    data_dir: str | Path,
    *,
    actor: str = "sync",
    run_id: str = "-",
    include_living: bool = False,
    cutoff_years: int = 110,
) -> SyncCheck:
    """Resolve divergence under the cross-process write lock."""
    with canonical_write_lock(data_dir):
        return _resolve_divergence_locked(
            engine, data_dir, actor=actor, run_id=run_id,
            include_living=include_living, cutoff_years=cutoff_years,
        )

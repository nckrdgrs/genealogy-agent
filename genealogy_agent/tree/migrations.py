"""Schema migrations (GEN-010, GEN-024, GEN-049/050, GEN-073, GEN-156).

Migration 001 creates the whole Sprint 1 schema from the SQLAlchemy
models in ``models.py`` and records itself in ``schema_migrations``.
Migration 002 adds the ``transcriptions`` table (GEN-024).
Migration 003 adds the ``search_cache`` table (GEN-049) and the
``hypotheses.attempts`` column (GEN-050).
Migration 004 adds the ``duplicate_decisions`` table (GEN-073).
Migration 005 adds the secondary indexes on FK/lookup columns
(GEN-156, halftime hardening) — derived from the model metadata,
so the migration and ``models.py`` cannot drift apart.
Migration 006 adds ``provider_rate_limits`` (Sprint 6): shared
cross-process provider pacing state.
Migration 007 adds ``research_tasks.status_reason`` /
``status_since`` / ``next_retry_at`` (Sprint 10, GEN-173): why a
task is parked/blocked, since when, and when it is next eligible.
Each is idempotent: running it twice is a no-op the second time.

This is deliberately not Alembic in v1 — migrations are small
functions here, no extra dependency. The recorded trigger to adopt
Alembic is the first *non-additive* schema change (a column drop,
rename, or type change); additive tables/columns/indexes stay
small functions here. See PROGRESS.md decisions (GEN-157).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from sqlalchemy import Engine, Table, text
from sqlalchemy.orm import Session

from genealogy_agent.tree.models import (
    Base,
    DuplicateDecision,
    ProviderRateLimit,
    SchemaMigration,
    SearchCache,
    Transcription,
)

__all__ = [
    "MIGRATION_001",
    "MIGRATION_002",
    "MIGRATION_003",
    "MIGRATION_004",
    "MIGRATION_005",
    "MIGRATION_006",
    "MIGRATION_007",
    "apply_migrations",
    "applied_migrations",
]

MIGRATION_001 = "001"
MIGRATION_002 = "002"
MIGRATION_003 = "003"
MIGRATION_004 = "004"
MIGRATION_005 = "005"
MIGRATION_006 = "006"
MIGRATION_007 = "007"


def applied_migrations(engine: Engine) -> set[str]:
    """IDs of migrations already recorded (empty if the DB is brand new)."""
    Base.metadata.create_all(
        engine, tables=[cast(Table, SchemaMigration.__table__)]
    )
    with Session(engine) as session:
        rows = session.query(SchemaMigration.id).all()
        return {row[0] for row in rows}


def _record_migration(engine: Engine, migration_id: str) -> None:
    with Session(engine) as session:
        session.add(
            SchemaMigration(id=migration_id, applied_at=datetime.now(UTC))
        )
        session.commit()


def apply_migrations(engine: Engine) -> list[str]:
    """Apply any pending migrations; return the IDs applied now."""
    applied: list[str] = []
    already = applied_migrations(engine)
    if MIGRATION_001 not in already:
        Base.metadata.create_all(engine)
        _record_migration(engine, MIGRATION_001)
        applied.append(MIGRATION_001)
    if MIGRATION_002 not in already:
        # create_all is additive: only the missing table is created.
        Base.metadata.create_all(
            engine, tables=[cast(Table, Transcription.__table__)]
        )
        _record_migration(engine, MIGRATION_002)
        applied.append(MIGRATION_002)
    if MIGRATION_003 not in already:
        Base.metadata.create_all(
            engine, tables=[cast(Table, SearchCache.__table__)]
        )
        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(hypotheses)")
                ).fetchall()
            }
            if "attempts" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE hypotheses "
                        "ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0"
                    )
                )
        _record_migration(engine, MIGRATION_003)
        applied.append(MIGRATION_003)
    if MIGRATION_004 not in already:
        # create_all is additive: only the missing table is created.
        Base.metadata.create_all(
            engine, tables=[cast(Table, DuplicateDecision.__table__)]
        )
        _record_migration(engine, MIGRATION_004)
        applied.append(MIGRATION_004)
    if MIGRATION_005 not in already:
        # Secondary indexes (GEN-156), derived from model metadata
        # so this migration can never drift from models.py. On a
        # fresh DB, migration 001's create_all already made them;
        # IF NOT EXISTS makes this a no-op there.
        with engine.begin() as connection:
            for table in Base.metadata.sorted_tables:
                for index in table.indexes:
                    index_columns = ", ".join(
                        column.name for column in index.columns
                    )
                    connection.execute(
                        text(
                            f"CREATE INDEX IF NOT EXISTS {index.name} "
                            f"ON {table.name} ({index_columns})"
                        )
                    )
        _record_migration(engine, MIGRATION_005)
        applied.append(MIGRATION_005)
    if MIGRATION_006 not in already:
        Base.metadata.create_all(
            engine, tables=[cast(Table, ProviderRateLimit.__table__)]
        )
        _record_migration(engine, MIGRATION_006)
        applied.append(MIGRATION_006)
    if MIGRATION_007 not in already:
        # Additive columns (GEN-173); fresh DBs already have them
        # from migration 001's create_all, so check first.
        with engine.begin() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA table_info(research_tasks)")
                ).fetchall()
            }
            additions = {
                "status_reason": "TEXT NOT NULL DEFAULT ''",
                "status_since": "DATETIME",
                "next_retry_at": "DATETIME",
            }
            for column, ddl in additions.items():
                if column not in columns:
                    connection.execute(
                        text(
                            f"ALTER TABLE research_tasks "
                            f"ADD COLUMN {column} {ddl}"
                        )
                    )
        _record_migration(engine, MIGRATION_007)
        applied.append(MIGRATION_007)
    return applied

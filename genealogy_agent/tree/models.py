"""SQLAlchemy models for the tree store (GEN-010/011/012/013/014, SPEC §8).

Design rules (D1/D2/D3):

- Every row has a stable local UUID string id. External identifiers
  (FamilySearch, Ancestry, …) live in ``external_ids`` — they are
  never a primary key (GEN-010).
- A person row holds identity only — given/surname, sex,
  living/deceased/unknown, privacy flag. It holds **no** birth/death
  dates: every fact is a claim row (GEN-011, D2).
- A claim is one fact about one subject (person, family, or event),
  with raw + normalised value/date/place, a status, and a confidence.
  Conflicting claims coexist as separate rows (GEN-011).
- ``status`` on a claim is one of ``proposed / approved / rejected /
  preferred``. ``preferred`` is the one claim per (subject, type) the
  tree displays and exports; it is chosen by the selector in
  ``store.py``, never by hand-editing a flag.
- Evidence files are referenced by path + SHA-256; the vault
  (``evidence/vault.py``) verifies the hash on read (GEN-013).
- Every agent/user tree change writes a row to ``audit_log`` with
  before/after JSON (GEN-014). The store does that, not callers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

__all__ = [
    "AuditLog",
    "Base",
    "Citation",
    "Claim",
    "DuplicateDecision",
    "Event",
    "Evidence",
    "ExternalId",
    "Family",
    "Finding",
    "Hypothesis",
    "Meta",
    "NameVariant",
    "Person",
    "PersonFamily",
    "Proposal",
    "ProviderRateLimit",
    "ResearchTask",
    "Run",
    "SchemaMigration",
    "SearchCache",
    "Source",
    "Transcription",
    "new_uuid",
    "row_to_dict",
]


def new_uuid() -> str:
    """A fresh stable local UUID (hex string, no dashes)."""
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


def row_to_dict(row: Base) -> dict[str, Any]:
    """Serialise one ORM row: column values, datetimes as ISO strings."""
    out: dict[str, Any] = {}
    for column in row.__table__.columns:
        value = getattr(row, column.name)
        if isinstance(value, datetime):
            value = value.isoformat()
        out[column.name] = value
    return out


class Base(DeclarativeBase):
    """Declarative base for all tree-store tables."""


class Meta(Base):
    """Key/value store for sync state (GEN-015).

    Keys used: ``last_approved_change`` (ISO timestamp of the newest
    approved change) and ``revision`` (integer, bumped on every
    approved change). The canonical JSON file carries the same two
    values, which is how divergence is detected.
    """

    __tablename__ = "meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class SchemaMigration(Base):
    """Applied migrations (GEN-010: migration 001 creates this schema)."""

    __tablename__ = "schema_migrations"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Person(Base):
    """Identity only — no birth/death dates on this row (GEN-010/011)."""

    __tablename__ = "persons"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    given_names: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    surname: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    birth_surname: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sex: Mapped[str] = mapped_column(String(1), nullable=False, default="U")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    privacy_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    external_ids: Mapped[list[ExternalId]] = relationship(
        "ExternalId", back_populates="person", cascade="all, delete-orphan"
    )
    name_variants: Mapped[list[NameVariant]] = relationship(
        "NameVariant", back_populates="person", cascade="all, delete-orphan"
    )


class ExternalId(Base):
    """An external identifier for a person — never a primary key."""

    __tablename__ = "external_ids"
    __table_args__ = (
        UniqueConstraint("person_id", "provider", "external_id", name="uq_external_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    person_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("persons.id"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    person: Mapped[Person] = relationship("Person", back_populates="external_ids")


class Family(Base):
    """A family unit (parents + children). Identity only."""

    __tablename__ = "families"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    type: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class PersonFamily(Base):
    """Membership of a person in a family, with a role (GEN-010)."""

    __tablename__ = "person_family"
    __table_args__ = (
        UniqueConstraint("person_id", "family_id", "role", name="uq_person_family"),
        Index("ix_person_family_family", "family_id"),
    )

    person_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("persons.id"), primary_key=True
    )
    family_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("families.id"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class NameVariant(Base):
    """An alternate name for a person (GEN-012).

    ``variant_type`` is one of ``aka / maiden / married / spelling /
    birth``. ``value_raw`` is the wording as stated; ``value_norm`` is
    the comparison form from ``places.normalise_name``.
    """

    __tablename__ = "name_variants"
    __table_args__ = (
        Index("ix_name_variants_person", "person_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    person_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("persons.id"), nullable=False
    )
    variant_type: Mapped[str] = mapped_column(String(16), nullable=False)
    value_raw: Mapped[str] = mapped_column(String(300), nullable=False)
    value_norm: Mapped[str] = mapped_column(String(300), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

    person: Mapped[Person] = relationship("Person", back_populates="name_variants")


class Claim(Base):
    """One fact about one subject — the fact-centric core (GEN-011, D2).

    ``subject_kind`` is ``person / family / event`` and ``subject_id``
    is that row's UUID. ``claim_type`` is e.g. ``name / birth / death /
    marriage / residence / occupation``. Conflicting claims coexist:
    two different birth years for the same person are two rows here,
    each with its own source, confidence, and status.
    """

    __tablename__ = "claims"
    __table_args__ = (
        Index("ix_claims_subject", "subject_kind", "subject_id"),
        Index("ix_claims_subject_type", "subject_id", "claim_type"),
        Index("ix_claims_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    subject_id: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    claim_type: Mapped[str] = mapped_column(String(32), nullable=False)
    value_raw: Mapped[str] = mapped_column(Text, nullable=False, default="")
    value_norm: Mapped[str] = mapped_column(Text, nullable=False, default="")
    date_raw: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    date_norm: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    date_qualifier: Mapped[str] = mapped_column(String(16), nullable=False, default="exact")
    place_raw: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    place_norm: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="proposed")
    confidence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class Event(Base):
    """A vital event row (SPEC §8). Claims may point at an event.

    Events are the subject of claims; a claim may also point directly
    at a person or a family. In Sprint 1 events are created only as
    claim subjects — full event CRUD arrives with the research loop.
    """

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_person", "person_id"),
        Index("ix_events_family", "family_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    person_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("persons.id"), nullable=True
    )
    family_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("families.id"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    date_raw: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    date_norm: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    place_raw: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    place_norm: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Source(Base):
    """A source is a first-class record (GEN-013, FR-E1)."""

    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    repository: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    url_or_path: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    accessed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    external_id: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Evidence(Base):
    """One stored evidence file (GEN-013, FR-E3).

    ``file_path`` is relative to the evidence directory. The original
    file is never modified — the vault copies it in and stores the
    SHA-256 of the bytes it copied; the hash is verified on every read.
    """

    __tablename__ = "evidence"
    __table_args__ = (
        Index("ix_evidence_source", "source_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    source_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("sources.id"), nullable=False
    )
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    mime: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    extracted_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Transcription(Base):
    """A transcription of one evidence file (GEN-024, migration 002).

    ``text`` is the verbatim transcription; ``normalised_text`` is
    the normalised extraction (whitespace/line-ending collapsed) —
    the two are kept apart so the original wording is never lost.
    ``method`` says how the text was produced and is always labelled:
    ``verbatim`` (plain-text file read as-is), ``none`` (binary file —
    no OCR / PDF text extraction in v1, nothing invented), or
    ``manual`` (typed in by a human later).
    """

    __tablename__ = "transcriptions"
    __table_args__ = (
        Index("ix_transcriptions_evidence", "evidence_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    evidence_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("evidence.id"), nullable=False
    )
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalised_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    method: Mapped[str] = mapped_column(String(16), nullable=False, default="verbatim")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Citation(Base):
    """A fact → source → evidence link (GEN-013, FR-E2)."""

    __tablename__ = "citations"
    __table_args__ = (
        Index("ix_citations_claim", "claim_id"),
        Index("ix_citations_source", "source_id"),
        Index("ix_citations_evidence", "evidence_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    claim_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("claims.id"), nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("sources.id"), nullable=False
    )
    evidence_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("evidence.id"), nullable=True
    )
    page: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class ResearchTask(Base):
    """One prioritised research job (GEN-014, FR-R1)."""

    __tablename__ = "research_tasks"
    __table_args__ = (
        Index("ix_research_tasks_person", "person_id"),
        Index("ix_research_tasks_status_type", "status", "type"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    person_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("persons.id"), nullable=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    due_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Why the task is parked/blocked, since when, and when it is
    # next eligible (Sprint 10, GEN-173, migration 007). Empty /
    # None for open/in-progress/done tasks. Older rows recorded
    # the reason only as a [parked: ...] due-note suffix; the
    # queue view falls back to parsing that.
    status_reason: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )
    status_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class DuplicateDecision(Base):
    """A human decision about one candidate pair (GEN-073, migration 004).

    ``keep_separate`` is the durable record that two people are
    different people: the pair is never re-proposed by the gap scan,
    the worker, or ``propose_change``. Person ids are stored in
    sorted order, so the pair (A, B) and (B, A) are the same row.
    A merged pair needs no row — the removed person no longer
    exists, so the pair cannot recur.
    """

    __tablename__ = "duplicate_decisions"
    __table_args__ = (
        UniqueConstraint(
            "person_a_id", "person_b_id", name="uq_duplicate_decision_pair"
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    person_a_id: Mapped[str] = mapped_column(String(32), nullable=False)
    person_b_id: Mapped[str] = mapped_column(String(32), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Hypothesis(Base):
    """A testable statement, logged before searching (GEN-014, FR-R2).

    ``attempts`` counts the search rounds spent on this hypothesis
    (GEN-050): at ``research.max_attempts_per_hypothesis`` attempts
    with no new information the task is parked, not deleted.
    """

    __tablename__ = "hypotheses"
    __table_args__ = (
        Index("ix_hypotheses_task", "task_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("research_tasks.id"), nullable=False
    )
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Finding(Base):
    """The result of testing a hypothesis against evidence (GEN-014)."""

    __tablename__ = "findings"
    __table_args__ = (
        Index("ix_findings_hypothesis", "hypothesis_id"),
        Index("ix_findings_evidence", "evidence_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    hypothesis_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("hypotheses.id"), nullable=False
    )
    evidence_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("evidence.id"), nullable=True
    )
    confidence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    score_breakdown_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Proposal(Base):
    """A specific tree change offered for human review (GEN-014)."""

    __tablename__ = "proposals"
    __table_args__ = (
        Index("ix_proposals_finding", "finding_id"),
        Index("ix_proposals_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    finding_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("findings.id"), nullable=True
    )
    change_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reviewed_by: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class AuditLog(Base):
    """Every tree change, with before/after JSON (GEN-014, FR-V2/FR-T7)."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        Index("ix_audit_log_run", "run_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, default="-")
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    before_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    after_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class SearchCache(Base):
    """One cached adapter response (GEN-049).

    Cache key = ``query + adapter + date`` (the date is the day the
    search ran, so a new day re-queries). ``response_json`` holds the
    serialised ``SearchResult`` list. A cached hit never re-queries
    the adapter and does not consume the worker's search budget.
    """

    __tablename__ = "search_cache"
    __table_args__ = (
        UniqueConstraint(
            "query", "adapter", "date", name="uq_search_cache_key"
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    adapter: Mapped[str] = mapped_column(String(64), nullable=False)
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class Run(Base):
    """One agent run (GEN-014, §12)."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    tasks_attempted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    report_path: Mapped[str] = mapped_column(String(1000), nullable=False, default="")


class ProviderRateLimit(Base):
    """Shared provider pacing state (Sprint 6, GEN-100).

    One row per adapter: ``next_allowed_at`` is the epoch time of
    the next unreserved call slot. Reservations are made under
    ``BEGIN IMMEDIATE`` (see ``TreeStore.reserve_rate_limit``), so
    a daemon and a manual run in different processes cannot both
    take the same slot — the in-memory limiter alone doubled the
    rate. This is operational state, not tree content: it is
    deliberately excluded from the canonical files.
    """

    __tablename__ = "provider_rate_limits"

    adapter: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_allowed_at: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )

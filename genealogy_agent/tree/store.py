"""Tree store: the SQLite working store (GEN-010–GEN-016, SPEC §8).

``TreeStore`` is the one place that writes to the tree. Every mutation
runs in a transaction, writes an ``audit_log`` row with before/after
JSON (GEN-014), bumps the sync revision when it is an approved change,
and — when ``auto_sync`` is on — resolves any divergence first and
writes the canonical files afterwards (GEN-015).

**Preferred-claim rule** (GEN-011, decided here for Sprint 1 — the
owner may correct it). For one (subject, claim type), among claims
with status ``approved`` or ``preferred``:

1. Highest confidence wins.
2. Tie: most recently *created* wins.
3. Tie: smallest claim id wins (deterministic).

The tie-break deliberately uses ``created_at``, not ``updated_at``:
the selector itself writes status changes, which would bump
``updated_at`` and flip the next selection — a recency rule on
``updated_at`` is not idempotent. ``created_at`` is immutable, so
running the selector twice always gives the same answer.

The winner's status becomes ``preferred``; any previous preferred
claim for the same (subject, type) drops back to ``approved``. Every
change is logged to ``audit_log``. ``proposed`` and ``rejected``
claims can never be preferred. A claim created with status
``preferred`` is stored as ``approved`` first and promoted only if
it wins the selector — the rule, not the caller, decides.

**Approved change** (drives the sync revision): creating a person or
family, adding a name variant / external id / event / source /
citation / evidence, adding a claim with status ``approved``, or
approving a claim. Proposed claims, research tasks, hypotheses,
findings, proposals, and runs do not bump the revision — they are
bookkeeping, not tree facts — but they are still written to the
canonical files.

Returned ORM objects are detached (``expire_on_commit=False``) with
their scalar attributes loaded; do not access unloaded relationships
on a returned object — re-query instead.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import DateTime as SADateTime
from sqlalchemy import Engine, create_engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from genealogy_agent.evidence import vault as vault_module
from genealogy_agent.logging_setup import get_run_id
from genealogy_agent.tree import gedcom_io
from genealogy_agent.tree import sync as sync_module
from genealogy_agent.tree.dates import DateParseError, parse_date
from genealogy_agent.tree.migrations import apply_migrations
from genealogy_agent.tree.models import (
    AuditLog,
    Citation,
    Claim,
    DuplicateDecision,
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
    Source,
    Transcription,
    new_uuid,
    row_to_dict,
)
from genealogy_agent.tree.places import normalise_name, normalise_place
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    EventCreate,
    EvidenceCreate,
    ExternalIdCreate,
    FamilyCreate,
    FindingCreate,
    HypothesisCreate,
    NameVariantCreate,
    PersonCreate,
    PersonFamilyCreate,
    ProposalCreate,
    ResearchTaskCreate,
    RunCreate,
    SourceCreate,
)
from genealogy_agent.tree.sync import SyncCheck

__all__ = ["TreeStore"]

logger = logging.getLogger(__name__)


class TreeStore:
    """SQLite working store + canonical-file sync for one data directory."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        auto_sync: bool = True,
        cutoff_years: int = 110,
        include_living: bool = False,
        evidence_dir: str | Path | None = None,
        actor: str = "user",
        run_id: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "tree.db"
        self.evidence_dir = Path(evidence_dir) if evidence_dir else self.data_dir / "evidence"
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.auto_sync = auto_sync
        # Canonical-write coalescing (Sprint 6, GEN-161 verdict):
        # inside coalesce_canonical_writes() mutations only mark
        # the files dirty; one flush at the end rewrites them.
        self._canonical_dirty = False
        self._coalesce_depth = 0
        self._canonical_lock = threading.RLock()
        self.cutoff_years = cutoff_years
        # Sprint 9: privacy.include_living (config default True).
        # Library default stays False so direct construction in
        # tests keeps Sprint 8 behaviour unless opted in.
        self.include_living = include_living
        self.actor = actor
        self.run_id = run_id or get_run_id()
        self._engine: Engine = create_engine(f"sqlite:///{self.db_path}")

        @event.listens_for(self._engine, "connect")
        def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
            # GEN-156 (halftime hardening): enforce the foreign
            # keys the schema declares, WAL so the web UI and a
            # worker run do not block each other on reads, and a
            # busy timeout instead of an instant "database is
            # locked" when two writers collide.
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        self._sessions: sessionmaker[Session] = sessionmaker(
            bind=self._engine, expire_on_commit=False
        )
        self.init_db()

    # -- setup ----------------------------------------------------------

    def init_db(self) -> list[str]:
        """Apply pending migrations (001 creates the Sprint 1 schema)."""
        return apply_migrations(self._engine)

    def checkpoint(self) -> None:
        """Fold the WAL back into ``tree.db`` (GEN-156).

        Backup copies the single ``tree.db`` file; without a
        checkpoint, recent commits could live only in
        ``tree.db-wal`` and the copy would be stale.
        """
        with self._engine.connect() as connection:
            connection.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))

    def pragma(self, name: str) -> str:
        """One SQLite PRAGMA value on a store connection (tests/status)."""
        with self._engine.connect() as connection:
            row = connection.execute(text(f"PRAGMA {name}")).fetchone()
            return str(row[0]) if row is not None else ""

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A read-only session (caller commits nothing)."""
        session = self._sessions()
        try:
            yield session
        finally:
            session.close()

    @property
    def canonical_dirty(self) -> bool:
        """True when committed mutations await a canonical flush."""
        return self._canonical_dirty

    @contextmanager
    def coalesce_canonical_writes(self) -> Iterator[None]:
        """Batch canonical-file rewrites (Sprint 6).

        Divergence is resolved once on entry; mutations inside
        only set the dirty flag; the outermost exit flushes once
        (even when the body raised — committed work must reach
        the files). A process crash inside the block leaves the
        files stale but SQLite current: the next sync resolves
        DB-newer and rewrites them, so no approved data is lost.
        """
        with self._canonical_lock:
            outermost = self._coalesce_depth == 0
            if outermost and self.auto_sync and not self._canonical_dirty:
                sync_module.resolve_divergence(
                    self._engine, self.data_dir,
                    actor=self.actor, run_id=self.run_id,
                    cutoff_years=self.cutoff_years,
                    include_living=self.include_living,
                )
            self._coalesce_depth += 1
        try:
            yield
        finally:
            with self._canonical_lock:
                self._coalesce_depth -= 1
                flush = self._coalesce_depth == 0 and self._canonical_dirty
            if flush:
                self.flush_canonical_files()

    def flush_canonical_files(
        self, *, force: bool = False
    ) -> tuple[Path, Path] | None:
        """Rewrite canonical files if dirty (or always, if forced)."""
        with self._canonical_lock:
            if not force and not self._canonical_dirty:
                return None
            paths = sync_module.write_canonical_files(
                self._engine, self.data_dir, cutoff_years=self.cutoff_years,
                include_living=self.include_living,
            )
            self._canonical_dirty = False
            return paths

    def reserve_rate_limit(
        self, adapter: str, *, interval_seconds: float, now_epoch: float
    ) -> float:
        """Reserve the next provider call slot, cross-process.

        Atomic under ``BEGIN IMMEDIATE``: two runners reserving at
        the same moment get slots one interval apart. Returns the
        seconds the caller must wait before calling.
        """
        if interval_seconds <= 0:
            return 0.0
        with self._engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    text(
                        "SELECT next_allowed_at FROM provider_rate_limits "
                        "WHERE adapter = :adapter"
                    ),
                    {"adapter": adapter},
                ).fetchone()
                next_allowed = float(row[0]) if row is not None else 0.0
                scheduled = max(now_epoch, next_allowed)
                connection.execute(
                    text(
                        "INSERT INTO provider_rate_limits "
                        "(adapter, next_allowed_at, updated_at) "
                        "VALUES (:adapter, :next, CURRENT_TIMESTAMP) "
                        "ON CONFLICT(adapter) DO UPDATE SET "
                        "next_allowed_at = excluded.next_allowed_at, "
                        "updated_at = CURRENT_TIMESTAMP"
                    ),
                    {
                        "adapter": adapter,
                        "next": scheduled + interval_seconds,
                    },
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return max(0.0, scheduled - now_epoch)

    @contextmanager
    def _write_tx(self) -> Iterator[Session]:
        """A mutating transaction.

        Resolves divergence first (newer side wins, logged), commits
        on success, then rewrites the canonical files — or, inside
        coalesce_canonical_writes(), only marks them dirty.
        """
        coalescing = self._coalesce_depth > 0
        if self.auto_sync and not coalescing and not self._canonical_dirty:
            sync_module.resolve_divergence(
                self._engine, self.data_dir,
                actor=self.actor, run_id=self.run_id,
                cutoff_years=self.cutoff_years,
                include_living=self.include_living,
            )
        session = self._sessions()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        if self.auto_sync:
            if coalescing:
                self._canonical_dirty = True
            else:
                sync_module.write_canonical_files(
                    self._engine, self.data_dir,
                    cutoff_years=self.cutoff_years,
                    include_living=self.include_living,
                )
                self._canonical_dirty = False

    # -- internal helpers ------------------------------------------------

    def _audit(
        self,
        session: Session,
        *,
        action: str,
        entity_type: str,
        entity_id: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        actor: str | None = None,
    ) -> None:
        session.add(
            AuditLog(
                id=new_uuid(),
                run_id=self.run_id,
                actor=actor or self.actor,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                before_json=json.dumps(before or {}, default=str),
                after_json=json.dumps(after or {}, default=str),
            )
        )

    def _mark_approved_change(self, session: Session) -> None:
        """Bump the sync revision + timestamp (GEN-015)."""
        meta = {row.key: row.value for row in session.query(Meta).all()}
        revision = int(meta.get("revision", "0")) + 1
        for key, value in (
            ("revision", str(revision)),
            ("last_approved_change", datetime.now(UTC).isoformat()),
        ):
            row = session.get(Meta, key)
            if row is None:
                row = Meta(key=key, value=value)
            else:
                row.value = value
            session.add(row)

    @staticmethod
    def _claim_norms(data: ClaimCreate) -> tuple[str, str, str, str]:
        """(value_norm, date_norm, date_qualifier, place_norm) for a claim.

        Raises DateParseError on an unparseable date — never stored.
        """
        if data.claim_type == "name":
            value_norm = normalise_name(data.value_raw)
        else:
            value_norm = data.value_raw.strip()
        date_norm = ""
        qualifier = "exact"
        if data.date_raw.strip():
            parsed = parse_date(data.date_raw)
            date_norm = parsed.norm
            qualifier = parsed.qualifier
        place_norm = normalise_place(data.place_raw) if data.place_raw.strip() else ""
        return value_norm, date_norm, qualifier, place_norm

    # -- preferred-claim selector (GEN-011) ------------------------------

    def _select_preferred(
        self, session: Session, subject_id: str, subject_kind: str, claim_type: str
    ) -> Claim | None:
        candidates = session.scalars(
            select(Claim).where(
                Claim.subject_id == subject_id,
                Claim.subject_kind == subject_kind,
                Claim.claim_type == claim_type,
                Claim.status.in_(["approved", "preferred"]),
            )
        ).all()
        if not candidates:
            return None
        return sorted(
            candidates,
            key=lambda c: (
                -c.confidence,
                -c.created_at.timestamp(),
                c.id,
            ),
        )[0]

    def _apply_preferred(
        self,
        session: Session,
        subject_id: str,
        subject_kind: str,
        claim_type: str,
        *,
        actor: str | None = None,
    ) -> Claim | None:
        """Enforce the preferred-claim rule; log every status change."""
        winner = self._select_preferred(session, subject_id, subject_kind, claim_type)
        candidates = session.scalars(
            select(Claim).where(
                Claim.subject_id == subject_id,
                Claim.subject_kind == subject_kind,
                Claim.claim_type == claim_type,
                Claim.status.in_(["approved", "preferred"]),
            )
        ).all()
        for claim in candidates:
            if winner is not None and claim.id == winner.id:
                if claim.status != "preferred":
                    before = row_to_dict(claim)
                    claim.status = "preferred"
                    session.flush()
                    self._audit(
                        session,
                        action="preferred_claim_set",
                        entity_type="claim",
                        entity_id=claim.id,
                        before=before,
                        after=row_to_dict(claim),
                        actor=actor,
                    )
            elif claim.status == "preferred":
                before = row_to_dict(claim)
                claim.status = "approved"
                session.flush()
                self._audit(
                    session,
                    action="preferred_claim_demoted",
                    entity_type="claim",
                    entity_id=claim.id,
                    before=before,
                    after=row_to_dict(claim),
                    actor=actor,
                )
        return winner

    def preferred_claim(
        self, subject_id: str, subject_kind: str, claim_type: str
    ) -> Claim | None:
        """The claim the rule currently picks (read-only, no writes)."""
        with self.session() as session:
            return self._select_preferred(session, subject_id, subject_kind, claim_type)

    # -- persons / families (GEN-010) -------------------------------------

    def create_person(self, data: PersonCreate, *, actor: str | None = None) -> Person:
        """Create a person (identity only — no dates on this row)."""
        with self._write_tx() as session:
            person = Person(
                given_names=data.given_names,
                surname=data.surname,
                birth_surname=data.birth_surname,
                sex=data.sex,
                status=data.status,
                privacy_flag=data.privacy_flag,
                notes=data.notes,
            )
            session.add(person)
            session.flush()
            self._audit(
                session, action="create_person", entity_type="person",
                entity_id=person.id, after=row_to_dict(person), actor=actor,
            )
            self._mark_approved_change(session)
            return person

    def get_person(self, person_id: str) -> Person | None:
        with self.session() as session:
            return session.get(Person, person_id)

    def list_persons(self) -> list[Person]:
        with self.session() as session:
            return list(session.scalars(select(Person).order_by(Person.id)).all())

    def update_person(
        self,
        person_id: str,
        *,
        given_names: str | None = None,
        surname: str | None = None,
        birth_surname: str | None = None,
        sex: str | None = None,
        status: str | None = None,
        privacy_flag: bool | None = None,
        notes: str | None = None,
        actor: str | None = None,
    ) -> Person | None:
        """Update identity fields. Dates cannot be set here — use claims."""
        with self._write_tx() as session:
            person = session.get(Person, person_id)
            if person is None:
                return None
            before = row_to_dict(person)
            if given_names is not None:
                person.given_names = given_names
            if surname is not None:
                person.surname = surname
            if birth_surname is not None:
                person.birth_surname = birth_surname
            if sex is not None:
                person.sex = sex
            if status is not None:
                person.status = status
            if privacy_flag is not None:
                person.privacy_flag = privacy_flag
            if notes is not None:
                person.notes = notes
            session.flush()
            self._audit(
                session, action="update_person", entity_type="person",
                entity_id=person.id, before=before, after=row_to_dict(person),
                actor=actor,
            )
            self._mark_approved_change(session)
            return person

    def delete_person(self, person_id: str, *, actor: str | None = None) -> bool:
        """Delete a person with no claims and no family memberships.

        Refuses when claims or memberships exist — history is not
        silently destroyed; delete those first, explicitly.
        """
        with self._write_tx() as session:
            person = session.get(Person, person_id)
            if person is None:
                return False
            has_claims = session.scalars(
                select(Claim.id).where(
                    Claim.subject_id == person_id, Claim.subject_kind == "person"
                ).limit(1)
            ).first() is not None
            has_memberships = session.scalars(
                select(PersonFamily.person_id).where(
                    PersonFamily.person_id == person_id
                ).limit(1)
            ).first() is not None
            if has_claims or has_memberships:
                raise ValueError(
                    f"cannot delete person {person_id}: "
                    "claims or family memberships still reference it"
                )
            before = row_to_dict(person)
            session.delete(person)
            self._audit(
                session, action="delete_person", entity_type="person",
                entity_id=person_id, before=before, after={}, actor=actor,
            )
            self._mark_approved_change(session)
            return True

    def add_external_id(
        self, person_id: str, data: ExternalIdCreate, *, actor: str | None = None
    ) -> ExternalId:
        """Record an external identifier (never a primary key)."""
        with self._write_tx() as session:
            if session.get(Person, person_id) is None:
                raise ValueError(f"no such person: {person_id}")
            row = ExternalId(
                person_id=person_id,
                provider=data.provider,
                external_id=data.external_id,
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_external_id", entity_type="external_id",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            self._mark_approved_change(session)
            return row

    def list_external_ids(self, person_id: str) -> list[ExternalId]:
        with self.session() as session:
            return list(
                session.scalars(
                    select(ExternalId).where(ExternalId.person_id == person_id)
                ).all()
            )

    def find_person_by_external_id(
        self, provider: str, external_id: str
    ) -> Person | None:
        """The person carrying this external id, if any (GEN-021 dedup)."""
        with self.session() as session:
            row = session.scalars(
                select(ExternalId).where(
                    ExternalId.provider == provider,
                    ExternalId.external_id == external_id,
                )
            ).first()
            if row is None:
                return None
            return session.get(Person, row.person_id)

    def delete_external_id(self, external_id: str, *, actor: str | None = None) -> bool:
        """Delete one external-id row (undo support)."""
        with self._write_tx() as session:
            row = session.get(ExternalId, external_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_external_id", entity_type="external_id",
                entity_id=external_id, before=before, after={}, actor=actor,
            )
            return True

    def create_family(self, data: FamilyCreate, *, actor: str | None = None) -> Family:
        with self._write_tx() as session:
            family = Family(type=data.type, notes=data.notes)
            session.add(family)
            session.flush()
            self._audit(
                session, action="create_family", entity_type="family",
                entity_id=family.id, after=row_to_dict(family), actor=actor,
            )
            self._mark_approved_change(session)
            return family

    def get_family(self, family_id: str) -> Family | None:
        with self.session() as session:
            return session.get(Family, family_id)

    def list_families(self) -> list[Family]:
        with self.session() as session:
            return list(session.scalars(select(Family).order_by(Family.id)).all())

    def delete_family(self, family_id: str, *, actor: str | None = None) -> bool:
        """Delete a family with no memberships left (undo support).

        Refuses when memberships still reference it — delete those
        first, explicitly, like ``delete_person``.
        """
        with self._write_tx() as session:
            family = session.get(Family, family_id)
            if family is None:
                return False
            has_members = session.scalars(
                select(PersonFamily.person_id).where(
                    PersonFamily.family_id == family_id
                ).limit(1)
            ).first() is not None
            if has_members:
                raise ValueError(
                    f"cannot delete family {family_id}: "
                    "person memberships still reference it"
                )
            before = row_to_dict(family)
            session.delete(family)
            self._audit(
                session, action="delete_family", entity_type="family",
                entity_id=family_id, before=before, after={}, actor=actor,
            )
            return True

    def delete_person_family(
        self, person_id: str, family_id: str, role: str, *, actor: str | None = None
    ) -> bool:
        """Delete one family membership (undo support)."""
        with self._write_tx() as session:
            row = session.get(PersonFamily, (person_id, family_id, role))
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_person_family",
                entity_type="person_family",
                entity_id=f"{person_id}/{family_id}/{role}",
                before=before, after={}, actor=actor,
            )
            return True

    def add_person_to_family(
        self, data: PersonFamilyCreate, *, actor: str | None = None
    ) -> PersonFamily:
        with self._write_tx() as session:
            if session.get(Person, data.person_id) is None:
                raise ValueError(f"no such person: {data.person_id}")
            if session.get(Family, data.family_id) is None:
                raise ValueError(f"no such family: {data.family_id}")
            row = PersonFamily(
                person_id=data.person_id, family_id=data.family_id, role=data.role
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_person_to_family", entity_type="person_family",
                entity_id=f"{data.person_id}/{data.family_id}/{data.role}",
                after=row_to_dict(row), actor=actor,
            )
            self._mark_approved_change(session)
            return row

    def list_family_members(self, family_id: str) -> list[PersonFamily]:
        with self.session() as session:
            return list(
                session.scalars(
                    select(PersonFamily).where(PersonFamily.family_id == family_id)
                ).all()
            )

    def list_person_families(self, person_id: str) -> list[PersonFamily]:
        with self.session() as session:
            return list(
                session.scalars(
                    select(PersonFamily).where(PersonFamily.person_id == person_id)
                ).all()
            )

    # -- name variants (GEN-012) -------------------------------------------

    def add_name_variant(
        self, person_id: str, data: NameVariantCreate, *, actor: str | None = None
    ) -> NameVariant:
        with self._write_tx() as session:
            if session.get(Person, person_id) is None:
                raise ValueError(f"no such person: {person_id}")
            row = NameVariant(
                person_id=person_id,
                variant_type=data.variant_type,
                value_raw=data.value_raw,
                value_norm=normalise_name(data.value_raw),
                notes=data.notes,
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_name_variant", entity_type="name_variant",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            self._mark_approved_change(session)
            return row

    def list_name_variants(self, person_id: str) -> list[NameVariant]:
        with self.session() as session:
            return list(
                session.scalars(
                    select(NameVariant).where(NameVariant.person_id == person_id)
                ).all()
            )

    def list_all_name_variants(self) -> list[NameVariant]:
        """Every name variant (privacy name-form matching, GEN-131)."""
        with self.session() as session:
            return list(session.scalars(select(NameVariant)).all())

    def delete_name_variant(
        self, variant_id: str, *, actor: str | None = None
    ) -> bool:
        """Delete one name variant (undo support)."""
        with self._write_tx() as session:
            row = session.get(NameVariant, variant_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_name_variant", entity_type="name_variant",
                entity_id=variant_id, before=before, after={}, actor=actor,
            )
            return True

    # -- claims (GEN-011) ---------------------------------------------------

    def add_claim(
        self,
        data: ClaimCreate,
        *,
        actor: str | None = None,
        allow_unparsed_date: bool = False,
    ) -> Claim:
        """Add one fact as its own row. Conflicting facts coexist.

        A claim created with status ``preferred`` is stored as
        ``approved`` and promoted only if it wins the selector.

        ``allow_unparsed_date`` (GEDCOM import only): keep an
        unparseable date verbatim in ``date_raw`` with an empty
        ``date_norm`` instead of raising. The date is never guessed.
        """
        try:
            value_norm, date_norm, qualifier, place_norm = self._claim_norms(data)
        except DateParseError:
            if not allow_unparsed_date:
                raise
            value_norm = (
                normalise_name(data.value_raw)
                if data.claim_type == "name"
                else data.value_raw.strip()
            )
            date_norm, qualifier = "", "exact"
            place_norm = (
                normalise_place(data.place_raw) if data.place_raw.strip() else ""
            )
        status = "approved" if data.status == "preferred" else data.status
        with self._write_tx() as session:
            claim = Claim(
                subject_id=data.subject_id,
                subject_kind=data.subject_kind,
                claim_type=data.claim_type,
                value_raw=data.value_raw,
                value_norm=value_norm,
                date_raw=data.date_raw,
                date_norm=date_norm,
                date_qualifier=qualifier,
                place_raw=data.place_raw,
                place_norm=place_norm,
                status=status,
                confidence=data.confidence,
            )
            session.add(claim)
            session.flush()
            self._audit(
                session, action="add_claim", entity_type="claim",
                entity_id=claim.id, after=row_to_dict(claim), actor=actor,
            )
            if status == "approved":
                self._mark_approved_change(session)
                self._apply_preferred(
                    session, claim.subject_id, claim.subject_kind,
                    claim.claim_type, actor=actor,
                )
            return claim

    def get_claim(self, claim_id: str) -> Claim | None:
        with self.session() as session:
            return session.get(Claim, claim_id)

    def list_claims(
        self,
        *,
        subject_id: str | None = None,
        subject_kind: str | None = None,
        claim_type: str | None = None,
        status: str | None = None,
    ) -> list[Claim]:
        with self.session() as session:
            query = select(Claim)
            if subject_id is not None:
                query = query.where(Claim.subject_id == subject_id)
            if subject_kind is not None:
                query = query.where(Claim.subject_kind == subject_kind)
            if claim_type is not None:
                query = query.where(Claim.claim_type == claim_type)
            if status is not None:
                query = query.where(Claim.status == status)
            return list(session.scalars(query.order_by(Claim.created_at)).all())

    def update_claim(
        self,
        claim_id: str,
        *,
        value_raw: str | None = None,
        date_raw: str | None = None,
        place_raw: str | None = None,
        confidence: int | None = None,
        actor: str | None = None,
    ) -> Claim | None:
        """Edit a claim's content (norms are recomputed, raw kept)."""
        with self._write_tx() as session:
            claim = session.get(Claim, claim_id)
            if claim is None:
                return None
            before = row_to_dict(claim)
            if value_raw is not None:
                claim.value_raw = value_raw
                claim.value_norm = (
                    normalise_name(value_raw)
                    if claim.claim_type == "name"
                    else value_raw.strip()
                )
            if date_raw is not None:
                claim.date_raw = date_raw
                if date_raw.strip():
                    parsed = parse_date(date_raw)
                    claim.date_norm = parsed.norm
                    claim.date_qualifier = parsed.qualifier
                else:
                    claim.date_norm = ""
                    claim.date_qualifier = "exact"
            if place_raw is not None:
                claim.place_raw = place_raw
                claim.place_norm = (
                    normalise_place(place_raw) if place_raw.strip() else ""
                )
            if confidence is not None:
                if not 0 <= confidence <= 100:
                    raise ValueError("confidence must be 0–100")
                claim.confidence = confidence
            session.flush()
            self._audit(
                session, action="update_claim", entity_type="claim",
                entity_id=claim.id, before=before, after=row_to_dict(claim),
                actor=actor,
            )
            if claim.status in ("approved", "preferred"):
                self._mark_approved_change(session)
                self._apply_preferred(
                    session, claim.subject_id, claim.subject_kind,
                    claim.claim_type, actor=actor,
                )
            return claim

    def delete_claim(self, claim_id: str, *, actor: str | None = None) -> bool:
        """Hard-delete a claim. The audit row keeps the before-JSON."""
        with self._write_tx() as session:
            claim = session.get(Claim, claim_id)
            if claim is None:
                return False
            was_preferred = claim.status == "preferred"
            subject = (claim.subject_id, claim.subject_kind, claim.claim_type)
            before = row_to_dict(claim)
            session.delete(claim)
            self._audit(
                session, action="delete_claim", entity_type="claim",
                entity_id=claim_id, before=before, after={}, actor=actor,
            )
            if was_preferred:
                self._apply_preferred(session, *subject, actor=actor)
            return True

    def approve_claim(self, claim_id: str, *, actor: str | None = None) -> Claim | None:
        """Approve a claim; the preferred selector runs for its group."""
        with self._write_tx() as session:
            claim = session.get(Claim, claim_id)
            if claim is None:
                return None
            before = row_to_dict(claim)
            claim.status = "approved"
            session.flush()
            self._audit(
                session, action="approve_claim", entity_type="claim",
                entity_id=claim.id, before=before, after=row_to_dict(claim),
                actor=actor,
            )
            self._mark_approved_change(session)
            self._apply_preferred(
                session, claim.subject_id, claim.subject_kind,
                claim.claim_type, actor=actor,
            )
            return claim

    def reject_claim(
        self, claim_id: str, *, actor: str | None = None
    ) -> Claim | None:
        """Reject a claim; if it was preferred, the next best is promoted."""
        with self._write_tx() as session:
            claim = session.get(Claim, claim_id)
            if claim is None:
                return None
            was_preferred = claim.status == "preferred"
            before = row_to_dict(claim)
            claim.status = "rejected"
            session.flush()
            self._audit(
                session, action="reject_claim", entity_type="claim",
                entity_id=claim.id, before=before, after=row_to_dict(claim),
                actor=actor,
            )
            if was_preferred:
                self._apply_preferred(
                    session, claim.subject_id, claim.subject_kind,
                    claim.claim_type, actor=actor,
                )
            return claim

    # -- events (GEN-011) ----------------------------------------------------

    def delete_event(self, event_id: str, *, actor: str | None = None) -> bool:
        """Delete one event row (undo support)."""
        with self._write_tx() as session:
            row = session.get(Event, event_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_event", entity_type="event",
                entity_id=event_id, before=before, after={}, actor=actor,
            )
            return True

    def create_event(self, data: EventCreate, *, actor: str | None = None) -> Event:
        """Create an event row (a claim subject; see SPEC §8)."""
        with self._write_tx() as session:
            date_norm = ""
            if data.date_raw.strip():
                date_norm = parse_date(data.date_raw).norm
            event = Event(
                person_id=data.person_id,
                family_id=data.family_id,
                type=data.type,
                date_raw=data.date_raw,
                date_norm=date_norm,
                place_raw=data.place_raw,
                place_norm=(
                    normalise_place(data.place_raw)
                    if data.place_raw.strip()
                    else ""
                ),
                notes=data.notes,
            )
            session.add(event)
            session.flush()
            self._audit(
                session, action="create_event", entity_type="event",
                entity_id=event.id, after=row_to_dict(event), actor=actor,
            )
            self._mark_approved_change(session)
            return event

    # -- sources, citations, evidence (GEN-013) -------------------------------

    def add_source(self, data: SourceCreate, *, actor: str | None = None) -> Source:
        with self._write_tx() as session:
            source = Source(
                title=data.title,
                type=data.type,
                repository=data.repository,
                url_or_path=data.url_or_path,
                external_id=data.external_id,
                notes=data.notes,
            )
            session.add(source)
            session.flush()
            self._audit(
                session, action="add_source", entity_type="source",
                entity_id=source.id, after=row_to_dict(source), actor=actor,
            )
            self._mark_approved_change(session)
            return source

    def get_source(self, source_id: str) -> Source | None:
        with self.session() as session:
            return session.get(Source, source_id)

    def delete_source(self, source_id: str, *, actor: str | None = None) -> bool:
        """Delete a source with no citations left (undo support)."""
        with self._write_tx() as session:
            row = session.get(Source, source_id)
            if row is None:
                return False
            has_citations = session.scalars(
                select(Citation.id).where(Citation.source_id == source_id).limit(1)
            ).first() is not None
            if has_citations:
                raise ValueError(
                    f"cannot delete source {source_id}: "
                    "citations still reference it"
                )
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_source", entity_type="source",
                entity_id=source_id, before=before, after={}, actor=actor,
            )
            return True

    def list_sources(self) -> list[Source]:
        with self.session() as session:
            return list(session.scalars(select(Source).order_by(Source.id)).all())

    def add_evidence(
        self,
        source_id: str,
        src_path: str | Path,
        data: EvidenceCreate | None = None,
        *,
        actor: str | None = None,
    ) -> Evidence:
        """Copy a file into the vault (original never modified)."""
        with self._write_tx() as session:
            if session.get(Source, source_id) is None:
                raise ValueError(f"no such source: {source_id}")
            row = vault_module.add_evidence_file(
                session,
                source_id=source_id,
                src_path=src_path,
                evidence_dir=self.evidence_dir,
                extracted_text=(data.extracted_text if data else ""),
            )
            session.flush()
            self._audit(
                session, action="add_evidence", entity_type="evidence",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            self._mark_approved_change(session)
            return row

    def get_evidence(self, evidence_id: str) -> Evidence | None:
        with self.session() as session:
            return session.get(Evidence, evidence_id)

    def delete_evidence_row(
        self, evidence_id: str, *, actor: str | None = None
    ) -> bool:
        """Delete an evidence *row* (undo support).

        The vault file itself stays on disk: it is content-addressed
        and may be shared by another row, so undo never deletes bytes
        that another record might still reference.
        """
        with self._write_tx() as session:
            row = session.get(Evidence, evidence_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_evidence", entity_type="evidence",
                entity_id=evidence_id, before=before, after={}, actor=actor,
            )
            return True

    def add_transcription(
        self,
        evidence_id: str,
        *,
        text: str,
        normalised_text: str,
        method: str,
        actor: str | None = None,
    ) -> Transcription:
        """Record a transcription of an evidence file (GEN-024)."""
        with self._write_tx() as session:
            if session.get(Evidence, evidence_id) is None:
                raise ValueError(f"no such evidence: {evidence_id}")
            row = Transcription(
                evidence_id=evidence_id,
                text=text,
                normalised_text=normalised_text,
                method=method,
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_transcription", entity_type="transcription",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            return row

    def list_transcriptions(
        self, evidence_id: str | None = None
    ) -> list[Transcription]:
        with self.session() as session:
            query = select(Transcription)
            if evidence_id is not None:
                query = query.where(Transcription.evidence_id == evidence_id)
            return list(session.scalars(query.order_by(Transcription.id)).all())

    def delete_transcription(
        self, transcription_id: str, *, actor: str | None = None
    ) -> bool:
        """Delete one transcription row (undo support)."""
        with self._write_tx() as session:
            row = session.get(Transcription, transcription_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_transcription",
                entity_type="transcription",
                entity_id=transcription_id, before=before, after={}, actor=actor,
            )
            return True

    def list_evidence(self, source_id: str | None = None) -> list[Evidence]:
        with self.session() as session:
            query = select(Evidence)
            if source_id is not None:
                query = query.where(Evidence.source_id == source_id)
            return list(session.scalars(query.order_by(Evidence.id)).all())

    def verify_evidence(self, evidence_id: str) -> bool:
        """True when the stored file still matches its recorded hash."""
        row = self.get_evidence(evidence_id)
        if row is None:
            raise ValueError(f"no such evidence: {evidence_id}")
        return vault_module.verify_evidence_file(row, self.evidence_dir)

    def read_evidence(self, evidence_id: str) -> bytes:
        """Read a stored evidence file (hash verified; see vault)."""
        row = self.get_evidence(evidence_id)
        if row is None:
            raise ValueError(f"no such evidence: {evidence_id}")
        return vault_module.read_evidence_bytes(row, self.evidence_dir)

    def add_citation(
        self, data: CitationCreate, *, actor: str | None = None
    ) -> Citation:
        """Link a fact → source → evidence (GEN-013, FR-E2)."""
        with self._write_tx() as session:
            if session.get(Claim, data.claim_id) is None:
                raise ValueError(f"no such claim: {data.claim_id}")
            if session.get(Source, data.source_id) is None:
                raise ValueError(f"no such source: {data.source_id}")
            if data.evidence_id is not None and session.get(
                Evidence, data.evidence_id
            ) is None:
                raise ValueError(f"no such evidence: {data.evidence_id}")
            row = Citation(
                claim_id=data.claim_id,
                source_id=data.source_id,
                evidence_id=data.evidence_id,
                page=data.page,
                quote=data.quote,
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_citation", entity_type="citation",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            self._mark_approved_change(session)
            return row

    def list_citations(
        self,
        *,
        claim_id: str | None = None,
        source_id: str | None = None,
    ) -> list[Citation]:
        with self.session() as session:
            query = select(Citation)
            if claim_id is not None:
                query = query.where(Citation.claim_id == claim_id)
            if source_id is not None:
                query = query.where(Citation.source_id == source_id)
            return list(session.scalars(query.order_by(Citation.id)).all())

    def delete_citation(
        self, citation_id: str, *, actor: str | None = None
    ) -> bool:
        """Delete one citation (undo support)."""
        with self._write_tx() as session:
            row = session.get(Citation, citation_id)
            if row is None:
                return False
            before = row_to_dict(row)
            session.delete(row)
            self._audit(
                session, action="delete_citation", entity_type="citation",
                entity_id=citation_id, before=before, after={}, actor=actor,
            )
            return True

    # -- provenance (GEN-014) ---------------------------------------------------

    def create_research_task(
        self, data: ResearchTaskCreate, *, actor: str | None = None
    ) -> ResearchTask:
        with self._write_tx() as session:
            task = ResearchTask(
                type=data.type,
                person_id=data.person_id,
                priority=data.priority,
                due_note=data.due_note,
            )
            session.add(task)
            session.flush()
            self._audit(
                session, action="create_research_task",
                entity_type="research_task", entity_id=task.id,
                after=row_to_dict(task), actor=actor,
            )
            return task

    def set_task_status(
        self,
        task_id: str,
        status: str,
        *,
        actor: str | None = None,
        reason: str | None = None,
        next_retry_at: datetime | None = None,
    ) -> ResearchTask | None:
        """Set a task's status, recording why (GEN-173).

        Parking/blocking records ``status_reason`` (when given),
        ``status_since`` (now) and ``next_retry_at`` so
        ``genealogy queue --parked/--blocked`` can explain the
        task without parsing due notes. Moving to any other
        status clears all three.
        """
        with self._write_tx() as session:
            task = session.get(ResearchTask, task_id)
            if task is None:
                return None
            before = row_to_dict(task)
            task.status = status
            if status in ("parked", "blocked"):
                if reason is not None:
                    task.status_reason = reason
                task.status_since = datetime.now(UTC)
                task.next_retry_at = next_retry_at
            else:
                task.status_reason = ""
                task.status_since = None
                task.next_retry_at = None
            session.flush()
            self._audit(
                session, action="set_task_status", entity_type="research_task",
                entity_id=task.id, before=before, after=row_to_dict(task),
                actor=actor,
            )
            return task

    def list_research_tasks(self, *, status: str | None = None) -> list[ResearchTask]:
        with self.session() as session:
            query = select(ResearchTask)
            if status is not None:
                query = query.where(ResearchTask.status == status)
            return list(
                session.scalars(query.order_by(ResearchTask.priority.desc())).all()
            )

    def update_research_task(
        self,
        task_id: str,
        *,
        priority: int | None = None,
        due_note: str | None = None,
        attempts: int | None = None,
        actor: str | None = None,
    ) -> ResearchTask | None:
        """Edit a task's priority / note / attempt count (GEN-040/050)."""
        with self._write_tx() as session:
            task = session.get(ResearchTask, task_id)
            if task is None:
                return None
            before = row_to_dict(task)
            if priority is not None:
                task.priority = priority
            if due_note is not None:
                task.due_note = due_note
            if attempts is not None:
                task.attempts = attempts
            session.flush()
            self._audit(
                session, action="update_research_task",
                entity_type="research_task", entity_id=task.id,
                before=before, after=row_to_dict(task), actor=actor,
            )
            return task

    # -- duplicate decisions (GEN-073) -----------------------------------------

    @staticmethod
    def _decision_pair(
        person_a_id: str, person_b_id: str
    ) -> tuple[str, str]:
        """Canonical order for a pair, so (A, B) == (B, A)."""
        if person_a_id == person_b_id:
            raise ValueError("a duplicate decision needs two different persons")
        ordered = sorted((person_a_id, person_b_id))
        return (ordered[0], ordered[1])

    def record_duplicate_decision(
        self,
        person_a_id: str,
        person_b_id: str,
        decision: str,
        reason: str,
        *,
        decided_by: str = "",
        actor: str | None = None,
    ) -> DuplicateDecision:
        """Record a human decision about a candidate pair (GEN-073).

        ``decision`` is ``keep_separate`` in v1. Re-deciding the
        same pair updates the stored reason instead of adding a
        second row. Audit-logged.
        """
        first, second = self._decision_pair(person_a_id, person_b_id)
        if decision != "keep_separate":
            raise ValueError(f"unknown duplicate decision: {decision!r}")
        with self._write_tx() as session:
            existing = session.scalars(
                select(DuplicateDecision).where(
                    DuplicateDecision.person_a_id == first,
                    DuplicateDecision.person_b_id == second,
                )
            ).first()
            if existing is not None:
                before = row_to_dict(existing)
                existing.decision = decision
                existing.reason = reason
                existing.decided_by = decided_by
                session.flush()
                self._audit(
                    session, action="update_duplicate_decision",
                    entity_type="duplicate_decision", entity_id=existing.id,
                    before=before, after=row_to_dict(existing), actor=actor,
                )
                return existing
            row = DuplicateDecision(
                person_a_id=first,
                person_b_id=second,
                decision=decision,
                reason=reason,
                decided_by=decided_by,
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_duplicate_decision",
                entity_type="duplicate_decision", entity_id=row.id,
                after=row_to_dict(row), actor=actor,
            )
            return row

    def get_duplicate_decision(
        self, person_a_id: str, person_b_id: str
    ) -> DuplicateDecision | None:
        """The recorded decision for a pair, either order, or None."""
        if person_a_id == person_b_id:
            return None
        first, second = sorted((person_a_id, person_b_id))
        with self.session() as session:
            return session.scalars(
                select(DuplicateDecision).where(
                    DuplicateDecision.person_a_id == first,
                    DuplicateDecision.person_b_id == second,
                )
            ).first()

    def list_duplicate_decisions(self) -> list[DuplicateDecision]:
        """All recorded duplicate decisions, oldest first."""
        with self.session() as session:
            return list(
                session.scalars(
                    select(DuplicateDecision).order_by(
                        DuplicateDecision.created_at
                    )
                ).all()
            )

    def lookup_search_cache(
        self, query: str, adapter: str, day: str
    ) -> str | None:
        """Cached adapter response JSON for a key, or None (GEN-049)."""
        from genealogy_agent.tree.models import SearchCache

        with self.session() as session:
            row = session.scalars(
                select(SearchCache).where(
                    SearchCache.query == query,
                    SearchCache.adapter == adapter,
                    SearchCache.date == day,
                )
            ).first()
            return row.response_json if row is not None else None

    def lookup_search_cache_since(
        self, query: str, adapter: str, earliest_day: str
    ) -> str | None:
        """Most recent cached response on/after ``earliest_day`` (GEN-132).

        Backs the per-provider cache TTL: a remote provider's answer
        from earlier this week is reused instead of spending quota
        re-asking the identical question.
        """
        from genealogy_agent.tree.models import SearchCache

        with self.session() as session:
            row = session.scalars(
                select(SearchCache)
                .where(
                    SearchCache.query == query,
                    SearchCache.adapter == adapter,
                    SearchCache.date >= earliest_day,
                )
                .order_by(SearchCache.date.desc())
            ).first()
            return row.response_json if row is not None else None

    def record_search_cache(
        self, query: str, adapter: str, day: str, response_json: str
    ) -> None:
        """Insert or replace one cached adapter response (GEN-049)."""
        from genealogy_agent.tree.models import SearchCache

        with self._write_tx() as session:
            row = session.scalars(
                select(SearchCache).where(
                    SearchCache.query == query,
                    SearchCache.adapter == adapter,
                    SearchCache.date == day,
                )
            ).first()
            if row is not None:
                row.response_json = response_json
            else:
                session.add(
                    SearchCache(
                        query=query, adapter=adapter, date=day,
                        response_json=response_json,
                    )
                )

    def purge_search_cache_before(self, earliest_day: str) -> int:
        """Delete cache rows older than a day (GEN-131 retention)."""
        from sqlalchemy import delete

        from genealogy_agent.tree.models import SearchCache

        with self._write_tx() as session:
            result = session.execute(
                delete(SearchCache).where(SearchCache.date < earliest_day)
            )
            return int(getattr(result, "rowcount", 0) or 0)

    def list_hypotheses(self, task_id: str) -> list[Hypothesis]:
        """Hypotheses of one task, oldest first (GEN-041)."""
        with self.session() as session:
            return list(
                session.scalars(
                    select(Hypothesis)
                    .where(Hypothesis.task_id == task_id)
                    .order_by(Hypothesis.created_at)
                ).all()
            )

    def list_findings(self, hypothesis_id: str) -> list[Finding]:
        """Findings for one hypothesis, oldest first."""
        with self.session() as session:
            return list(
                session.scalars(
                    select(Finding)
                    .where(Finding.hypothesis_id == hypothesis_id)
                    .order_by(Finding.created_at)
                ).all()
            )

    def bump_hypothesis_attempts(
        self, hypothesis_id: str, *, actor: str | None = None
    ) -> Hypothesis | None:
        """Count one search round against a hypothesis (GEN-050)."""
        with self._write_tx() as session:
            row = session.get(Hypothesis, hypothesis_id)
            if row is None:
                return None
            before = row_to_dict(row)
            row.attempts += 1
            session.flush()
            self._audit(
                session, action="bump_hypothesis_attempts",
                entity_type="hypothesis", entity_id=row.id,
                before=before, after=row_to_dict(row), actor=actor,
            )
            return row

    def add_hypothesis(
        self, data: HypothesisCreate, *, actor: str | None = None
    ) -> Hypothesis:
        with self._write_tx() as session:
            if session.get(ResearchTask, data.task_id) is None:
                raise ValueError(f"no such task: {data.task_id}")
            row = Hypothesis(task_id=data.task_id, statement=data.statement)
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_hypothesis", entity_type="hypothesis",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            return row

    def set_hypothesis_status(
        self, hypothesis_id: str, status: str, *, actor: str | None = None
    ) -> Hypothesis | None:
        with self._write_tx() as session:
            row = session.get(Hypothesis, hypothesis_id)
            if row is None:
                return None
            before = row_to_dict(row)
            row.status = status
            session.flush()
            self._audit(
                session, action="set_hypothesis_status", entity_type="hypothesis",
                entity_id=row.id, before=before, after=row_to_dict(row),
                actor=actor,
            )
            return row

    def add_finding(
        self, data: FindingCreate, *, actor: str | None = None
    ) -> Finding:
        with self._write_tx() as session:
            if session.get(Hypothesis, data.hypothesis_id) is None:
                raise ValueError(f"no such hypothesis: {data.hypothesis_id}")
            row = Finding(
                hypothesis_id=data.hypothesis_id,
                evidence_id=data.evidence_id,
                confidence=data.confidence,
                outcome=data.outcome,
                summary=data.summary,
                score_breakdown_json=json.dumps(data.score_breakdown, sort_keys=True),
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_finding", entity_type="finding",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            return row

    def update_finding_outcome(
        self, finding_id: str, outcome: str, *, actor: str | None = None
    ) -> Finding | None:
        """Change a finding's outcome (GEN-032: conflict forces Propose)."""
        with self._write_tx() as session:
            row = session.get(Finding, finding_id)
            if row is None:
                return None
            before = row_to_dict(row)
            row.outcome = outcome
            session.flush()
            self._audit(
                session, action="update_finding_outcome", entity_type="finding",
                entity_id=row.id, before=before, after=row_to_dict(row),
                actor=actor,
            )
            return row

    def add_proposal(
        self, data: ProposalCreate, *, actor: str | None = None
    ) -> Proposal:
        with self._write_tx() as session:
            if data.finding_id is not None and session.get(
                Finding, data.finding_id
            ) is None:
                raise ValueError(f"no such finding: {data.finding_id}")
            row = Proposal(
                finding_id=data.finding_id,
                change_json=json.dumps(data.change, sort_keys=True),
            )
            session.add(row)
            session.flush()
            self._audit(
                session, action="add_proposal", entity_type="proposal",
                entity_id=row.id, after=row_to_dict(row), actor=actor,
            )
            return row

    def review_proposal(
        self,
        proposal_id: str,
        status: str,
        *,
        reviewed_by: str = "",
        review_note: str = "",
        actor: str | None = None,
    ) -> Proposal | None:
        """Record a human review decision (approve/reject/defer)."""
        with self._write_tx() as session:
            row = session.get(Proposal, proposal_id)
            if row is None:
                return None
            before = row_to_dict(row)
            row.status = status
            row.reviewed_by = reviewed_by
            row.review_note = review_note
            row.reviewed_at = datetime.now(UTC)
            session.flush()
            self._audit(
                session, action="review_proposal", entity_type="proposal",
                entity_id=row.id, before=before, after=row_to_dict(row),
                actor=actor,
            )
            return row

    def list_proposals(self, *, status: str | None = None) -> list[Proposal]:
        with self.session() as session:
            query = select(Proposal)
            if status is not None:
                query = query.where(Proposal.status == status)
            return list(session.scalars(query.order_by(Proposal.created_at)).all())

    def start_run(self, data: RunCreate | None = None) -> Run:
        """Open a run row (GEN-014). The caller finishes it later."""
        with self._write_tx() as session:
            row = Run(run_id=(data.run_id if data else "") or self.run_id)
            session.add(row)
            session.flush()
            return row

    def finish_run(
        self,
        run_id: str,
        *,
        tasks_attempted: int = 0,
        findings_count: int = 0,
        errors: int = 0,
        report_path: str = "",
    ) -> Run | None:
        with self._write_tx() as session:
            row = session.scalars(
                select(Run).where(Run.run_id == run_id)
            ).first()
            if row is None:
                return None
            row.ended_at = datetime.now(UTC)
            row.tasks_attempted = tasks_attempted
            row.findings_count = findings_count
            row.errors = errors
            row.report_path = report_path
            session.flush()
            return row

    def list_runs(self) -> list[Run]:
        with self.session() as session:
            return list(
                session.scalars(select(Run).order_by(Run.started_at)).all()
            )

    def list_audit(
        self,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list[AuditLog]:
        """Audit rows, newest first (GEN-014)."""
        with self.session() as session:
            query = select(AuditLog)
            if entity_type is not None:
                query = query.where(AuditLog.entity_type == entity_type)
            if entity_id is not None:
                query = query.where(AuditLog.entity_id == entity_id)
            query = query.order_by(AuditLog.timestamp.desc()).limit(limit)
            return list(session.scalars(query).all())

    def list_audit_by_run(self, run_id: str, *, limit: int = 1000) -> list[AuditLog]:
        """Audit rows for one run, oldest first (GEN-021 undo support)."""
        with self.session() as session:
            query = (
                select(AuditLog)
                .where(AuditLog.run_id == run_id)
                .order_by(AuditLog.timestamp.asc())
                .limit(limit)
            )
            return list(session.scalars(query).all())

    def record_audit(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        actor: str | None = None,
    ) -> AuditLog:
        """Write one audit row outside a mutation (import manifests)."""
        with self._write_tx() as session:
            row = AuditLog(
                id=new_uuid(),
                run_id=self.run_id,
                actor=actor or self.actor,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                before_json=json.dumps(before or {}, default=str),
                after_json=json.dumps(after or {}, default=str),
            )
            session.add(row)
            session.flush()
            return row

    # -- provenance getters (GEN-111/112/113) ----------------------------------

    def get_proposal(self, proposal_id: str) -> Proposal | None:
        with self.session() as session:
            return session.get(Proposal, proposal_id)

    def get_finding(self, finding_id: str) -> Finding | None:
        with self.session() as session:
            return session.get(Finding, finding_id)

    def get_hypothesis(self, hypothesis_id: str) -> Hypothesis | None:
        with self.session() as session:
            return session.get(Hypothesis, hypothesis_id)

    def get_research_task(self, task_id: str) -> ResearchTask | None:
        with self.session() as session:
            return session.get(ResearchTask, task_id)

    def get_audit_entry(self, audit_id: str) -> AuditLog | None:
        with self.session() as session:
            return session.get(AuditLog, audit_id)

    def get_claim_for_person(self, claim_id: str) -> Claim | None:
        return self.get_claim(claim_id)

    # -- merge duplicates (GEN-112) -------------------------------------------

    def merge_persons(
        self, keep_id: str, remove_id: str, *, actor: str | None = None
    ) -> dict[str, Any]:
        """Merge ``remove_id`` into ``keep_id`` (GEN-112, `merge_duplicate`).

        Every claim, family membership, external id, and name variant
        of the removed person is re-pointed at the kept person; the
        removed person's name is kept as an ``aka`` variant so nothing
        is lost; then the removed person row is deleted. Preferred
        claims are re-selected for every affected (subject, type)
        group. The whole merge is one transaction and one audit row.

        The audit row's ``before`` also snapshots every touched row
        (GEN-073): the removed person's claims, memberships,
        external ids, and name variants, the memberships / external
        ids deleted on clash, and the id of the ``aka`` variant the
        merge created. That snapshot is what :meth:`undo_merge`
        restores — a merge is reversible from the audit log alone.
        """
        if keep_id == remove_id:
            raise ValueError("cannot merge a person into themselves")
        with self._write_tx() as session:
            keep = session.get(Person, keep_id)
            remove = session.get(Person, remove_id)
            if keep is None:
                raise ValueError(f"no such person: {keep_id}")
            if remove is None:
                raise ValueError(f"no such person: {remove_id}")
            before: dict[str, Any] = {
                "keep": row_to_dict(keep), "remove": row_to_dict(remove)
            }
            # Full-row snapshots for undo (GEN-073): re-pointed rows
            # are restored by id; clash-deleted rows are re-inserted.
            snap_claims: list[dict[str, Any]] = []
            snap_memberships: list[dict[str, Any]] = []
            snap_deleted_memberships: list[dict[str, Any]] = []
            snap_external_ids: list[dict[str, Any]] = []
            snap_deleted_external_ids: list[dict[str, Any]] = []
            snap_variants: list[dict[str, Any]] = []
            snap_events: list[dict[str, Any]] = []
            snap_tasks: list[dict[str, Any]] = []
            created_aka_variant_id: str | None = None
            moved: dict[str, list[str]] = {
                "claims": [], "memberships": [], "external_ids": [],
                "name_variants": [], "events": [], "research_tasks": [],
            }
            affected_types: set[str] = set()
            for claim in session.scalars(
                select(Claim).where(
                    Claim.subject_id == remove_id, Claim.subject_kind == "person"
                )
            ).all():
                snap_claims.append(row_to_dict(claim))
                claim.subject_id = keep_id
                moved["claims"].append(claim.id)
                affected_types.add(claim.claim_type)
            for membership in session.scalars(
                select(PersonFamily).where(PersonFamily.person_id == remove_id)
            ).all():
                clash = session.get(
                    PersonFamily, (keep_id, membership.family_id, membership.role)
                )
                if clash is not None:
                    snap_deleted_memberships.append(row_to_dict(membership))
                    session.delete(membership)
                else:
                    snap_memberships.append(row_to_dict(membership))
                    membership.person_id = keep_id
                    moved["memberships"].append(
                        f"{membership.family_id}/{membership.role}"
                    )
            for ext in session.scalars(
                select(ExternalId).where(ExternalId.person_id == remove_id)
            ).all():
                ext_clash = session.scalars(
                    select(ExternalId).where(
                        ExternalId.person_id == keep_id,
                        ExternalId.provider == ext.provider,
                        ExternalId.external_id == ext.external_id,
                    )
                ).first()
                if ext_clash is not None:
                    snap_deleted_external_ids.append(row_to_dict(ext))
                    session.delete(ext)
                else:
                    snap_external_ids.append(row_to_dict(ext))
                    ext.person_id = keep_id
                    moved["external_ids"].append(ext.id)
            for variant in session.scalars(
                select(NameVariant).where(NameVariant.person_id == remove_id)
            ).all():
                snap_variants.append(row_to_dict(variant))
                variant.person_id = keep_id
                moved["name_variants"].append(variant.id)
            # Events and research tasks also reference the person
            # by FK (GEN-156: foreign_keys=ON exposes this — a
            # merge used to leave them dangling). Re-point both.
            for event_row in session.scalars(
                select(Event).where(Event.person_id == remove_id)
            ).all():
                snap_events.append(row_to_dict(event_row))
                event_row.person_id = keep_id
                moved["events"].append(event_row.id)
            for task_row in session.scalars(
                select(ResearchTask).where(ResearchTask.person_id == remove_id)
            ).all():
                snap_tasks.append(row_to_dict(task_row))
                task_row.person_id = keep_id
                moved["research_tasks"].append(task_row.id)
            removed_name = (
                f"{remove.given_names} {remove.surname}".strip()
            )
            if removed_name:
                keep_names = {
                    normalise_name(
                        f"{keep.given_names} {keep.surname}".strip()
                    ),
                    *(normalise_name(v.value_raw) for v in keep.name_variants),
                }
                if normalise_name(removed_name) not in keep_names:
                    variant = NameVariant(
                        person_id=keep_id,
                        variant_type="aka",
                        value_raw=removed_name,
                        value_norm=normalise_name(removed_name),
                        notes=f"merged from person {remove_id}",
                    )
                    session.add(variant)
                    session.flush()
                    created_aka_variant_id = variant.id
                    moved["name_variants"].append(variant.id)
            session.delete(remove)
            session.flush()
            for claim_type in sorted(affected_types):
                self._apply_preferred(
                    session, keep_id, "person", claim_type, actor=actor
                )
            before["claims"] = snap_claims
            before["memberships"] = snap_memberships
            before["deleted_memberships"] = snap_deleted_memberships
            before["external_ids"] = snap_external_ids
            before["deleted_external_ids"] = snap_deleted_external_ids
            before["name_variants"] = snap_variants
            before["events"] = snap_events
            before["research_tasks"] = snap_tasks
            before["created_aka_variant_id"] = created_aka_variant_id
            self._audit(
                session, action="merge_persons", entity_type="person",
                entity_id=keep_id,
                before=before,
                after={"keep_person_id": keep_id, "removed_person_id": remove_id,
                       "moved": moved},
                actor=actor,
            )
            self._mark_approved_change(session)
            return {
                "keep_person_id": keep_id,
                "removed_person_id": remove_id,
                "moved": moved,
            }

    # -- revert from the audit log (GEN-113) ------------------------------------

    @staticmethod
    def _row_from_dict(model: type[Any], data: dict[str, Any]) -> Any:
        """Rebuild one ORM row from a ``row_to_dict`` snapshot.

        Datetime columns were serialised as ISO strings; parse them
        back. Only real columns are set — relationship keys are ignored.
        """
        values: dict[str, Any] = {}
        for column in model.__table__.columns:
            if column.name not in data:
                continue
            value = data[column.name]
            if value is not None and isinstance(column.type, SADateTime):
                value = datetime.fromisoformat(value)
            values[column.name] = value
        return model(**values)

    _REVERT_DELETE_ACTIONS: dict[str, Any] = {
        "add_claim": Claim,
        "add_citation": Citation,
        "add_source": Source,
        "add_evidence": Evidence,
        "add_transcription": Transcription,
        "add_name_variant": NameVariant,
        "add_external_id": ExternalId,
        "add_person_to_family": PersonFamily,
        "create_event": Event,
        "add_finding": Finding,
        "add_hypothesis": Hypothesis,
        "create_research_task": ResearchTask,
    }
    _REVERT_RESTORE_ACTIONS: dict[str, Any] = {
        "delete_claim": Claim,
        "delete_citation": Citation,
        "delete_source": Source,
        "delete_evidence": Evidence,
        "delete_transcription": Transcription,
        "delete_person": Person,
        "delete_name_variant": NameVariant,
        "delete_external_id": ExternalId,
        "delete_person_family": PersonFamily,
        "delete_family": Family,
        "delete_event": Event,
    }

    def revert_audit_entry(
        self, audit_id: str, *, actor: str | None = None
    ) -> dict[str, Any]:
        """Revert one audit-log entry (GEN-113, FR-T7).

        The entry's before/after JSON is the whole input: a creation
        is undone by deleting the created row, a deletion by restoring
        the before snapshot, and an update by restoring the before
        values. A merge (``merge_persons``) is undone from the
        full-row snapshot its audit row carries (GEN-073). Preferred
        claims are re-selected afterwards. The revert itself is
        audit-logged (``action=revert_audit_entry``). Actions that
        are not single-row changes (imports, backups) raise
        ValueError — they have their own undo paths.
        """
        entry = self.get_audit_entry(audit_id)
        if entry is None:
            raise ValueError(f"no such audit entry: {audit_id}")
        action = entry.action
        if action == "revert_audit_entry":
            raise ValueError("a revert cannot itself be reverted")
        if action in ("gedcom_import", "gedcom_import_undone",
                      "backup", "export", "seed"):
            raise ValueError(
                f"audit action {action!r} cannot be reverted this way"
            )
        before = json.loads(entry.before_json)
        after = json.loads(entry.after_json)
        with self._write_tx() as session:
            if action == "merge_persons":
                result = self._apply_merge_revert(session, entry, before, after)
            else:
                result = self._apply_revert(session, action, entry, before, after)
            self._audit(
                session, action="revert_audit_entry", entity_type="audit_log",
                entity_id=audit_id,
                before={"action": action, "entity_type": entry.entity_type,
                        "entity_id": entry.entity_id,
                        "before": before, "after": after},
                after={"reverted": True, "result": result},
                actor=actor,
            )
            return {"audit_id": audit_id, "action": action, **result}

    def undo_merge(
        self, audit_id: str, *, actor: str | None = None
    ) -> dict[str, Any]:
        """Undo a merge, restoring the pre-merge state (GEN-073).

        ``audit_id`` is the ``merge_persons`` audit row's id. The
        removed person is restored from its snapshot, every moved
        row is re-pointed back, clash-deleted rows are re-inserted,
        and the ``aka`` variant the merge created is removed.
        Raises ValueError when the entry is not a merge, or when the
        kept person no longer exists.
        """
        entry = self.get_audit_entry(audit_id)
        if entry is None:
            raise ValueError(f"no such audit entry: {audit_id}")
        if entry.action != "merge_persons":
            raise ValueError(
                f"audit entry {audit_id} is {entry.action!r}, not a merge"
            )
        return self.revert_audit_entry(audit_id, actor=actor)

    def _apply_merge_revert(
        self,
        session: Session,
        entry: AuditLog,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> dict[str, Any]:
        """Restore the pre-merge state inside an open transaction.

        Reads the full-row snapshot ``merge_persons`` wrote into
        ``before``. Rows that vanished since the merge (a claim
        deleted afterwards, say) are skipped, not resurrected —
        the undo restores the merge's own changes only.
        """
        keep_id = str(after.get("keep_person_id") or entry.entity_id)
        removed_id = str(after.get("removed_person_id") or "")
        if not removed_id:
            raise ValueError("merge audit row has no removed_person_id")
        if session.get(Person, keep_id) is None:
            raise ValueError(
                f"cannot undo merge: kept person {keep_id} no longer exists"
            )
        if session.get(Person, removed_id) is not None:
            raise ValueError(
                f"cannot undo merge: person {removed_id} already exists"
            )
        removed = before.get("remove") or {}
        if not removed:
            raise ValueError(
                "merge audit row has no pre-merge snapshot of the "
                "removed person (merge predates GEN-073 snapshots)"
            )
        restored: dict[str, int] = {
            "claims": 0, "memberships": 0, "external_ids": 0,
            "name_variants": 0, "deleted_memberships": 0,
            "deleted_external_ids": 0, "events": 0, "research_tasks": 0,
        }
        session.add(self._row_from_dict(Person, removed))
        session.flush()
        for snapshot in before.get("claims") or []:
            claim = session.get(Claim, str(snapshot.get("id") or ""))
            if claim is None:
                continue
            claim.subject_id = removed_id
            restored["claims"] += 1
        for snapshot in before.get("memberships") or []:
            membership = session.get(
                PersonFamily,
                (keep_id, str(snapshot.get("family_id") or ""),
                 str(snapshot.get("role") or "")),
            )
            if membership is None:
                continue
            membership.person_id = removed_id
            restored["memberships"] += 1
        for snapshot in before.get("deleted_memberships") or []:
            key = (
                removed_id,
                str(snapshot.get("family_id") or ""),
                str(snapshot.get("role") or ""),
            )
            if session.get(PersonFamily, key) is None:
                session.add(self._row_from_dict(PersonFamily, snapshot))
                restored["deleted_memberships"] += 1
        for snapshot in before.get("external_ids") or []:
            ext = session.get(ExternalId, str(snapshot.get("id") or ""))
            if ext is None:
                continue
            ext.person_id = removed_id
            restored["external_ids"] += 1
        for snapshot in before.get("deleted_external_ids") or []:
            if session.get(ExternalId, str(snapshot.get("id") or "")) is None:
                session.add(self._row_from_dict(ExternalId, snapshot))
                restored["deleted_external_ids"] += 1
        for snapshot in before.get("name_variants") or []:
            variant = session.get(NameVariant, str(snapshot.get("id") or ""))
            if variant is None:
                continue
            variant.person_id = removed_id
            restored["name_variants"] += 1
        for snapshot in before.get("events") or []:
            event_row = session.get(Event, str(snapshot.get("id") or ""))
            if event_row is None:
                continue
            event_row.person_id = removed_id
            restored["events"] += 1
        for snapshot in before.get("research_tasks") or []:
            task_row = session.get(
                ResearchTask, str(snapshot.get("id") or "")
            )
            if task_row is None:
                continue
            task_row.person_id = removed_id
            restored["research_tasks"] += 1
        created_aka = before.get("created_aka_variant_id")
        if created_aka:
            aka = session.get(NameVariant, str(created_aka))
            if aka is not None:
                session.delete(aka)
        session.flush()
        affected_types = {
            str(s.get("claim_type") or "")
            for s in (before.get("claims") or [])
            if s.get("claim_type")
        }
        for claim_type in sorted(affected_types):
            self._apply_preferred(session, keep_id, "person", claim_type)
            self._apply_preferred(session, removed_id, "person", claim_type)
        self._mark_approved_change(session)
        return {
            "result": "reverted",
            "entity_id": keep_id,
            "restored_person_id": removed_id,
            "restored": restored,
        }

    def _apply_revert(
        self,
        session: Session,
        action: str,
        entry: AuditLog,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply one revert inside an open write transaction."""
        if action in self._REVERT_DELETE_ACTIONS:
            model = self._REVERT_DELETE_ACTIONS[action]
            entity_id = after.get("id") or entry.entity_id
            if model is PersonFamily:
                key = tuple(str(entity_id).split("/"))
                deleted: Any = (
                    session.get(model, key) if len(key) == 3 else None
                )
            else:
                deleted = session.get(model, entity_id)
            if deleted is None:
                return {"result": "already_gone", "entity_id": str(entity_id)}
            if model is Claim:
                subject = (
                    deleted.subject_id,
                    deleted.subject_kind,
                    deleted.claim_type,
                )
                was_preferred = deleted.status == "preferred"
                session.delete(deleted)
                session.flush()
                if was_preferred:
                    self._apply_preferred(session, *subject)
            else:
                session.delete(deleted)
                session.flush()
            return {"result": "reverted", "entity_id": str(entity_id)}
        if action in self._REVERT_RESTORE_ACTIONS:
            model = self._REVERT_RESTORE_ACTIONS[action]
            entity_id = before.get("id") or entry.entity_id
            if session.get(model, entity_id) is not None:
                return {"result": "already_present", "entity_id": str(entity_id)}
            row = self._row_from_dict(model, before)
            session.add(row)
            session.flush()
            if model is Claim:
                self._apply_preferred(
                    session, row.subject_id, row.subject_kind, row.claim_type
                )
            return {"result": "reverted", "entity_id": str(entity_id)}
        if action in (
            "update_claim", "approve_claim", "reject_claim",
            "preferred_claim_set", "preferred_claim_demoted",
        ):
            claim = session.get(Claim, entry.entity_id)
            if claim is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            self._restore_attrs(claim, before)
            session.flush()
            self._apply_preferred(
                session, claim.subject_id, claim.subject_kind, claim.claim_type
            )
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action in ("set_task_status", "set_hypothesis_status"):
            status_row: Any = session.get(
                ResearchTask if action == "set_task_status" else Hypothesis,
                entry.entity_id,
            )
            if status_row is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            status_row.status = before.get("status", status_row.status)
            if action == "set_task_status":
                status_row.status_reason = before.get("status_reason", "")
                for field in ("status_since", "next_retry_at"):
                    raw = before.get(field)
                    setattr(
                        status_row, field,
                        datetime.fromisoformat(raw)
                        if isinstance(raw, str) and raw else None,
                    )
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action == "review_proposal":
            proposal = session.get(Proposal, entry.entity_id)
            if proposal is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            proposal.status = before.get("status", proposal.status)
            proposal.reviewed_by = before.get("reviewed_by", "")
            proposal.review_note = before.get("review_note", "")
            proposal.reviewed_at = None
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action == "add_proposal":
            proposal = session.get(Proposal, entry.entity_id)
            if proposal is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            if proposal.status != "pending":
                raise ValueError(
                    "cannot revert proposal creation: it has already been reviewed"
                )
            session.delete(proposal)
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action == "create_person":
            person = session.get(Person, entry.entity_id)
            if person is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            has_claims = session.scalars(
                select(Claim.id).where(
                    Claim.subject_id == person.id, Claim.subject_kind == "person"
                ).limit(1)
            ).first() is not None
            has_memberships = session.scalars(
                select(PersonFamily.person_id).where(
                    PersonFamily.person_id == person.id
                ).limit(1)
            ).first() is not None
            if has_claims or has_memberships:
                raise ValueError(
                    "cannot revert person creation: claims or family "
                    "memberships now reference them"
                )
            session.delete(person)
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action == "create_family":
            family = session.get(Family, entry.entity_id)
            if family is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            if session.scalars(
                select(PersonFamily.person_id).where(
                    PersonFamily.family_id == family.id
                ).limit(1)
            ).first() is not None:
                raise ValueError(
                    "cannot revert family creation: memberships now reference it"
                )
            session.delete(family)
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        if action == "update_person":
            person = session.get(Person, entry.entity_id)
            if person is None:
                return {"result": "already_gone", "entity_id": entry.entity_id}
            self._restore_attrs(person, before)
            session.flush()
            return {"result": "reverted", "entity_id": entry.entity_id}
        raise ValueError(f"audit action {action!r} cannot be reverted")

    @staticmethod
    def _restore_attrs(row: Any, before: dict[str, Any]) -> None:
        """Restore a row's columns from a ``row_to_dict`` snapshot.

        Datetime columns were serialised as ISO strings; parse them
        back. ``id`` and ``created_at`` are never restored.
        """
        columns = {c.name: c for c in row.__table__.columns}
        for key, value in before.items():
            if key in ("id", "created_at") or key not in columns:
                continue
            if value is not None and isinstance(columns[key].type, SADateTime):
                value = datetime.fromisoformat(value)
            setattr(row, key, value)

    def find_claim_exact(
        self,
        subject_id: str,
        subject_kind: str,
        claim_type: str,
        value_raw: str,
        date_raw: str,
        place_raw: str,
    ) -> Claim | None:
        """An existing claim with exactly this content (GEN-021 dedup)."""
        with self.session() as session:
            return session.scalars(
                select(Claim).where(
                    Claim.subject_id == subject_id,
                    Claim.subject_kind == subject_kind,
                    Claim.claim_type == claim_type,
                    Claim.value_raw == value_raw,
                    Claim.date_raw == date_raw,
                    Claim.place_raw == place_raw,
                )
            ).first()

    # -- sync + stats (GEN-015) -------------------------------------------------

    def sync_status(self) -> SyncCheck:
        """Compare the DB with the canonical files (read-only)."""
        return sync_module.check_divergence(self._engine, self.data_dir)

    def sync_now(self) -> SyncCheck:
        """Resolve divergence now (newer wins, logged)."""
        return sync_module.resolve_divergence(
            self._engine, self.data_dir,
            actor=self.actor, run_id=self.run_id,
            cutoff_years=self.cutoff_years,
            include_living=self.include_living,
        )

    def write_files(self) -> tuple[Path, Path]:
        """Write tree.json + tree.ged from the current DB (forced)."""
        paths = self.flush_canonical_files(force=True)
        assert paths is not None
        return paths

    def rebuild_from_files(self) -> dict[str, int]:
        """Rebuild SQLite from tree.json (GEN-015 acceptance test)."""
        return sync_module.rebuild_database_from_files(
            self._engine, self.data_dir, actor=self.actor, run_id=self.run_id
        )

    def export_gedcom_text(
        self, *, include_living: bool | None = None
    ) -> str:
        """GEDCOM 7 export text.

        ``include_living=None`` follows the store's
        ``privacy.include_living`` setting (Sprint 9).
        """
        with self.session() as session:
            return gedcom_io.export_gedcom(
                session,
                include_living=(
                    self.include_living
                    if include_living is None else include_living
                ),
                cutoff_years=self.cutoff_years,
            )

    def stats(self) -> dict[str, Any]:
        """Tree counts for `genealogy status`."""
        with self.session() as session:
            claims = session.scalars(select(Claim)).all()
            by_status: dict[str, int] = {}
            for claim in claims:
                by_status[claim.status] = by_status.get(claim.status, 0) + 1
            return {
                "persons": session.query(Person).count(),
                "families": session.query(Family).count(),
                "claims": len(claims),
                "claims_by_status": by_status,
                "sources": session.query(Source).count(),
                "evidence": session.query(Evidence).count(),
                "citations": session.query(Citation).count(),
                "open_tasks": session.query(ResearchTask).filter(
                    ResearchTask.status == "open"
                ).count(),
                "parked_tasks": session.query(ResearchTask).filter(
                    ResearchTask.status == "parked"
                ).count(),
                "blocked_tasks": session.query(ResearchTask).filter(
                    ResearchTask.status == "blocked"
                ).count(),
                "pending_proposals": session.query(Proposal).filter(
                    Proposal.status == "pending"
                ).count(),
                "runs": session.query(Run).count(),
            }

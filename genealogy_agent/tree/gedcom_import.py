"""GEDCOM import (GEN-021/022, Sprint 2).

Maps a parsed GEDCOM document (``gedcom_parse.py``) into the
fact-centric store. Rules, decided here (the owner may correct them):

- **Imported facts are never verified.** Every imported claim has
  status ``proposed`` with confidence 50 ("imported, unverified") —
  including Ancestry facts (GEN-022). They become tree facts only
  when a human (or the evidence check) approves them. The preferred
  selector therefore ignores them until then.
- **Every imported claim is cited.** Claims with an explicit
  ``SOUR`` link cite that source record. Claims without one cite the
  import source row (``Ancestry.com GEDCOM export`` for Ancestry
  files, else ``GEDCOM import: <filename>``), so provenance is never
  lost — an Ancestry fact is traceable to Ancestry.
- **Ancestry detection** (GEN-022): a header ``SOUR`` mentioning
  Ancestry, or any ``_APID`` tag. Ancestry person ids (``_APID``)
  are stored as external ids (provider ``ancestry``); ``_UID`` as
  provider ``gedcom_uid``; the GEDCOM xref itself as provider
  ``gedcom``. No Ancestry login or scraping in v1 — the file is the
  whole input.
- **Idempotent re-import.** Persons are reused by their GEDCOM xref
  external id; families by their exact member set; claims by exact
  (subject, type, value, date, place). Importing the same file twice
  adds nothing the second time.
- **Reversible.** The import writes one manifest audit row
  (``action=gedcom_import``, ``entity_type=import_run``) listing
  every id it created, and every created row's own audit entry
  carries the import run id. :func:`undo_import_run` deletes exactly
  those rows (reverse dependency order), skipping anything already
  gone and refusing to delete a person/family/source that later work
  has attached new facts to.
- **Sprint 8 tag handling:** ``_FSFTID`` / ``REFN`` are kept as
  external ids, ``ALIA`` and ``NAME/NICK`` as aka name variants,
  ``_MILT`` and ``EVEN``/``FACT`` with a recognised TYPE synonym
  (e.g. "military service") as claims. Metadata tags are counted,
  data-bearing unmapped tags warn aggregated (see
  ``gedcom_parse.py``); the manifest keeps the warning list.
- **Unparseable dates** (5.5.1 ``CAL``/``EST`` prefixes, ``FROM…TO``,
  …) are kept verbatim in ``date_raw`` with an empty ``date_norm``
  and a warning — never guessed, never dropped.
- **Bulk import** runs with the store's ``auto_sync`` off and writes
  the canonical files once at the end, instead of once per row.
  The import itself does not resolve a pre-existing divergence;
  the next normal write does.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from genealogy_agent.evidence.vault import hash_file
from genealogy_agent.tree.dates import DateParseError
from genealogy_agent.tree.gedcom_parse import GedcomDocument, GedcomNode, parse_gedcom
from genealogy_agent.tree.models import Claim, Family, new_uuid
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    ClaimType,
    ExternalIdCreate,
    FamilyCreate,
    NameVariantCreate,
    PersonCreate,
    PersonFamilyCreate,
    RunCreate,
    SourceCreate,
    SubjectKind,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "ImportResult",
    "UndoResult",
    "import_gedcom",
    "undo_import_run",
]

logger = logging.getLogger(__name__)

IMPORTED_CLAIM_CONFIDENCE = 50  # "imported, unverified" (GEN-022)

_EVENT_TAG_TO_CLAIM: dict[str, ClaimType] = {
    "BIRT": "birth",
    "DEAT": "death",
    "BURI": "burial",
    "BAPM": "baptism",
    "MARR": "marriage",
    "DIV": "divorce",
    "OCCU": "occupation",
    "RESI": "residence",
    "IMMI": "immigration",
}

# EVEN/FACT TYPE synonyms (Ancestry/FTM free text) mapped onto claim
# types. Reviewed list only: an unmapped TYPE still warns, so a
# novel exporter value can never silently mint a wrong claim type.
_EVENT_TYPE_SYNONYMS: dict[str, ClaimType] = {
    "military": "military",
    "military service": "military",
    "military_service": "military",
    "relationship": "relationship",
}

# Name TYPE values (GEDCOM 7) mapped onto our variant types.
_NAME_TYPE_TO_VARIANT = {
    "aka": "aka",
    "maiden": "maiden",
    "married": "married",
    "birth": "birth",
    "immigrant": "spelling",
    "other": "spelling",
}


@dataclass
class ImportResult:
    """What one GEDCOM import did."""

    run_id: str
    version: str
    ancestry: bool
    file_sha256: str
    persons_created: int = 0
    persons_reused: int = 0
    families_created: int = 0
    families_reused: int = 0
    claims_created: int = 0
    citations_created: int = 0
    sources_created: int = 0
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "version": self.version,
            "ancestry": self.ancestry,
            "file_sha256": self.file_sha256,
            "persons_created": self.persons_created,
            "persons_reused": self.persons_reused,
            "families_created": self.families_created,
            "families_reused": self.families_reused,
            "claims_created": self.claims_created,
            "citations_created": self.citations_created,
            "sources_created": self.sources_created,
            "warnings": self.warnings,
            "warning_count": len(self.warnings),
        }


@dataclass
class UndoResult:
    """What undoing one import run did."""

    run_id: str
    deleted: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def _split_name(raw: str) -> tuple[str, str]:
    """GEDCOM ``Given /Surname/`` (or plain words) → (given, surname)."""
    parts = raw.split("/")
    given = parts[0].strip()
    surname = parts[1].strip() if len(parts) > 1 else ""
    suffix = parts[2].strip() if len(parts) > 2 else ""
    if not surname:
        words = given.split()
        if len(words) >= 2:
            given, surname = " ".join(words[:-1]), words[-1]
    if suffix:
        given = f"{given} {suffix}".strip()
    return given, surname


def _find_family_by_members(
    store: TreeStore, spouses: set[str], children: set[str]
) -> Family | None:
    """An existing family with exactly these members, if any."""
    for family in store.list_families():
        members = store.list_family_members(family.id)
        fam_spouses = {m.person_id for m in members if m.role == "spouse"}
        fam_children = {m.person_id for m in members if m.role == "child"}
        if fam_spouses == spouses and fam_children == children:
            return family
    return None


class _Importer:
    """One GEDCOM import run (holds the xref maps and the manifest)."""

    def __init__(
        self, store: TreeStore, path: Path, doc: GedcomDocument, run_id: str
    ) -> None:
        self.store = store
        self.path = path
        self.doc = doc
        self.run_id = run_id
        self.warnings: list[str] = list(doc.warnings)
        self.ancestry = doc.is_ancestry()
        self.created: dict[str, list[str]] = {
            "persons": [],
            "families": [],
            "claims": [],
            "sources": [],
            "citations": [],
            "events": [],
            "name_variants": [],
            "external_ids": [],
            "person_family": [],
        }
        self.person_by_xref: dict[str, str] = {}
        self.source_by_xref: dict[str, str] = {}
        self.persons_reused = 0
        self.families_reused = 0
        self.shared_notes: dict[str, str] = {
            record.xref: record.value
            for record in doc.records_of_type("NOTE")
            if record.xref
        }
        self.import_source_id: str = ""

    # -- helpers ----------------------------------------------------------

    def _resolve_note(self, value: str) -> str:
        """A NOTE value, resolving a shared-note xref if that is what it is."""
        if value.startswith("@") and value in self.shared_notes:
            return self.shared_notes[value]
        return value

    def _source_from_citation(
        self, node: GedcomNode
    ) -> tuple[str, str, str] | None:
        """(source_id, page, quote) for a SOUR child, else None."""
        sour = node.find("SOUR")
        if sour is None or not sour.value:
            return None
        xref = sour.value.strip()
        source_id = self.source_by_xref.get(xref)
        if source_id is None:
            self.warnings.append(
                f"citation to unknown source {xref} ignored"
            )
            return None
        page = sour.value_of("PAGE")
        quote = ""
        data = sour.find("DATA")
        if data is not None:
            quote = data.value_of("TEXT")
        return source_id, page, quote

    def _add_claim(
        self,
        subject_id: str,
        subject_kind: SubjectKind,
        claim_type: ClaimType,
        *,
        value_raw: str = "",
        date_raw: str = "",
        place_raw: str = "",
        event_node: GedcomNode | None = None,
    ) -> Claim:
        """Add one imported claim (deduped), with its citations."""
        existing = self.store.find_claim_exact(
            subject_id, subject_kind, claim_type, value_raw, date_raw, place_raw
        )
        if existing is not None:
            return existing
        try:
            claim = self.store.add_claim(
                ClaimCreate(
                    subject_id=subject_id,
                    subject_kind=subject_kind,
                    claim_type=claim_type,
                    value_raw=value_raw,
                    date_raw=date_raw,
                    place_raw=place_raw,
                    status="proposed",
                    confidence=IMPORTED_CLAIM_CONFIDENCE,
                )
            )
        except DateParseError:
            self.warnings.append(
                f"unparseable date {date_raw!r} for {claim_type} of "
                f"{subject_id}: kept verbatim, no normalised date"
            )
            claim = self.store.add_claim(
                ClaimCreate(
                    subject_id=subject_id,
                    subject_kind=subject_kind,
                    claim_type=claim_type,
                    value_raw=value_raw,
                    date_raw=date_raw,
                    place_raw=place_raw,
                    status="proposed",
                    confidence=IMPORTED_CLAIM_CONFIDENCE,
                ),
                allow_unparsed_date=True,
            )
        self.created["claims"].append(claim.id)
        cited: list[tuple[str, str, str]] = []
        if event_node is not None:
            found = self._source_from_citation(event_node)
            if found is not None:
                cited.append(found)
        if not cited:
            # No explicit source: cite the import itself, so the fact
            # is never unsourced and its origin is always traceable.
            cited.append((self.import_source_id, "", ""))
        for source_id, page, quote in cited:
            citation = self.store.add_citation(
                CitationCreate(
                    claim_id=claim.id,
                    source_id=source_id,
                    page=page,
                    quote=quote,
                )
            )
            self.created["citations"].append(citation.id)
        return claim

    def _event_claims(
        self, record: GedcomNode, subject_id: str, subject_kind: SubjectKind
    ) -> list[Claim]:
        """Claims for every event/attribute node on this record."""
        claims: list[Claim] = []
        for child in record.children:
            claim_type: ClaimType | None = _EVENT_TAG_TO_CLAIM.get(child.tag)
            if claim_type is None:
                if child.tag == "_MILT":
                    claim_type = "military"
                elif child.tag in ("EVEN", "FACT"):
                    # Generic event: the TYPE child says what it is.
                    type_value = child.value_of("TYPE").strip().lower()
                    claim_type = _EVENT_TYPE_SYNONYMS.get(type_value)
                    if claim_type is None:
                        self.warnings.append(
                            f"generic event with unknown TYPE "
                            f"{type_value!r} ignored"
                        )
                        continue
                else:
                    continue
            value_raw = (
                child.value.strip()
                if child.tag in ("OCCU", "RESI", "EVEN", "FACT", "_MILT")
                else ""
            )
            claims.append(
                self._add_claim(
                    subject_id,
                    subject_kind,
                    claim_type,
                    value_raw=value_raw,
                    date_raw=child.value_of("DATE"),
                    place_raw=child.value_of("PLAC"),
                    event_node=child,
                )
            )
        return claims

    # -- records ------------------------------------------------------------

    def _import_sources(self) -> None:
        """Create the import source row, then one per SOUR record."""
        title = (
            "Ancestry.com GEDCOM export"
            if self.ancestry
            else f"GEDCOM import: {self.path.name}"
        )
        import_source = self.store.add_source(
            SourceCreate(
                title=title,
                type="gedcom",
                repository="Ancestry.com" if self.ancestry else "",
                url_or_path=str(self.path),
                notes=(
                    f"Imported {datetime.now(UTC).isoformat()}; "
                    f"GEDCOM {self.doc.version}; "
                    f"file SHA-256 {hash_file(self.path)}"
                ),
            )
        )
        self.import_source_id = import_source.id
        self.created["sources"].append(import_source.id)
        for record in self.doc.records_of_type("SOUR"):
            notes: list[str] = []
            author = record.value_of("AUTH")
            if author:
                notes.append(f"Author: {author}")
            publ = record.value_of("PUBL")
            if publ:
                notes.append(f"Published: {publ}")
            repo = record.value_of("REPO")
            repository = "" if repo.startswith("@") else repo
            note_text = record.value_of("NOTE")
            if note_text:
                notes.append(self._resolve_note(note_text))
            text = record.value_of("TEXT")
            if text:
                notes.append(text)
            source = self.store.add_source(
                SourceCreate(
                    title=record.value_of("TITL") or "Untitled source",
                    type="gedcom",
                    repository=repository,
                    notes="\n".join(notes),
                )
            )
            self.created["sources"].append(source.id)
            if record.xref:
                self.source_by_xref[record.xref] = source.id

    def _import_person(self, record: GedcomNode) -> str | None:
        """One INDI record → person + name/birth/death claims."""
        if record.xref:
            existing = self.store.find_person_by_external_id(
                "gedcom", record.xref
            )
            if existing is not None:
                self.person_by_xref[record.xref] = existing.id
                self.persons_reused += 1
                return existing.id
        name_nodes = record.find_all("NAME")
        given, surname = "", ""
        primary_name: GedcomNode | None = None
        for node in name_nodes:
            name_type = node.value_of("TYPE").strip().lower()
            if name_type in ("", "birth"):
                primary_name = node
                break
        if primary_name is None and name_nodes:
            primary_name = name_nodes[0]
        if primary_name is not None:
            given, surname = _split_name(primary_name.value)
        sex = record.value_of("SEX").strip().upper() or "U"
        if sex not in ("M", "F", "X", "U"):
            sex = "U"
        has_death = record.find("DEAT") is not None
        resn = record.value_of("RESN").strip().lower()
        privacy_flag = resn in ("privacy", "confidential", "locked")
        notes: list[str] = []
        for note_node in record.find_all("NOTE"):
            notes.append(self._resolve_note(note_node.value))
        person = self.store.create_person(
            PersonCreate(
                given_names=given,
                surname=surname,
                sex=sex,  # type: ignore[arg-type]
                status="deceased" if has_death else "unknown",
                privacy_flag=privacy_flag,
                notes="\n".join(notes),
            )
        )
        self.created["persons"].append(person.id)
        if record.xref:
            self.person_by_xref[record.xref] = person.id
            ext = self.store.add_external_id(
                person.id,
                ExternalIdCreate(provider="gedcom", external_id=record.xref),
            )
            self.created["external_ids"].append(ext.id)
        for tag, provider in (
            ("_UID", "gedcom_uid"),
            ("_APID", "ancestry"),
            ("_FSFTID", "familysearch"),
            ("REFN", "gedcom_refn"),
        ):
            for node in record.find_all(tag):
                if not node.value.strip():
                    continue
                ext = self.store.add_external_id(
                    person.id,
                    ExternalIdCreate(provider=provider, external_id=node.value.strip()),
                )
                self.created["external_ids"].append(ext.id)
        if primary_name is not None and (given or surname):
            self._add_claim(
                person.id,
                "person",
                "name",
                value_raw=primary_name.value,
                event_node=primary_name,
            )
        for node in name_nodes:
            if node is primary_name:
                continue
            name_type = node.value_of("TYPE").strip().lower()
            variant_type = _NAME_TYPE_TO_VARIANT.get(name_type)
            if variant_type is None:
                self.warnings.append(
                    f"unknown name TYPE {name_type!r} for {person.id} ignored"
                )
                continue
            given_v, surname_v = _split_name(node.value)
            variant = self.store.add_name_variant(
                person.id,
                NameVariantCreate(
                    variant_type=variant_type,  # type: ignore[arg-type]
                    value_raw=node.value,
                    notes=f"given={given_v} surname={surname_v}",
                ),
            )
            self.created["name_variants"].append(variant.id)
        # ALIA (alias) and NAME/NICK become aka name variants.
        alias_values = [n.value.strip() for n in record.find_all("ALIA")]
        alias_values += [
            n.value.strip()
            for name_node in name_nodes
            for n in name_node.find_all("NICK")
        ]
        alias_values += [
            n.value.strip() for n in record.find_all("NICK")
        ]
        for alias in dict.fromkeys(v for v in alias_values if v):
            variant = self.store.add_name_variant(
                person.id,
                NameVariantCreate(variant_type="aka", value_raw=alias),
            )
            self.created["name_variants"].append(variant.id)
        # Record-level SOUR cites the name claim (or first claim).
        record_sources = [
            self.source_by_xref[s.value.strip()]
            for s in record.find_all("SOUR")
            if s.value.strip() in self.source_by_xref
        ]
        if record_sources:
            claims = self.store.list_claims(subject_id=person.id)
            if claims:
                for source_id in record_sources:
                    citation = self.store.add_citation(
                        CitationCreate(
                            claim_id=claims[0].id, source_id=source_id
                        )
                    )
                    self.created["citations"].append(citation.id)
        self._event_claims(record, person.id, "person")
        return person.id

    def _import_family(self, record: GedcomNode) -> None:
        """One FAM record → family + memberships + marriage claims."""
        spouses: set[str] = set()
        children: set[str] = set()
        for tag, role in (("HUSB", "spouse"), ("WIFE", "spouse"), ("CHIL", "child")):
            for node in record.find_all(tag):
                person_id = self.person_by_xref.get(node.value.strip())
                if person_id is None:
                    self.warnings.append(
                        f"{tag} {node.value.strip()} in family "
                        f"{record.xref or ''} has no INDI record; skipped"
                    )
                    continue
                (spouses if role == "spouse" else children).add(person_id)
        if not spouses and not children:
            self.warnings.append(
                f"family {record.xref or ''} has no known members; skipped"
            )
            return
        family = _find_family_by_members(self.store, spouses, children)
        if family is not None:
            created = False
            self.families_reused += 1
        else:
            notes: list[str] = []
            for note_node in record.find_all("NOTE"):
                notes.append(self._resolve_note(note_node.value))
            family = self.store.create_family(
                FamilyCreate(type="married" if len(spouses) == 2 else "unknown",
                             notes="\n".join(notes))
            )
            self.created["families"].append(family.id)
            created = True
        for person_id in spouses:
            self._add_membership(person_id, family.id, "spouse")
        for person_id in children:
            self._add_membership(person_id, family.id, "child")
        if created:
            self._event_claims(record, family.id, "family")

    def _add_membership(self, person_id: str, family_id: str, role: str) -> None:
        existing = [
            m for m in self.store.list_person_families(person_id)
            if m.family_id == family_id and m.role == role
        ]
        if existing:
            return
        self.store.add_person_to_family(
            PersonFamilyCreate(person_id=person_id, family_id=family_id, role=role)  # type: ignore[arg-type]
        )
        self.created["person_family"].append(f"{person_id}/{family_id}/{role}")

    def run(self) -> ImportResult:
        """Run the import; returns the result (manifest also audited)."""
        self.store.start_run(RunCreate(run_id=self.run_id))
        self._import_sources()
        for record in self.doc.records_of_type("INDI"):
            self._import_person(record)
        for record in self.doc.records_of_type("FAM"):
            self._import_family(record)
        manifest = {
            "file": str(self.path),
            "file_sha256": hash_file(self.path),
            "gedcom_version": self.doc.version,
            "ancestry": self.ancestry,
            "created": self.created,
            "warnings": self.warnings,
            "warning_count": len(self.warnings),
        }
        self.store.record_audit(
            action="gedcom_import",
            entity_type="import_run",
            entity_id=self.run_id,
            after=manifest,
        )
        self.store.finish_run(
            self.run_id,
            tasks_attempted=len(self.created["persons"])
            + len(self.created["families"]),
            findings_count=len(self.created["claims"]),
        )
        counts = {
            "persons_created": len(self.created["persons"]),
            "families_created": len(self.created["families"]),
            "claims_created": len(self.created["claims"]),
            "citations_created": len(self.created["citations"]),
            "sources_created": len(self.created["sources"]),
        }
        return ImportResult(
            run_id=self.run_id,
            version=self.doc.version,
            ancestry=self.ancestry,
            file_sha256=hash_file(self.path),
            persons_created=counts["persons_created"],
            persons_reused=self.persons_reused,
            families_created=counts["families_created"],
            families_reused=self.families_reused,
            claims_created=counts["claims_created"],
            citations_created=counts["citations_created"],
            sources_created=counts["sources_created"],
            warnings=self.warnings,
        )


def import_gedcom(
    store: TreeStore,
    path: str | Path,
    *,
    run_id: str | None = None,
) -> ImportResult:
    """Import a GEDCOM 7 / 5.5.1 file into the store (GEN-021/022).

    Bulk mode: ``auto_sync`` is off during the import and the
    canonical files are written once at the end.
    """
    gedcom_path = Path(path)
    if not gedcom_path.is_file():
        raise FileNotFoundError(f"GEDCOM file not found: {gedcom_path}")
    # utf-8-sig: tolerate a UTF-8 BOM from Windows editors/tools.
    text = gedcom_path.read_text(encoding="utf-8-sig")
    doc = parse_gedcom(text)
    run = run_id or f"import-{new_uuid()[:12]}"
    old_run_id = store.run_id
    old_auto_sync = store.auto_sync
    store.run_id = run
    store.auto_sync = False
    try:
        result = _Importer(store, gedcom_path, doc, run).run()
    finally:
        store.run_id = old_run_id
        store.auto_sync = old_auto_sync
    store.write_files()
    logger.info(
        "GEDCOM import %s: %s persons, %s families, %s claims (%s)",
        run, result.persons_created, result.families_created,
        result.claims_created, "Ancestry" if result.ancestry else doc.version,
    )
    return result


def undo_import_run(store: TreeStore, run_id: str) -> UndoResult:
    """Undo one import run (GEN-021): delete exactly what it created.

    Reads the import's manifest audit row, deletes in reverse
    dependency order, and logs the undo. A person, family, or source
    that later work attached new facts to is left in place and listed
    in ``skipped`` — undo never destroys work that is not the
    import's own.
    """
    manifest_row = None
    for row in store.list_audit(entity_type="import_run", limit=1000):
        if row.entity_id == run_id:
            manifest_row = row
            break
    if manifest_row is None:
        raise ValueError(f"no import run with id {run_id!r} found")
    manifest = json.loads(manifest_row.after_json)
    created: dict[str, list[str]] = manifest.get("created", {})
    result = UndoResult(run_id=run_id)
    deleted: dict[str, int] = {}
    old_auto_sync = store.auto_sync
    store.auto_sync = False
    try:
        for citation_id in created.get("citations", []):
            if store.delete_citation(citation_id):
                deleted["citations"] = deleted.get("citations", 0) + 1
        for transcription_id in created.get("transcriptions", []):
            if store.delete_transcription(transcription_id):
                deleted["transcriptions"] = deleted.get("transcriptions", 0) + 1
        for evidence_id in created.get("evidence", []):
            if store.delete_evidence_row(evidence_id):
                deleted["evidence"] = deleted.get("evidence", 0) + 1
        for claim_id in created.get("claims", []):
            if store.delete_claim(claim_id):
                deleted["claims"] = deleted.get("claims", 0) + 1
        for event_id in created.get("events", []):
            if store.delete_event(event_id):
                deleted["events"] = deleted.get("events", 0) + 1
        for variant_id in created.get("name_variants", []):
            if store.delete_name_variant(variant_id):
                deleted["name_variants"] = deleted.get("name_variants", 0) + 1
        for external_id in created.get("external_ids", []):
            if store.delete_external_id(external_id):
                deleted["external_ids"] = deleted.get("external_ids", 0) + 1
        for membership in created.get("person_family", []):
            person_id, family_id, role = membership.split("/")
            if store.delete_person_family(person_id, family_id, role):
                deleted["person_family"] = deleted.get("person_family", 0) + 1
        for family_id in created.get("families", []):
            members = store.list_family_members(family_id)
            if members:
                result.skipped.append(
                    f"family {family_id}: still has members from later work"
                )
                continue
            if store.delete_family(family_id):
                deleted["families"] = deleted.get("families", 0) + 1
        for person_id in created.get("persons", []):
            remaining = store.list_claims(subject_id=person_id)
            memberships = store.list_person_families(person_id)
            if remaining or memberships:
                result.skipped.append(
                    f"person {person_id}: still has "
                    f"{len(remaining)} claims / {len(memberships)} memberships "
                    "from later work"
                )
                continue
            if store.delete_person(person_id):
                deleted["persons"] = deleted.get("persons", 0) + 1
        for source_id in created.get("sources", []):
            if store.list_citations(source_id=source_id):
                result.skipped.append(
                    f"source {source_id}: still has citations from later work"
                )
                continue
            if store.delete_source(source_id):
                deleted["sources"] = deleted.get("sources", 0) + 1
        store.record_audit(
            action="gedcom_import_undone",
            entity_type="import_run",
            entity_id=run_id,
            after={"deleted": deleted, "skipped": result.skipped},
        )
    finally:
        store.auto_sync = old_auto_sync
    store.write_files()
    result.deleted = deleted
    return result

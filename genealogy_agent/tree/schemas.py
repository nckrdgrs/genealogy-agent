"""Pydantic models for the tree store (GEN-010/011/012/013/014).

These are the validated shapes at the store boundary: callers pass a
``*Create`` model, the store validates it and writes the SQLAlchemy
row. Enums are plain ``Literal`` strings so the DB stays readable
and the JSON canonical file stays plain text.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "CitationCreate",
    "ClaimCreate",
    "ClaimOut",
    "ClaimStatus",
    "ClaimType",
    "EvidenceCreate",
    "EventCreate",
    "ExternalIdCreate",
    "FamilyCreate",
    "FindingCreate",
    "HypothesisCreate",
    "NameVariantCreate",
    "PersonCreate",
    "PersonFamilyCreate",
    "PersonOut",
    "ProposalCreate",
    "ResearchTaskCreate",
    "RunCreate",
    "SourceCreate",
]

ClaimStatus = Literal["proposed", "approved", "rejected", "preferred"]
ClaimType = Literal[
    "name", "birth", "death", "marriage", "divorce", "burial",
    "residence", "occupation", "immigration", "military", "relationship",
    "baptism",
]
SubjectKind = Literal["person", "family", "event"]
Sex = Literal["M", "F", "X", "U"]
PersonStatus = Literal["living", "deceased", "unknown"]
FamilyType = Literal["married", "partners", "unknown"]
FamilyRole = Literal["child", "spouse"]
NameVariantType = Literal["aka", "maiden", "married", "spelling", "birth"]
TaskStatus = Literal["open", "in_progress", "done", "parked", "blocked"]
HypothesisStatus = Literal["open", "supported", "contradicted", "inconclusive"]
FindingOutcome = Literal[
    "auto_add", "propose", "lead", "disproven", "no_result", "discarded"
]
ProposalStatus = Literal["pending", "approved", "rejected", "deferred"]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonCreate(_StrictModel):
    given_names: str = ""
    surname: str = ""
    birth_surname: str | None = None
    sex: Sex = "U"
    status: PersonStatus = "unknown"
    privacy_flag: bool = False
    notes: str = ""


class PersonOut(_StrictModel):
    id: str
    given_names: str
    surname: str
    birth_surname: str | None
    sex: str
    status: str
    privacy_flag: bool
    notes: str


class ExternalIdCreate(_StrictModel):
    provider: str
    external_id: str


class FamilyCreate(_StrictModel):
    type: FamilyType = "unknown"
    notes: str = ""


class PersonFamilyCreate(_StrictModel):
    person_id: str
    family_id: str
    role: FamilyRole


class NameVariantCreate(_StrictModel):
    variant_type: NameVariantType
    value_raw: str
    notes: str = ""


class ClaimCreate(_StrictModel):
    subject_id: str
    subject_kind: SubjectKind = "person"
    claim_type: ClaimType
    value_raw: str = ""
    date_raw: str = ""
    place_raw: str = ""
    status: ClaimStatus = "proposed"
    confidence: int = Field(default=0, ge=0, le=100)


class ClaimOut(_StrictModel):
    id: str
    subject_id: str
    subject_kind: str
    claim_type: str
    value_raw: str
    value_norm: str
    date_raw: str
    date_norm: str
    date_qualifier: str
    place_raw: str
    place_norm: str
    status: str
    confidence: int


class EventCreate(_StrictModel):
    person_id: str | None = None
    family_id: str | None = None
    type: ClaimType
    date_raw: str = ""
    place_raw: str = ""
    notes: str = ""


class SourceCreate(_StrictModel):
    title: str
    type: str = "unknown"
    repository: str = ""
    url_or_path: str = ""
    external_id: str = ""
    notes: str = ""


class EvidenceCreate(_StrictModel):
    extracted_text: str = ""


class CitationCreate(_StrictModel):
    claim_id: str
    source_id: str
    evidence_id: str | None = None
    page: str = ""
    quote: str = ""


class ResearchTaskCreate(_StrictModel):
    type: str
    person_id: str | None = None
    priority: int = 0
    due_note: str = ""


class HypothesisCreate(_StrictModel):
    task_id: str
    statement: str


class FindingCreate(_StrictModel):
    hypothesis_id: str
    evidence_id: str | None = None
    confidence: int = Field(default=0, ge=0, le=100)
    outcome: FindingOutcome
    summary: str = ""
    score_breakdown: dict[str, Any] = Field(default_factory=dict)


class ProposalCreate(_StrictModel):
    finding_id: str | None = None
    change: dict[str, Any]


class RunCreate(_StrictModel):
    run_id: str = ""

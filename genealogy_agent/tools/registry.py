"""Shared guarded tools (GEN-093, SPEC §9.2).

One implementation of the eight D7 tools, used by every
architecture (pipeline in 7a; tool-calling and hybrid in 7b).
Guardrails live here, in the shared layer, so no architecture
can bypass them:

- **Living-person block**: possibly-living people are redacted
  from ``get_person``, refused as search/extraction/proposal
  subjects, their full names are refused in search queries and
  prompts, and records naming them are returned blocked.
- **Budgets**: real provider searches/fetches and LLM calls
  consume the per-task :class:`TaskBudget`; cache hits are free.
  Exceeding a bound raises :class:`BudgetExceeded`.
- **Propose-only writes**: ``propose_claim`` is the only
  claim-writing tool and it only opens a human-review proposal.
  It never adds, approves, or merges, whatever config says.
  Scores come from ``score_evidence`` (deterministic D6), never
  from the caller: ``propose_claim`` requires a score id this
  registry issued.
- **Never invents facts** (GEN-098): extraction and proposal
  both run the verifier against the fetched source document.
  A claim must cite a source document this registry fetched;
  a citation invented by the caller is not accepted.
- **Audit**: every tool call — success, refusal, or failure —
  writes an ``audit_log`` row (``tool:<name>``) with a sanitised
  summary (ids, counts, scores; never prompt or source text,
  never a living person's name).

Inputs and outputs are Pydantic models (strict, extra=forbid);
``tool_schemas()`` exposes JSON schemas for the 7b tool-calling
loop. A tool failure is logged and raised as :class:`ToolError`
(or returned as a structured refusal where the pipeline needs to
record a lead); it is never guessed around.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from genealogy_agent.architectures.base import BudgetExceeded, TaskBudget
from genealogy_agent.architectures.skills import LoadedSkill
from genealogy_agent.architectures.verifier import verify_extracted_claim
from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import LLMClient, llm_model_name
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.research.adapters import (
    AdapterBlockedError,
    AdapterError,
    SearchAdapter,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.cache import (
    RateLimiter,
    SearchCacheStore,
    call_with_backoff,
    result_from_dict,
)
from genealogy_agent.research.scoring import derive_factors, score_for_config
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree import privacy as privacy_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.distance import (
    approved_evidence_distance,
    person_display_name,
)
from genealogy_agent.tree.models import Hypothesis, Person
from genealogy_agent.tree.schemas import ClaimType, FindingCreate
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "EXTRACT_FIELDS_PROMPT_VERSION",
    "TOOL_NAMES",
    "CheckDuplicateInput",
    "CheckDuplicateOutput",
    "ExtractFieldsInput",
    "ExtractFieldsOutput",
    "ExtractedClaim",
    "FetchEvidenceInput",
    "FetchEvidenceOutput",
    "GetEvidenceStateInput",
    "GetEvidenceStateOutput",
    "GetPersonInput",
    "GetPersonOutput",
    "ProposeClaimInput",
    "ProposeClaimOutput",
    "ScoreEvidenceInput",
    "ScoreEvidenceOutput",
    "SearchSourceInput",
    "SearchSourceOutput",
    "ToolContext",
    "ToolDefinition",
    "ToolError",
    "ToolPrivacyError",
    "ToolRegistry",
    "ToolValidationError",
    "build_extract_prompt",
]

logger = logging.getLogger(__name__)

# Versioned extraction prompt (GEN-091 pattern): bump on any
# wording change; version + model + skill version are recorded
# with each extracted/proposed finding.
EXTRACT_FIELDS_PROMPT_VERSION = "v1"

TOOL_NAMES = (
    "search_source",
    "fetch_evidence",
    "extract_fields",
    "score_evidence",
    "propose_claim",
    "check_duplicate",
    "get_person",
    "get_evidence_state",
)


class ToolError(RuntimeError):
    """A tool call failed; logged and audited, never guessed."""


class ToolValidationError(ToolError):
    """Tool input/output failed Pydantic validation."""


class ToolPrivacyError(ToolError):
    """The call would expose possibly-living data; refused."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- schemas ---------------------------------------------------------------


class SearchSourceInput(_StrictModel):
    provider: str | None = None
    person_id: str | None = None
    hypothesis_id: str | None = None
    names: list[str] = Field(default_factory=list)
    variants: list[str] = Field(default_factory=list)
    date_range: str = ""
    place: str = ""
    event_type: str = ""
    relatives: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    father_name: str = ""
    mother_name: str = ""


class SearchResultOut(_StrictModel):
    result_ref: str
    provider: str
    title: str = ""
    source: str = ""
    date: str = ""
    place: str = ""
    snippet: str = ""
    external_id: str = ""
    url: str = ""
    record_type: str = ""
    source_type: str | None = None
    direct: bool | None = None
    person_name: str = ""
    relatives: list[str] = Field(default_factory=list)
    claim: dict[str, str] | None = None
    evidence_id: str = ""
    source_id: str = ""
    privacy_blocked: bool = False
    from_cache: bool = False


class SearchSourceOutput(_StrictModel):
    results: list[SearchResultOut] = Field(default_factory=list)
    providers_searched: list[str] = Field(default_factory=list)
    providers_skipped: list[str] = Field(default_factory=list)
    provider_errors: dict[str, str] = Field(default_factory=dict)
    searches_used: int = 0


class FetchEvidenceInput(_StrictModel):
    result_ref: str | None = None
    evidence_id: str | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> FetchEvidenceInput:
        if bool(self.result_ref) == bool(self.evidence_id):
            raise ValueError("fetch_evidence needs exactly one of result_ref / evidence_id")
        return self


class FetchEvidenceOutput(_StrictModel):
    evidence_ref: str
    title: str
    source: str = ""
    transcription: str = ""
    repository: str = ""
    page: str = ""
    url: str = ""
    external_id: str = ""
    evidence_id: str = ""
    source_id: str = ""
    citation: dict[str, Any] = Field(default_factory=dict)
    fetch_fallback: bool = False
    fetch_error: str = ""


class ExtractedClaim(_StrictModel):
    claim_type: ClaimType
    value_raw: str = ""
    date_raw: str = ""
    place_raw: str = ""
    quote: str = ""


class _ExtractionVerdict(_StrictModel):
    """The LLM's extraction answer, Pydantic-validated."""

    model_config = ConfigDict(extra="ignore")

    supports: StrictBool
    contradicts: StrictBool
    reason: str = ""
    claim: ExtractedClaim | None = None


class ExtractFieldsInput(_StrictModel):
    evidence_ref: str
    person_id: str
    hypothesis_id: str | None = None
    hypothesis_statement: str = ""
    claim_type: str = ""


class ExtractFieldsOutput(_StrictModel):
    supports: bool = False
    contradicts: bool = False
    reason: str = ""
    claim: ExtractedClaim | None = None
    verifier: dict[str, Any] = Field(default_factory=dict)
    prompt_version: str | None = None
    model: str = ""
    skill_version: str = ""
    extraction_source: Literal["llm", "typed_candidate", "none"] = "none"
    llm_calls_used: int = 0


class ScoreEvidenceInput(_StrictModel):
    result_ref: str
    person_id: str
    hypothesis_id: str | None = None
    hypothesis_statement: str = ""
    verdict: Literal["supports", "contradicts", "neither"] = "neither"


class ScoreEvidenceOutput(_StrictModel):
    score_id: str
    score: int
    band: str
    method: str
    breakdown: dict[str, Any] = Field(default_factory=dict)
    factors: dict[str, Any] = Field(default_factory=dict)


class ProposeClaimInput(_StrictModel):
    person_id: str
    hypothesis_id: str
    source_ref: str
    score_id: str
    claim: ExtractedClaim
    finding_id: str | None = None
    summary: str = ""
    judge: dict[str, Any] = Field(default_factory=dict)
    architecture: str = "pipeline"


class ProposeClaimOutput(_StrictModel):
    status: Literal[
        "created",
        "existing",
        "already_approved",
        "rejected",
        "below_threshold",
        "verification_failed",
    ]
    proposal_id: str | None = None
    finding_id: str | None = None
    confidence: int = 0
    verifier: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class CheckDuplicateInput(_StrictModel):
    person_a_id: str
    person_b_id: str
    use_judge: bool = True


class CheckDuplicateOutput(_StrictModel):
    blocked: bool = False
    reason: str = ""
    pair: dict[str, Any] | None = None
    recommendation: Literal[
        "merge_proposal", "keep_separate", "review", "blocked"
    ] = "review"
    merge_threshold: int = 85
    review_threshold: int = 60
    judge_ran: bool = False
    judge_refused: bool = False
    skill_version: str = ""


class GetPersonInput(_StrictModel):
    person_id: str


class ClaimOut(_StrictModel):
    id: str
    claim_type: str
    value_raw: str = ""
    date_raw: str = ""
    place_raw: str = ""
    status: str = ""
    confidence: int = 0
    citation_count: int = 0


class RelativeOut(_StrictModel):
    person_id: str
    name: str = ""
    role: str = ""
    possibly_living: bool = False


class GetPersonOutput(_StrictModel):
    person_id: str
    possibly_living: bool
    redacted: bool
    name: str = ""
    sex: str = ""
    status: str = ""
    claims: list[ClaimOut] = Field(default_factory=list)
    relatives: list[RelativeOut] = Field(default_factory=list)
    name_variants: list[str] = Field(default_factory=list)


class GetEvidenceStateInput(_StrictModel):
    person_id: str | None = None
    task_id: str | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> GetEvidenceStateInput:
        if not self.person_id and not self.task_id:
            raise ValueError("get_evidence_state needs person_id and/or task_id")
        return self


class GetEvidenceStateOutput(_StrictModel):
    person_id: str | None = None
    possibly_living: bool = False
    task: dict[str, Any] | None = None
    approved_evidence_distance: int | None = None
    within_evidence_limit: bool = False
    decay_factor: float = 0.0
    approved_claims: int = 0
    sourced_approved_claims: int = 0
    unsourced_approved_claims: int = 0
    proposed_claims: int = 0
    hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    findings_by_outcome: dict[str, int] = Field(default_factory=dict)
    pending_proposals: int = 0
    conflicts: list[str] = Field(default_factory=list)


# -- context / registry records ---------------------------------------------


@dataclass
class ToolContext:
    """Shared state for one task's tool calls."""

    store: TreeStore
    config: AppConfig
    adapters: list[SearchAdapter]
    llm_client: LLMClient | None
    budget: TaskBudget
    skill: LoadedSkill
    actor: str = "tools"
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    cache: SearchCacheStore | None = None
    rate_limiter: RateLimiter | None = None
    blocked_adapters: set[str] = field(default_factory=set)
    architecture: str = "pipeline"

    def __post_init__(self) -> None:
        if self.cache is None:
            self.cache = SearchCacheStore(self.store)
        if self.rate_limiter is None:
            self.rate_limiter = RateLimiter(
                self.config.research.rate_limit_seconds,
                monotonic=self.clock,
                sleep=self.sleep,
                store=self.store,
            )


@dataclass
class _ResultRecord:
    ref: str
    provider: str
    result: SearchResult
    query: SearchQuery
    hypothesis_id: str | None
    person_id: str | None
    privacy_blocked: bool


@dataclass
class _DocumentRecord:
    ref: str
    title: str
    source: str
    text: str
    citation: dict[str, Any]
    result_ref: str | None = None
    evidence_id: str = ""
    source_id: str = ""


@dataclass
class _ScoreRecord:
    score_id: str
    result_ref: str
    person_id: str
    hypothesis_id: str | None
    score: int
    band: str
    breakdown: dict[str, Any]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: Callable[[BaseModel], BaseModel]


def build_extract_prompt(
    *,
    hypothesis_statement: str,
    person_name: str,
    claim_type: str,
    document_title: str,
    document_text: str,
) -> str:
    """The versioned extract_fields prompt (v1).

    The source document is always in the prompt (GEN-098): the
    model is asked what *this document* states, never what it
    knows about the person.
    """
    wanted = claim_type or "the fact the hypothesis is about"
    return (
        f"Hypothesis: {hypothesis_statement}\n"
        f"Person: {person_name}\n"
        f"Wanted fact: {wanted}\n\n"
        f"Source document: {document_title}\n"
        "---\n"
        f"{document_text}\n"
        "---\n"
        "Using ONLY the source document above, does it support the "
        "hypothesis, contradict it, or neither? Extract the claim "
        "fields the document actually states; leave a field empty "
        "if the document does not state it. Never supply a date, "
        "place, or name that is not in the document. Quote the exact "
        "words that support the extraction. Reply as JSON: "
        '{"supports": bool, "contradicts": bool, "reason": "...", '
        '"claim": {"claim_type": "birth|death|marriage|...", '
        '"value_raw": "...", "date_raw": "...", "place_raw": "...", '
        '"quote": "exact words from the document"} or null}'
    )


class ToolRegistry:
    """The eight guarded tools, bound to one task context."""

    def __init__(self, context: ToolContext) -> None:
        self.context = context
        self._results: dict[str, _ResultRecord] = {}
        self._documents: dict[str, _DocumentRecord] = {}
        self._scores: dict[str, _ScoreRecord] = {}
        self._extractions: dict[str, dict[str, Any]] = {}
        self._memo: dict[str, list[SearchResult]] = {}
        self._privacy_cache: tuple[
            list[Person], dict[str, list[Any]], dict[str, list[str]]
        ] | None = None
        self.call_count = 0
        self._definitions: dict[str, ToolDefinition] = {
            "search_source": ToolDefinition(
                "search_source",
                "Structured search of configured source providers.",
                SearchSourceInput, SearchSourceOutput,
                lambda payload: self._search_source(cast(SearchSourceInput, payload)),
            ),
            "fetch_evidence": ToolDefinition(
                "fetch_evidence",
                "Full transcription + citation for a result or evidence file.",
                FetchEvidenceInput, FetchEvidenceOutput,
                lambda payload: self._fetch_evidence(cast(FetchEvidenceInput, payload)),
            ),
            "extract_fields": ToolDefinition(
                "extract_fields",
                "Extract claim fields from one fetched source document.",
                ExtractFieldsInput, ExtractFieldsOutput,
                lambda payload: self._extract_fields(cast(ExtractFieldsInput, payload)),
            ),
            "score_evidence": ToolDefinition(
                "score_evidence",
                "Deterministic D6 evidence score with breakdown.",
                ScoreEvidenceInput, ScoreEvidenceOutput,
                lambda payload: self._score_evidence(cast(ScoreEvidenceInput, payload)),
            ),
            "propose_claim": ToolDefinition(
                "propose_claim",
                "Open a human-review proposal for a cited, verified claim.",
                ProposeClaimInput, ProposeClaimOutput,
                lambda payload: self._propose_claim(cast(ProposeClaimInput, payload)),
            ),
            "check_duplicate": ToolDefinition(
                "check_duplicate",
                "Fuzzy duplicate score plus optional LLM judge.",
                CheckDuplicateInput, CheckDuplicateOutput,
                lambda payload: self._check_duplicate(cast(CheckDuplicateInput, payload)),
            ),
            "get_person": ToolDefinition(
                "get_person",
                "A person's safe record (living people redacted).",
                GetPersonInput, GetPersonOutput,
                lambda payload: self._get_person(cast(GetPersonInput, payload)),
            ),
            "get_evidence_state": ToolDefinition(
                "get_evidence_state",
                "Evidence distance, sourcing, hypotheses, findings, conflicts.",
                GetEvidenceStateInput, GetEvidenceStateOutput,
                lambda payload: self._get_evidence_state(
                    cast(GetEvidenceStateInput, payload)
                ),
            ),
        }

    # -- dispatch / audit ---------------------------------------------------

    def tool_names(self) -> list[str]:
        return list(TOOL_NAMES)

    def tool_schemas(self) -> list[dict[str, Any]]:
        """JSON schemas for every tool (7b tool-calling loop)."""
        return [
            {
                "name": definition.name,
                "description": definition.description,
                "input_schema": definition.input_model.model_json_schema(),
                "output_schema": definition.output_model.model_json_schema(),
            }
            for definition in (self._definitions[name] for name in TOOL_NAMES)
        ]

    def call(self, name: str, payload: dict[str, Any] | BaseModel) -> BaseModel:
        """Validate, run, audit, and return one tool call."""
        definition = self._definitions.get(name)
        if definition is None:
            raise ToolValidationError(
                f"unknown tool {name!r}; tools are {list(TOOL_NAMES)}"
            )
        self.call_count += 1
        try:
            if isinstance(payload, BaseModel):
                validated = definition.input_model.model_validate(
                    payload.model_dump()
                )
            else:
                validated = definition.input_model.model_validate(payload)
        except Exception as exc:
            self._audit(name, "validation_failed", {"error": type(exc).__name__})
            raise ToolValidationError(f"{name} input invalid: {exc}") from exc
        try:
            self.context.budget.check_wall_clock()
            output = definition.handler(validated)
            checked = definition.output_model.model_validate(output.model_dump())
        except BudgetExceeded as exc:
            self._audit(name, "budget_exceeded", {"kind": exc.kind})
            raise
        except ToolError as exc:
            self._audit(name, "refused", {"error": type(exc).__name__})
            raise
        except Exception as exc:
            self._audit(name, "failed", {"error": type(exc).__name__})
            raise ToolError(f"{name} failed: {type(exc).__name__}") from exc
        # GEN-131 choke point: no tool output may carry a living
        # name form to the LLM, whatever field it hides in.
        checked = definition.output_model.model_validate_json(
            self._redact_text(checked.model_dump_json())
        )
        if isinstance(checked, ExtractFieldsOutput):
            # Remember extraction provenance so propose_claim can
            # record prompt/model/skill even when the caller (a
            # tool-calling model) does not repeat it (auditability).
            payload_ref = getattr(validated, "evidence_ref", "")
            if payload_ref:
                self._extractions[str(payload_ref)] = {
                    "verdict": (
                        "contradicts" if checked.contradicts
                        else "supports" if checked.supports
                        else "neither"
                    ),
                    "prompt_version": checked.prompt_version,
                    "model": checked.model,
                    "skill_version": checked.skill_version,
                    "extraction_source": checked.extraction_source,
                }
        self._audit(name, "ok", self._audit_summary(name, checked))
        return checked

    def _audit(self, name: str, status: str, summary: dict[str, Any]) -> None:
        """One audit row per tool call, sanitised (GEN-093)."""
        after = {
            "tool": name,
            "status": status,
            "architecture": self.context.architecture,
            "skill": self.context.skill.audit_dict(),
            "budget": self.context.budget.to_dict(),
            **summary,
        }
        try:
            self.context.store.record_audit(
                action=f"tool:{name}",
                entity_type="tool_call",
                entity_id=name,
                after=after,
                actor=self.context.actor,
            )
        except Exception:  # audit must not mask the tool outcome
            logger.exception("tool audit write failed for %s", name)
        logger.info("tool %s %s %s", name, status, summary)

    @staticmethod
    def _audit_summary(name: str, output: BaseModel) -> dict[str, Any]:
        """Ids/counts/scores only — never text, never living names."""
        if isinstance(output, SearchSourceOutput):
            return {
                "results": len(output.results),
                "providers_searched": output.providers_searched,
                "provider_errors": sorted(output.provider_errors),
            }
        if isinstance(output, FetchEvidenceOutput):
            return {
                "evidence_ref": output.evidence_ref,
                "fetch_fallback": output.fetch_fallback,
            }
        if isinstance(output, ExtractFieldsOutput):
            return {
                "supports": output.supports,
                "contradicts": output.contradicts,
                "extraction_source": output.extraction_source,
                "verifier_accepted": bool(output.verifier.get("accepted")),
                "prompt_version": output.prompt_version,
                "model": output.model,
            }
        if isinstance(output, ScoreEvidenceOutput):
            return {"score_id": output.score_id, "score": output.score,
                    "band": output.band}
        if isinstance(output, ProposeClaimOutput):
            return {
                "status": output.status,
                "proposal_id": output.proposal_id,
                "finding_id": output.finding_id,
                "confidence": output.confidence,
            }
        if isinstance(output, CheckDuplicateOutput):
            pair = output.pair or {}
            return {
                "blocked": output.blocked,
                "recommendation": output.recommendation,
                "score": pair.get("score"),
                "judge_ran": output.judge_ran,
                "judge_refused": output.judge_refused,
            }
        if isinstance(output, GetPersonOutput):
            return {"person_id": output.person_id, "redacted": output.redacted}
        if isinstance(output, GetEvidenceStateOutput):
            return {
                "person_id": output.person_id,
                "distance": output.approved_evidence_distance,
                "pending_proposals": output.pending_proposals,
            }
        return {}

    # -- typed convenience wrappers ------------------------------------------

    def search_source(self, payload: SearchSourceInput) -> SearchSourceOutput:
        return cast(SearchSourceOutput, self.call("search_source", payload))

    def fetch_evidence(self, payload: FetchEvidenceInput) -> FetchEvidenceOutput:
        return cast(FetchEvidenceOutput, self.call("fetch_evidence", payload))

    def extract_fields(self, payload: ExtractFieldsInput) -> ExtractFieldsOutput:
        return cast(ExtractFieldsOutput, self.call("extract_fields", payload))

    def score_evidence(self, payload: ScoreEvidenceInput) -> ScoreEvidenceOutput:
        return cast(ScoreEvidenceOutput, self.call("score_evidence", payload))

    def propose_claim(self, payload: ProposeClaimInput) -> ProposeClaimOutput:
        return cast(ProposeClaimOutput, self.call("propose_claim", payload))

    def check_duplicate(self, payload: CheckDuplicateInput) -> CheckDuplicateOutput:
        return cast(CheckDuplicateOutput, self.call("check_duplicate", payload))

    def get_person(self, payload: GetPersonInput) -> GetPersonOutput:
        return cast(GetPersonOutput, self.call("get_person", payload))

    def get_evidence_state(
        self, payload: GetEvidenceStateInput
    ) -> GetEvidenceStateOutput:
        return cast(
            GetEvidenceStateOutput, self.call("get_evidence_state", payload)
        )

    # -- privacy helpers ------------------------------------------------------

    @property
    def _cutoff(self) -> int:
        return self.context.config.privacy.living_cutoff_years

    def _claims(self, person_id: str) -> list[Any]:
        return self.context.store.list_claims(
            subject_id=person_id, subject_kind="person"
        )

    @property
    def _include_living(self) -> bool:
        return self.context.config.privacy.include_living

    def _is_living(self, person: Person) -> bool:
        # Guard decision (Sprint 9): include_living on = no block.
        if self._include_living:
            return False
        return privacy_module.is_possibly_living(
            person, self._claims(person.id), cutoff_years=self._cutoff
        )

    def _require_person(self, person_id: str) -> Person:
        person = self.context.store.get_person(person_id)
        if person is None:
            raise ToolError(f"no such person: {person_id}")
        return person

    def _require_safe_person(self, person_id: str, action: str) -> Person:
        person = self._require_person(person_id)
        if self._is_living(person):
            raise ToolPrivacyError(
                f"person {person_id} is possibly living; {action} refused "
                "(living-person data never reaches adapters, tools, or the LLM)"
            )
        return person

    def _privacy_context(
        self,
    ) -> tuple[list[Person], dict[str, list[Any]], dict[str, list[str]]]:
        cached = self._privacy_cache
        if cached is None:
            store = self.context.store
            claims_by_person: dict[str, list[Any]] = {}
            for claim in store.list_claims(subject_kind="person"):
                claims_by_person.setdefault(claim.subject_id, []).append(claim)
            variants_by_person: dict[str, list[str]] = {}
            for variant in store.list_all_name_variants():
                variants_by_person.setdefault(variant.person_id, []).append(
                    variant.value_raw
                )
            cached = (store.list_persons(), claims_by_person, variants_by_person)
            self._privacy_cache = cached
        return cached

    def _text_names_living(self, text: str) -> bool:
        persons, claims, variants = self._privacy_context()
        return bool(privacy_module.living_names_in_text(
            text, persons, claims, cutoff_years=self._cutoff,
            variants_by_person=variants,
            include_living=self._include_living,
        ))

    def _redact_text(self, text: str) -> str:
        persons, claims, variants = self._privacy_context()
        return privacy_module.redact_living_names(
            text, persons, claims, cutoff_years=self._cutoff,
            variants_by_person=variants,
            include_living=self._include_living,
        )

    def _guard_query_text(self, *texts: str) -> None:
        # Joined, not per-field: a name split across fields
        # (names=["Living"], keywords=["Relative"]) must refuse.
        joined = " ".join(text for text in texts if text)
        if joined and self._text_names_living(joined):
            raise ToolPrivacyError(
                "search query names a possibly-living person; refused "
                "before any provider was called"
            )

    # -- search_source ---------------------------------------------------------

    def _register_result(
        self,
        provider: str,
        result: SearchResult,
        query: SearchQuery,
        payload: SearchSourceInput,
        *,
        from_cache: bool,
    ) -> SearchResultOut:
        digest = hashlib.sha256(
            json.dumps(result.to_dict(), sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        ref = f"{provider}:{digest}"
        # Full serialised result: source/place/url/notes can name
        # a living person just as title/snippet can (GEN-131).
        text = json.dumps(result.to_dict(), sort_keys=True, default=str)
        blocked = self._text_names_living(text)
        self._results[ref] = _ResultRecord(
            ref=ref, provider=provider, result=result, query=query,
            hypothesis_id=payload.hypothesis_id,
            person_id=payload.person_id, privacy_blocked=blocked,
        )
        if blocked:
            return SearchResultOut(
                result_ref=ref, provider=provider,
                privacy_blocked=True, from_cache=from_cache,
            )
        return SearchResultOut(
            result_ref=ref,
            provider=provider,
            title=result.title,
            source=result.source,
            date=result.date,
            place=result.place,
            snippet=result.snippet,
            external_id=result.external_id,
            url=result.url,
            record_type=result.record_type,
            source_type=result.source_type,
            direct=result.direct,
            person_name=result.person_name,
            relatives=list(result.relatives),
            claim=result.claim.to_dict() if result.claim else None,
            evidence_id=result.evidence_id,
            source_id=result.source_id,
            from_cache=from_cache,
        )

    def _search_one(
        self, adapter: SearchAdapter, query: SearchQuery
    ) -> tuple[list[SearchResult], bool]:
        """Cache/memo/rate-limit/back-off, mirroring the worker."""
        context = self.context
        assert context.cache is not None and context.rate_limiter is not None
        memo_key = "|".join([
            adapter.name, ",".join(query.names), ",".join(query.variants),
            query.place, query.event_type, ",".join(query.relatives),
            ",".join(query.keywords), query.father_name, query.mother_name,
        ])
        if memo_key in self._memo:
            return list(self._memo[memo_key]), True
        cached = context.cache.lookup(
            query, adapter.name,
            ttl_days=getattr(adapter, "cache_ttl_days", 0) or 0,
        )
        if cached is not None:
            results = [result_from_dict(item) for item in cached]
            self._memo[memo_key] = results
            return results, True
        context.budget.ensure_search_available()

        def _paced_search() -> list[SearchResult]:
            assert context.rate_limiter is not None
            context.rate_limiter.acquire(
                adapter.name,
                min_interval_seconds=adapter.rate_limit_seconds(),
            )
            return adapter.search(query)

        results = call_with_backoff(
            adapter.name, _paced_search, sleep=context.sleep
        )
        context.budget.consume_search()
        context.cache.record(query, adapter.name, results)
        self._memo[memo_key] = results
        return results, False

    def _search_source(self, payload: SearchSourceInput) -> SearchSourceOutput:
        if payload.person_id:
            self._require_safe_person(payload.person_id, "search")
        self._guard_query_text(
            *payload.names, *payload.variants, *payload.relatives,
            *payload.keywords, payload.father_name, payload.mother_name,
            payload.place, payload.date_range, payload.event_type,
        )
        query = SearchQuery(
            names=tuple(payload.names),
            variants=tuple(payload.variants),
            date_range=payload.date_range,
            place=payload.place,
            event_type=payload.event_type,
            relatives=tuple(payload.relatives),
            keywords=tuple(payload.keywords),
            father_name=payload.father_name,
            mother_name=payload.mother_name,
        )
        adapters = self.context.adapters
        if payload.provider:
            adapters = [a for a in adapters if a.name == payload.provider]
            if not adapters:
                raise ToolError(
                    f"provider {payload.provider!r} is not enabled/available; "
                    f"available: {[a.name for a in self.context.adapters]}"
                )
        output = SearchSourceOutput()
        for adapter in adapters:
            if adapter.name in self.context.blocked_adapters:
                output.providers_skipped.append(adapter.name)
                continue
            try:
                results, from_cache = self._search_one(adapter, query)
            except BudgetExceeded:
                if output.providers_searched or output.results:
                    output.provider_errors[adapter.name] = (
                        "search budget exhausted before this provider"
                    )
                    break
                raise
            except (AdapterBlockedError, AdapterError) as exc:
                logger.warning(
                    "tool search: adapter %s error, skipping: %s",
                    adapter.name, exc,
                )
                self.context.blocked_adapters.add(adapter.name)
                output.provider_errors[adapter.name] = type(exc).__name__
                continue
            output.providers_searched.append(adapter.name)
            for result in results:
                output.results.append(
                    self._register_result(
                        adapter.name, result, query, payload,
                        from_cache=from_cache,
                    )
                )
        output.searches_used = self.context.budget.searches
        return output

    # -- fetch_evidence ---------------------------------------------------------

    def _citation_for_result(
        self, record: _ResultRecord, *, quote: str = ""
    ) -> dict[str, Any]:
        result = record.result
        return {
            "source_title": result.source or result.title,
            "source_type": result.source_type or "unknown",
            "repository": "",
            "url_or_path": result.url,
            "external_id": result.external_id,
            "source_id": result.source_id,
            "evidence_id": result.evidence_id,
            "page": "",
            "quote": quote or result.snippet[:500],
            "notes": result.relevance_note,
        }

    def _fetch_evidence(self, payload: FetchEvidenceInput) -> FetchEvidenceOutput:
        if payload.evidence_id:
            return self._fetch_stored_evidence(payload.evidence_id)
        assert payload.result_ref is not None
        record = self._results.get(payload.result_ref)
        if record is None:
            raise ToolError(
                f"unknown result_ref {payload.result_ref!r}; "
                "search_source must return it in this task first"
            )
        if record.privacy_blocked:
            raise ToolPrivacyError(
                "result names a possibly-living person; fetch refused"
            )
        if record.ref in self._documents:
            doc = self._documents[record.ref]
            return FetchEvidenceOutput(
                evidence_ref=doc.ref, title=doc.title, source=doc.source,
                transcription=doc.text, citation=doc.citation,
                evidence_id=doc.evidence_id, source_id=doc.source_id,
                url=str(doc.citation.get("url_or_path") or ""),
                external_id=str(doc.citation.get("external_id") or ""),
            )
        result = record.result
        adapter = next(
            (a for a in self.context.adapters if a.name == record.provider),
            None,
        )
        fetch_id = result.evidence_id or result.external_id or result.url or result.title
        title, source = result.title, result.source or record.provider
        transcription = result.snippet or result.title
        repository, page, url = "", "", result.url
        external_id = result.external_id
        fallback, fetch_error = False, ""
        if adapter is not None and fetch_id:
            try:
                fetched = self._paced_fetch(adapter, fetch_id)
                title = fetched.title or title
                source = fetched.source or source
                transcription = fetched.transcription or transcription
                repository, page = fetched.repository, fetched.page
                url = fetched.url or url
                external_id = fetched.external_id or external_id
            except BudgetExceeded:
                raise
            except Exception as exc:  # adapter fetch failure: snippet or fail
                fetch_error = type(exc).__name__
                if not result.snippet:
                    raise ToolError(
                        f"fetch_evidence failed for {record.provider}: "
                        f"{type(exc).__name__}"
                    ) from exc
                fallback = True
                logger.warning(
                    "tool fetch: %s fetch failed (%s); using search snippet",
                    record.provider, exc,
                )
        if self._text_names_living(f"{title}\n{transcription}"):
            raise ToolPrivacyError(
                "fetched evidence names a possibly-living person; refused"
            )
        citation = self._citation_for_result(record, quote=transcription[:500])
        citation.update({
            "source_title": source or title,
            "repository": repository,
            "url_or_path": url,
            "external_id": external_id,
            "page": page,
        })
        doc = _DocumentRecord(
            ref=record.ref, title=title, source=source,
            text=transcription, citation=citation,
            result_ref=record.ref,
            evidence_id=result.evidence_id, source_id=result.source_id,
        )
        self._documents[doc.ref] = doc
        return FetchEvidenceOutput(
            evidence_ref=doc.ref, title=title, source=source,
            transcription=transcription, repository=repository, page=page,
            url=url, external_id=external_id,
            evidence_id=result.evidence_id, source_id=result.source_id,
            citation=citation, fetch_fallback=fallback,
            fetch_error=fetch_error,
        )

    def _paced_fetch(self, adapter: SearchAdapter, fetch_id: str) -> Any:
        """Provider fetch with pacing/back-off.

        Fetch is paced and backed off like search, but does not
        consume the search budget: the bound caps *searches*
        (SPEC §10.2), and a fetched document is cached in this
        registry so repeat fetches are free. Wall-clock still
        bounds the total work.
        """
        context = self.context
        assert context.rate_limiter is not None
        context.budget.check_wall_clock()

        def _fetch() -> list[Any]:
            assert context.rate_limiter is not None
            context.rate_limiter.acquire(
                adapter.name,
                min_interval_seconds=adapter.rate_limit_seconds(),
            )
            return [adapter.fetch(fetch_id)]

        return call_with_backoff(adapter.name, _fetch, sleep=context.sleep)[0]

    def _fetch_stored_evidence(self, evidence_id: str) -> FetchEvidenceOutput:
        store = self.context.store
        evidence = store.get_evidence(evidence_id)
        if evidence is None:
            raise ToolError(f"no such evidence: {evidence_id}")
        ref = f"evidence:{evidence_id}"
        if ref in self._documents:
            doc = self._documents[ref]
            return FetchEvidenceOutput(
                evidence_ref=ref, title=doc.title, source=doc.source,
                transcription=doc.text, citation=doc.citation,
                evidence_id=evidence_id, source_id=doc.source_id,
            )
        source = store.get_source(evidence.source_id)
        texts = [
            row.text or row.normalised_text
            for row in store.list_transcriptions(evidence.id)
        ]
        transcription = "\n\n".join(t for t in texts if t) or evidence.extracted_text
        title = source.title if source else evidence.original_filename
        if self._text_names_living(f"{title}\n{transcription}"):
            raise ToolPrivacyError(
                "stored evidence names a possibly-living person; refused"
            )
        citation = {
            "source_title": title,
            "source_type": source.type if source else "unknown",
            "repository": source.repository if source else "evidence vault",
            "url_or_path": source.url_or_path if source else "",
            "external_id": source.external_id if source else "",
            "source_id": evidence.source_id,
            "evidence_id": evidence.id,
            "page": "",
            "quote": transcription[:500],
            "notes": "",
        }
        doc = _DocumentRecord(
            ref=ref, title=title, source=title, text=transcription,
            citation=citation, evidence_id=evidence.id,
            source_id=evidence.source_id,
        )
        self._documents[ref] = doc
        return FetchEvidenceOutput(
            evidence_ref=ref, title=title, source=title,
            transcription=transcription,
            repository=str(citation["repository"]),
            url=str(citation["url_or_path"]),
            external_id=str(citation["external_id"]),
            evidence_id=evidence.id, source_id=evidence.source_id,
            citation=citation,
        )

    # -- get_person / get_evidence_state ----------------------------------------

    def _relatives(self, person: Person) -> list[RelativeOut]:
        store = self.context.store
        out: list[RelativeOut] = []
        seen: set[tuple[str, str]] = set()
        for membership in store.list_person_families(person.id):
            for other in store.list_family_members(membership.family_id):
                if other.person_id == person.id:
                    continue
                key = (other.person_id, other.role)
                if key in seen:
                    continue
                seen.add(key)
                relative = store.get_person(other.person_id)
                if relative is None:
                    continue
                living = self._is_living(relative)
                out.append(RelativeOut(
                    person_id=relative.id,
                    name="" if living else person_display_name(relative),
                    role=other.role,
                    possibly_living=living,
                ))
        return out

    def _get_person(self, payload: GetPersonInput) -> GetPersonOutput:
        person = self._require_person(payload.person_id)
        if self._is_living(person):
            return GetPersonOutput(
                person_id=person.id, possibly_living=True, redacted=True
            )
        store = self.context.store
        claims = [
            ClaimOut(
                id=claim.id,
                claim_type=claim.claim_type,
                value_raw=claim.value_raw,
                date_raw=claim.date_raw,
                place_raw=claim.place_raw,
                status=claim.status,
                confidence=claim.confidence,
                citation_count=len(store.list_citations(claim_id=claim.id)),
            )
            for claim in self._claims(person.id)
            if claim.status != "rejected"
        ]
        return GetPersonOutput(
            person_id=person.id,
            possibly_living=False,
            redacted=False,
            name=person_display_name(person),
            sex=person.sex,
            status=person.status,
            claims=claims,
            relatives=self._relatives(person),
            name_variants=[
                v.value_raw for v in store.list_name_variants(person.id)
            ],
        )

    def _get_evidence_state(
        self, payload: GetEvidenceStateInput
    ) -> GetEvidenceStateOutput:
        store = self.context.store
        task = None
        person_id = payload.person_id
        hypotheses: list[Hypothesis] = []
        if payload.task_id:
            task = store.get_research_task(payload.task_id)
            if task is None:
                raise ToolError(f"no such research task: {payload.task_id}")
            person_id = person_id or task.person_id
            hypotheses = store.list_hypotheses(task.id)
        output = GetEvidenceStateOutput(person_id=person_id)
        if task is not None:
            output.task = {
                "id": task.id, "type": task.type, "status": task.status,
                "priority": task.priority, "attempts": task.attempts,
                # due_note is free text; redact living names.
                "due_note": self._redact_text(task.due_note),
            }
            findings: dict[str, int] = {}
            for hypothesis in hypotheses:
                for finding in store.list_findings(hypothesis.id):
                    findings[finding.outcome] = findings.get(finding.outcome, 0) + 1
            output.hypotheses = [
                {"id": h.id, "statement": h.statement, "status": h.status,
                 "attempts": h.attempts}
                for h in hypotheses
                if not self._text_names_living(h.statement)
            ]
            output.findings_by_outcome = findings
        if person_id:
            person = self._require_person(person_id)
            output.possibly_living = self._is_living(person)
            if not output.possibly_living:
                claims = self._claims(person_id)
                approved = [
                    c for c in claims if c.status in ("approved", "preferred")
                ]
                sourced = [
                    c for c in approved if store.list_citations(claim_id=c.id)
                ]
                output.approved_claims = len(approved)
                output.sourced_approved_claims = len(sourced)
                output.unsourced_approved_claims = len(approved) - len(sourced)
                output.proposed_claims = len(
                    [c for c in claims if c.status == "proposed"]
                )
                distance = approved_evidence_distance(store, person_id)
                output.approved_evidence_distance = distance
                limit = self.context.config.research.max_steps_from_approved_evidence
                output.within_evidence_limit = (
                    distance is not None and distance <= limit
                )
                decay = self.context.config.research.evidence_decay_per_step
                output.decay_factor = (
                    decay**distance if distance is not None else 0.0
                )
                output.conflicts = [
                    conflict.describe()
                    for conflict in conflicts_module.detect_conflicts(store)
                    if conflict.subject_kind == "person"
                    and conflict.subject_id == person_id
                ]
            output.pending_proposals = len([
                p for p in store.list_proposals(status="pending")
                if review_module.proposal_person_id(store, p) == person_id
            ])
        return output

    # -- extract_fields -----------------------------------------------------------

    def _hypothesis_statement(self, payload: ExtractFieldsInput) -> str:
        if payload.hypothesis_statement:
            return payload.hypothesis_statement
        if payload.hypothesis_id:
            hypothesis = self.context.store.get_hypothesis(payload.hypothesis_id)
            if hypothesis is not None:
                return hypothesis.statement
        return ""

    def _extract_fields(self, payload: ExtractFieldsInput) -> ExtractFieldsOutput:
        person = self._require_safe_person(payload.person_id, "extraction")
        doc = self._documents.get(payload.evidence_ref)
        if doc is None:
            raise ToolError(
                f"unknown evidence_ref {payload.evidence_ref!r}; "
                "fetch_evidence must return it in this task first "
                "(extraction without a source document is refused, GEN-098)"
            )
        statement = self._hypothesis_statement(payload)
        self._guard_query_text(statement)
        skill_version = self.context.skill.version
        if self.context.llm_client is None:
            return self._typed_extraction(doc, skill_version)
        prompt = build_extract_prompt(
            hypothesis_statement=statement,
            person_name=person_display_name(person),
            claim_type=payload.claim_type,
            document_title=doc.title,
            document_text=doc.text,
        )
        model = llm_model_name(self.context.llm_client)
        last_error: Exception | None = None
        # Invalid JSON / invalid schema: retry once, then log the
        # failure and return a lead — never guess (GEN-094).
        for _attempt in range(2):
            self.context.budget.consume_llm_call()
            try:
                raw = self.context.llm_client.complete_json(
                    prompt, system=self.context.skill.system_prompt()
                )
                verdict = _ExtractionVerdict.model_validate(raw)
            except BudgetExceeded:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning("extract_fields LLM attempt failed: %s", exc)
                continue
            claim = verdict.claim
            verifier: dict[str, Any] = {"accepted": False, "reasons": []}
            if claim is not None:
                citation = dict(doc.citation)
                citation["quote"] = claim.quote
                result = verify_extracted_claim(
                    claim_type=claim.claim_type,
                    value_raw=claim.value_raw,
                    date_raw=claim.date_raw,
                    place_raw=claim.place_raw,
                    quote=claim.quote,
                    citation=citation,
                    source_text=f"{doc.title}\n{doc.text}",
                )
                verifier = result.to_dict()
                if not result.accepted:
                    logger.warning(
                        "extract_fields verifier rejected claim: %s",
                        result.reasons,
                    )
            return ExtractFieldsOutput(
                supports=verdict.supports,
                contradicts=verdict.contradicts,
                reason=verdict.reason,
                claim=claim,
                verifier=verifier,
                prompt_version=EXTRACT_FIELDS_PROMPT_VERSION,
                model=model,
                skill_version=skill_version,
                extraction_source="llm",
                llm_calls_used=self.context.budget.llm_calls,
            )
        return ExtractFieldsOutput(
            supports=False,
            contradicts=False,
            reason=(
                f"extraction failed after one retry ({last_error}); "
                "recorded as a lead, nothing guessed"
            ),
            claim=None,
            verifier={"accepted": False, "reasons": ["extraction failed"]},
            prompt_version=EXTRACT_FIELDS_PROMPT_VERSION,
            model=model,
            skill_version=skill_version,
            extraction_source="none",
            llm_calls_used=self.context.budget.llm_calls,
        )

    def _typed_extraction(
        self, doc: _DocumentRecord, skill_version: str
    ) -> ExtractFieldsOutput:
        """No LLM configured: typed adapter claim only, as a lead.

        Without a judge nothing is supported or proposed; the
        typed candidate is surfaced (and verified) for the record.
        """
        claim: ExtractedClaim | None = None
        verifier: dict[str, Any] = {"accepted": False, "reasons": []}
        record = self._results.get(doc.result_ref or "")
        if record is not None and record.result.claim is not None:
            candidate = record.result.claim
            quote = record.result.snippet[:500]
            try:
                claim = ExtractedClaim(
                    claim_type=cast(ClaimType, candidate.claim_type),
                    value_raw=candidate.value_raw,
                    date_raw=candidate.date_raw,
                    place_raw=candidate.place_raw,
                    quote=quote,
                )
            except Exception:
                claim = None
            if claim is not None:
                citation = dict(doc.citation)
                citation["quote"] = quote
                verifier = verify_extracted_claim(
                    claim_type=claim.claim_type,
                    value_raw=claim.value_raw,
                    date_raw=claim.date_raw,
                    place_raw=claim.place_raw,
                    quote=quote,
                    citation=citation,
                    source_text=f"{doc.title}\n{doc.text}",
                ).to_dict()
        return ExtractFieldsOutput(
            supports=False,
            contradicts=False,
            reason="no LLM configured; recorded as a lead",
            claim=claim,
            verifier=verifier,
            prompt_version=None,
            model="",
            skill_version=skill_version,
            extraction_source="typed_candidate" if claim else "none",
            llm_calls_used=self.context.budget.llm_calls,
        )

    # -- score_evidence -------------------------------------------------------------

    def _score_context(self, person: Person) -> tuple[list[str], list[str]]:
        store = self.context.store
        relative_names: list[str] = []
        known_places: list[str] = []
        for membership in store.list_person_families(person.id):
            for other in store.list_family_members(membership.family_id):
                if other.person_id == person.id:
                    continue
                relative = store.get_person(other.person_id)
                if relative is None or self._is_living(relative):
                    continue
                relative_names.append(person_display_name(relative))
                for claim in self._claims(relative.id):
                    if claim.place_raw:
                        known_places.append(claim.place_raw)
        for claim in self._claims(person.id):
            if claim.place_raw:
                known_places.append(claim.place_raw)
        return relative_names, known_places

    def _independent_sources(
        self, hypothesis_id: str | None, provider: str
    ) -> int:
        supporting: set[str] = {provider}
        if hypothesis_id:
            for finding in self.context.store.list_findings(hypothesis_id):
                if finding.outcome not in ("propose", "auto_add", "lead"):
                    continue
                try:
                    breakdown = json.loads(finding.score_breakdown_json or "{}")
                except json.JSONDecodeError:
                    continue
                adapter = breakdown.get("adapter")
                if isinstance(adapter, str) and adapter:
                    supporting.add(adapter)
        return len(supporting)

    def _score_evidence(self, payload: ScoreEvidenceInput) -> ScoreEvidenceOutput:
        person = self._require_safe_person(payload.person_id, "scoring")
        record = self._results.get(payload.result_ref)
        if record is None:
            raise ToolError(
                f"unknown result_ref {payload.result_ref!r}; "
                "search_source must return it in this task first"
            )
        if record.privacy_blocked:
            raise ToolPrivacyError(
                "result names a possibly-living person; scoring refused"
            )
        statement = payload.hypothesis_statement
        if not statement and payload.hypothesis_id:
            hypothesis = self.context.store.get_hypothesis(payload.hypothesis_id)
            statement = hypothesis.statement if hypothesis else ""
        relative_names, known_places = self._score_context(person)
        factors = derive_factors(
            record.result,
            hypothesis_statement=statement,
            person_name=person_display_name(person),
            relative_names=relative_names,
            known_places=known_places,
            independent_sources=self._independent_sources(
                payload.hypothesis_id, record.provider
            ),
        )
        if payload.verdict == "contradicts":
            factors = type(factors)(
                source_type=factors.source_type,
                independent_sources=factors.independent_sources,
                direct=factors.direct,
                consistent=False,
                contradiction=True,
                informant_quality=factors.informant_quality,
                corroboration=factors.corroboration,
            )
        scored = score_for_config(factors, self.context.config)
        digest = hashlib.sha256(json.dumps({
            "result_ref": payload.result_ref,
            "person_id": payload.person_id,
            "hypothesis_id": payload.hypothesis_id,
            "score": scored.score,
            "breakdown": scored.breakdown,
        }, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
        score_id = f"score:{digest}"
        self._scores[score_id] = _ScoreRecord(
            score_id=score_id, result_ref=payload.result_ref,
            person_id=payload.person_id,
            hypothesis_id=payload.hypothesis_id,
            score=scored.score, band=scored.band,
            breakdown=scored.breakdown,
        )
        return ScoreEvidenceOutput(
            score_id=score_id,
            score=scored.score,
            band=scored.band,
            method=scored.method,
            breakdown=scored.breakdown,
            factors={
                "source_type": factors.source_type,
                "independent_sources": factors.independent_sources,
                "direct": factors.direct,
                "consistent": factors.consistent,
                "contradiction": factors.contradiction,
                "informant_quality": factors.informant_quality,
                "corroboration": factors.corroboration,
            },
        )

    # -- propose_claim ---------------------------------------------------------------

    def _propose_claim(self, payload: ProposeClaimInput) -> ProposeClaimOutput:
        """Open a review proposal. The only claim-writing tool.

        Never adds/approves/merges. Requires: safe subject, a
        fetched source document, a registry-issued score at/above
        the propose threshold (unless a real conflict forces
        review), and a verifier-accepted claim with citation.
        """
        store = self.context.store
        self._require_safe_person(payload.person_id, "proposal")
        hypothesis = store.get_hypothesis(payload.hypothesis_id)
        if hypothesis is None:
            raise ToolError(f"no such hypothesis: {payload.hypothesis_id}")
        doc = self._documents.get(payload.source_ref)
        if doc is None:
            raise ToolError(
                f"unknown source_ref {payload.source_ref!r}; propose_claim "
                "only accepts claims citing a document fetch_evidence "
                "returned in this task (GEN-098)"
            )
        score = self._scores.get(payload.score_id)
        if score is None:
            raise ToolError(
                f"unknown score_id {payload.score_id!r}; scores come from "
                "score_evidence, never from the caller"
            )
        if score.person_id != payload.person_id:
            raise ToolError("score_id was issued for a different person")
        claim = payload.claim
        citation = dict(doc.citation)
        citation["quote"] = claim.quote
        verification = verify_extracted_claim(
            claim_type=claim.claim_type,
            value_raw=claim.value_raw,
            date_raw=claim.date_raw,
            place_raw=claim.place_raw,
            quote=claim.quote,
            citation=citation,
            source_text=f"{doc.title}\n{doc.text}",
        )
        if not verification.accepted:
            return ProposeClaimOutput(
                status="verification_failed",
                confidence=score.score,
                verifier=verification.to_dict(),
                reason="; ".join(verification.reasons),
            )
        conflict_forced = any(
            conflict.subject_kind == "person"
            and conflict.subject_id == payload.person_id
            and conflict.claim_type == claim.claim_type
            for conflict in conflicts_module.detect_conflicts(store)
        )
        threshold = self.context.config.research.propose_threshold
        if score.score < threshold and not conflict_forced:
            return ProposeClaimOutput(
                status="below_threshold",
                confidence=score.score,
                verifier=verification.to_dict(),
                reason=(
                    f"score {score.score} is below the propose threshold "
                    f"{threshold}; kept as a lead"
                ),
            )
        change: dict[str, Any] = {
            "action": "add_claim",
            "claim": {
                "subject_id": payload.person_id,
                "subject_kind": "person",
                "claim_type": claim.claim_type,
                "value_raw": claim.value_raw,
                "date_raw": claim.date_raw,
                "place_raw": claim.place_raw,
                "status": "proposed",
                "confidence": score.score,
            },
            "citation": citation,
        }
        for existing in self._claims(payload.person_id):
            if (
                existing.status in ("approved", "preferred")
                and existing.claim_type == claim.claim_type
                and existing.value_raw == claim.value_raw
                and existing.date_raw == claim.date_raw
                and existing.place_raw == claim.place_raw
            ):
                return ProposeClaimOutput(
                    status="already_approved",
                    confidence=score.score,
                    verifier=verification.to_dict(),
                    reason="this exact claim is already approved in the tree",
                )
        pending = review_module.find_proposal_with_change(
            store, change, status="pending"
        )
        record = self._results.get(doc.result_ref or "")
        breakdown: dict[str, Any] = {
            "query": record.query.primary_text if record else "",
            "adapter": record.provider if record else "evidence",
            "date_range": record.query.date_range if record else "",
            "scoring": score.breakdown,
            "judge": {
                **self._extractions.get(payload.source_ref, {}),
                **payload.judge,
            },
            "verifier": verification.to_dict(),
            "architecture": payload.architecture,
            "skill": self.context.skill.audit_dict(),
            "conflict_forced": conflict_forced,
        }
        summary = payload.summary or (
            f"[{breakdown['adapter']}] {doc.title} — proposed "
            f"{claim.claim_type} claim (score {score.score}, band {score.band})"
        )
        finding_id = payload.finding_id
        if finding_id is None:
            finding = store.add_finding(
                FindingCreate(
                    hypothesis_id=payload.hypothesis_id,
                    evidence_id=doc.evidence_id or None,
                    confidence=score.score,
                    outcome="propose",
                    summary=summary,
                    score_breakdown=breakdown,
                ),
                actor=self.context.actor,
            )
            finding_id = finding.id
        else:
            finding_row = store.get_finding(finding_id)
            if finding_row is None or finding_row.hypothesis_id != payload.hypothesis_id:
                raise ToolError(
                    f"finding {finding_id} does not belong to hypothesis "
                    f"{payload.hypothesis_id}"
                )
        if pending is not None:
            return ProposeClaimOutput(
                status="existing",
                proposal_id=pending.id,
                finding_id=finding_id,
                confidence=score.score,
                verifier=verification.to_dict(),
                reason="an identical proposal is already pending review",
            )
        try:
            proposal = review_module.propose_change(
                store, change, finding_id=finding_id,
                actor=self.context.actor,
            )
        except ValueError as exc:
            return ProposeClaimOutput(
                status="rejected",
                finding_id=finding_id,
                confidence=score.score,
                verifier=verification.to_dict(),
                reason=str(exc),
            )
        return ProposeClaimOutput(
            status="created",
            proposal_id=proposal.id,
            finding_id=finding_id,
            confidence=score.score,
            verifier=verification.to_dict(),
        )

    # -- check_duplicate ---------------------------------------------------------------

    def _check_duplicate(
        self, payload: CheckDuplicateInput
    ) -> CheckDuplicateOutput:
        config = self.context.config.duplicates
        output = CheckDuplicateOutput(
            merge_threshold=config.merge_threshold,
            review_threshold=config.review_threshold,
            skill_version=self.context.skill.version,
        )
        person_a = self._require_person(payload.person_a_id)
        person_b = self._require_person(payload.person_b_id)
        if person_a.id == person_b.id:
            output.blocked = True
            output.recommendation = "blocked"
            output.reason = "cannot check a person against themselves"
            return output
        if self._is_living(person_a) or self._is_living(person_b):
            output.blocked = True
            output.recommendation = "blocked"
            output.reason = (
                "one side of the pair is possibly living; duplicate "
                "check refused, no score computed"
            )
            return output
        pair = duplicates_module.score_pair(
            self.context.store, person_a.id, person_b.id,
            birth_year_window=config.birth_year_window,
        )
        judge_ran = False
        if (
            payload.use_judge
            and config.method in ("llm", "both")
            and self.context.llm_client is not None
        ):
            refusal = duplicates_module.judge_refusal_reason(
                self.context.store, pair, cutoff_years=self._cutoff,
                include_living=self._include_living,
            )
            if not refusal:
                self.context.budget.consume_llm_call()
                judge_ran = True
            pair = duplicates_module.judge_pair(
                self.context.store, pair, self.context.llm_client,
                cutoff_years=self._cutoff,
                system_prompt=self.context.skill.system_prompt(),
                include_living=self._include_living,
            )
        output.pair = pair.to_dict()
        output.judge_ran = judge_ran
        output.judge_refused = pair.judge_refused
        if pair.llm_verdict == "different":
            output.recommendation = "keep_separate"
            output.reason = pair.llm_justification
        elif pair.score >= config.review_threshold or pair.llm_verdict == "same":
            output.recommendation = "merge_proposal"
            output.reason = (
                f"fuzzy score {pair.score} at/above review threshold "
                f"{config.review_threshold}; human review decides"
            )
        else:
            output.recommendation = "review"
            output.reason = (
                f"fuzzy score {pair.score} below review threshold "
                f"{config.review_threshold}; no merge proposed"
            )
        return output

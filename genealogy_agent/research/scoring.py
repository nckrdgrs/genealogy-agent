"""Evidence scoring (GEN-060–063, SPEC §10.3, D6).

Both D6 methods are implemented and config-selectable
(``scoring.method: weighted | bayesian | both``). LLM-assigned
scoring is NOT the driver: the scorers are deterministic rules and
Bayesian math only. The LLM judge (Sprint 4a) decides *whether* a
record supports a hypothesis; the scorer decides *how much* that
support is worth.

**Weighted (GEN-060)** — six checkable factors, each normalised to
a 0–100 sub-score and combined by config weights
(``scoring.weights``):

- ``source_type`` — primary / original (100), derivative (60),
  authored (35).
- ``independence`` — how many independent sources agree: 1 → 40,
  2 → 75, 3+ → 100.
- ``directness`` — the record names the person + event directly
  (100) or only indirectly (40).
- ``consistency`` — dates/places/names agree within tolerance
  (100), disagree (30); a direct contradiction scores 0 here and
  the finding is recorded as disproven, never proposed on score.
- ``informant_quality`` — 0–1, from the record kind
  (primary 0.8, derivative 0.5, authored 0.35).
- ``corroboration`` — matching signals (date, place, relative),
  0–3, each worth a third of the factor.

**Bayesian (GEN-061)** — a prior (config ``bayesian_prior``,
default 0.5) updated by one likelihood ratio per evidence item.
The ratio comes from the source type (primary 4.0, derivative
2.0, authored 1.5) times a directness multiplier (direct 1.5,
indirect 0.75); a contradicting item uses ``bayesian_contradiction_lr``
(0.25). Posterior is computed in odds space, so the updates
compose coherently.

**Both-mode (GEN-062)** — the weighted score is the auditable
base; the Bayesian posterior is the corroboration update.
The final score is the weighted score, *unless* the Bayesian
score is lower by more than ``both_mode_divergence`` (default 20
points): then the finding is capped at the Bayesian score and the
breakdown records ``bayesian_cap: true``. Corroboration can only
temper the base when the evidence does not cohere — it never
silently inflates it. Both breakdowns are stored.

**Bands (GEN-063)** — from the research thresholds (all config):
``high`` ≥ auto-add threshold (85), ``medium`` ≥ propose
threshold (60), ``lead`` ≥ lead threshold (40), ``discard``
below that. The worker acts on the band: high proposes (or
auto-adds, only when auto-add is explicitly enabled), medium
proposes, lead is kept as a lead, discard is recorded and logged,
never proposed.

Every scored finding keeps its full breakdown in
``finding.score_breakdown_json`` under ``"scoring"``, so a score
can be recomputed from what is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from genealogy_agent.config import (
    SCORING_FACTOR_NAMES,
    AppConfig,
    ScoringConfig,
)
from genealogy_agent.research.adapters import SearchResult

__all__ = [
    "BANDS",
    "DEFAULT_WEIGHTS",
    "BayesianEvidence",
    "EvidenceFactors",
    "ScoreResult",
    "confidence_band",
    "derive_factors",
    "score_evidence",
]

BANDS = ("high", "medium", "lead", "discard")
Band = Literal["high", "medium", "lead", "discard"]

FACTOR_NAMES = SCORING_FACTOR_NAMES

DEFAULT_WEIGHTS: dict[str, int] = {
    "source_type": 25,
    "independence": 20,
    "directness": 20,
    "consistency": 15,
    "informant_quality": 10,
    "corroboration": 10,
}

_SOURCE_TYPE_SCORES = {"primary": 100, "derivative": 60, "authored": 35}

_PRIMARY_HINTS = (
    "register", "census", "certificate", "parish", "probate",
    "will", "deed", "birth record", "death record", "marriage record",
)
_DERIVATIVE_HINTS = ("index", "transcription", "abstract", "database")
_AUTHORED_HINTS = ("family tree", "genealogy", "book", "biography", "authored")


@dataclass(frozen=True)
class EvidenceFactors:
    """The six checkable factors for one piece of evidence."""

    source_type: Literal["primary", "derivative", "authored"] = "derivative"
    independent_sources: int = 1
    direct: bool = True
    consistent: bool = True
    contradiction: bool = False
    informant_quality: float = 0.5
    corroboration: int = 0


@dataclass(frozen=True)
class BayesianEvidence:
    """One update for the Bayesian scorer: a label and a likelihood ratio."""

    label: str
    likelihood_ratio: float


@dataclass(frozen=True)
class ScoreResult:
    """A scored finding: method, 0–100 score, band, full breakdown."""

    method: str
    score: int
    band: Band
    breakdown: dict[str, Any]


def confidence_band(
    score: int,
    *,
    auto_add_threshold: int = 85,
    propose_threshold: int = 60,
    lead_threshold: int = 40,
) -> Band:
    """Which action band a 0–100 score falls in (GEN-063)."""
    if score >= auto_add_threshold:
        return "high"
    if score >= propose_threshold:
        return "medium"
    if score >= lead_threshold:
        return "lead"
    return "discard"


def _clamp_score(value: float) -> int:
    return max(0, min(100, int(round(value))))


def _factor_subscores(factors: EvidenceFactors) -> dict[str, int]:
    """Each factor normalised to a 0–100 sub-score."""
    if factors.contradiction:
        consistency = 0
    elif factors.consistent:
        consistency = 100
    else:
        consistency = 30
    if factors.independent_sources <= 0:
        independence = 0
    elif factors.independent_sources == 1:
        independence = 40
    elif factors.independent_sources == 2:
        independence = 75
    else:
        independence = 100
    return {
        "source_type": _SOURCE_TYPE_SCORES[factors.source_type],
        "independence": independence,
        "directness": 100 if factors.direct else 40,
        "consistency": consistency,
        "informant_quality": _clamp_score(factors.informant_quality * 100),
        "corroboration": _clamp_score(min(factors.corroboration, 3) / 3 * 100),
    }


def weighted_score(
    factors: EvidenceFactors, weights: dict[str, int]
) -> tuple[int, dict[str, Any]]:
    """Deterministic weighted score + its audit breakdown."""
    subscores = _factor_subscores(factors)
    total_weight = sum(weights[name] for name in FACTOR_NAMES)
    if total_weight <= 0:
        raise ValueError("scoring weights must sum to more than 0")
    factor_rows: dict[str, Any] = {}
    total = 0.0
    for name in FACTOR_NAMES:
        weight = weights[name]
        contribution = weight * subscores[name]
        total += contribution
        factor_rows[name] = {
            "value": _factor_value(factors, name),
            "subscore": subscores[name],
            "weight": weight,
            "contribution": contribution,
        }
    score = _clamp_score(total / total_weight)
    breakdown = {
        "method": "weighted",
        "score": score,
        "weights_total": total_weight,
        "factors": factor_rows,
    }
    return score, breakdown


def _factor_value(factors: EvidenceFactors, name: str) -> Any:
    return {
        "source_type": factors.source_type,
        "independence": factors.independent_sources,
        "directness": factors.direct,
        "consistency": factors.consistent,
        "informant_quality": factors.informant_quality,
        "corroboration": factors.corroboration,
    }[name]


def _lr_for(factors: EvidenceFactors, config: ScoringConfig) -> float:
    """Likelihood ratio for one evidence item (GEN-061)."""
    base = {
        "primary": config.bayesian_lr_primary,
        "derivative": config.bayesian_lr_derivative,
        "authored": config.bayesian_lr_authored,
    }[factors.source_type]
    if factors.contradiction:
        return config.bayesian_contradiction_lr
    multiplier = (
        config.bayesian_direct_multiplier
        if factors.direct
        else config.bayesian_indirect_multiplier
    )
    return base * multiplier


def bayesian_items(
    factors: EvidenceFactors, config: ScoringConfig
) -> list[BayesianEvidence]:
    """The likelihood-ratio updates one evidence item contributes.

    One item per independent source that agrees, so corroboration
    across independent sources updates the posterior repeatedly
    (coherent corroboration); a single source updates once.
    """
    count = max(1, factors.independent_sources)
    return [
        BayesianEvidence(
            label=f"source {i + 1} ({factors.source_type})",
            likelihood_ratio=_lr_for(factors, config),
        )
        for i in range(count)
    ]


def bayesian_score(
    prior: float, items: list[BayesianEvidence]
) -> tuple[int, dict[str, Any]]:
    """Posterior from a prior + likelihood-ratio updates, in odds space."""
    if not 0.0 < prior < 1.0:
        raise ValueError("bayesian prior must be strictly between 0 and 1")
    odds = prior / (1.0 - prior)
    updates: list[dict[str, Any]] = []
    for item in items:
        if item.likelihood_ratio <= 0:
            raise ValueError("likelihood ratios must be positive")
        odds *= item.likelihood_ratio
        posterior = odds / (1.0 + odds)
        updates.append(
            {
                "label": item.label,
                "likelihood_ratio": item.likelihood_ratio,
                "posterior": round(posterior, 4),
            }
        )
    posterior = odds / (1.0 + odds)
    score = _clamp_score(posterior * 100)
    breakdown = {
        "method": "bayesian",
        "score": score,
        "prior": prior,
        "updates": updates,
        "posterior": round(posterior, 4),
    }
    return score, breakdown


def score_evidence(
    factors: EvidenceFactors,
    config: ScoringConfig,
    *,
    auto_add_threshold: int = 85,
    propose_threshold: int = 60,
    lead_threshold: int = 40,
) -> ScoreResult:
    """Score one evidence item with the configured method (GEN-062)."""
    method = config.method
    weighted, weighted_breakdown = weighted_score(factors, config.weights)
    bayesian, bayesian_breakdown = bayesian_score(
        config.bayesian_prior, bayesian_items(factors, config)
    )
    breakdown: dict[str, Any]
    if method == "weighted":
        score, breakdown = weighted, {"weighted": weighted_breakdown}
    elif method == "bayesian":
        score, breakdown = bayesian, {"bayesian": bayesian_breakdown}
    elif method == "both":
        score = weighted
        breakdown = {
            "weighted": weighted_breakdown,
            "bayesian": bayesian_breakdown,
            "bayesian_cap": False,
        }
        if bayesian < weighted - config.both_mode_divergence:
            score = bayesian
            breakdown["bayesian_cap"] = True
            breakdown["capped_from"] = weighted
    else:  # pragma: no cover — config validation forbids this
        raise ValueError(f"unknown scoring method: {method!r}")
    breakdown["method"] = method
    breakdown["score"] = score
    band = confidence_band(
        score,
        auto_add_threshold=auto_add_threshold,
        propose_threshold=propose_threshold,
        lead_threshold=lead_threshold,
    )
    breakdown["band"] = band
    return ScoreResult(method=method, score=score, band=band, breakdown=breakdown)


def _years_in(text: str) -> list[int]:
    # 1600s–2099. (An earlier pattern, ``1[678]``, silently missed
    # every 19xx year — the century genealogy cares about most.)
    return [int(y) for y in re.findall(r"\b((?:1[6789]|20)\d{2})\b", text)]


def _infer_source_type(result: SearchResult) -> Literal["primary", "derivative", "authored"]:
    """Source type: the adapter's typed value wins (GEN-154).

    Keyword inference over record type / title is only the fallback
    for adapters that do not know — real adapters state it.
    """
    if result.source_type is not None:
        return result.source_type
    haystack = f"{result.record_type} {result.title} {result.source}".lower()
    if any(hint in haystack for hint in _AUTHORED_HINTS):
        return "authored"
    if any(hint in haystack for hint in _PRIMARY_HINTS):
        return "primary"
    if any(hint in haystack for hint in _DERIVATIVE_HINTS):
        return "derivative"
    return "derivative"


def derive_factors(
    result: SearchResult,
    *,
    hypothesis_statement: str = "",
    person_name: str = "",
    relative_names: list[str] | None = None,
    known_places: list[str] | None = None,
    independent_sources: int = 1,
) -> EvidenceFactors:
    """Infer the six scoring factors for one search result.

    Deterministic and checkable. Typed adapter fields win wherever
    they exist (GEN-154): ``source_type`` and ``direct`` from the
    adapter, place/date from the result and its typed claim,
    relatives from the result's relative list. Inference from
    title/snippet text is only the fallback: directness from
    whether the person's name is in the record, consistency from
    whether the record's date/place conflicts with the hypothesis,
    corroboration from matching date, place, and relative signals.
    Unknowns default to the middle, never to the most favourable
    value.
    """
    text = f"{result.title} {result.snippet}".lower()
    source_type = _infer_source_type(result)
    if result.direct is not None:
        direct = result.direct
    elif person_name and result.person_name:
        direct = result.person_name.lower() == person_name.lower()
    elif person_name:
        direct = person_name.lower() in text
    else:
        direct = result.claim is not None
    statement_years = _years_in(hypothesis_statement)
    result_years = (
        _years_in(result.date)
        or _years_in(result.claim.date_raw if result.claim else "")
        or _years_in(result.title)
    )
    consistent = True
    date_matches = False
    if statement_years and result_years:
        low, high = min(statement_years), max(statement_years)
        if min(result_years) < low - 2 or max(result_years) > high + 2:
            consistent = False
        else:
            date_matches = True
    result_place = result.place or (
        result.claim.place_raw if result.claim is not None else ""
    )
    places = [p for p in (known_places or []) if p]
    place_matches = False
    if result_place and places:
        place_matches = any(
            p.lower() in result_place.lower() or result_place.lower() in p.lower()
            for p in places
        )
        if not place_matches:
            consistent = False
    relatives = [n for n in (relative_names or []) if n]
    if result.relatives:
        result_relatives = {r.lower() for r in result.relatives}
        relative_matches = any(n.lower() in result_relatives for n in relatives)
    else:
        relative_matches = any(n.lower() in text for n in relatives)
    corroboration = (
        (1 if date_matches else 0)
        + (1 if place_matches else 0)
        + (1 if relative_matches else 0)
    )
    informant_quality = {
        "primary": 0.8, "derivative": 0.5, "authored": 0.35,
    }[source_type]
    return EvidenceFactors(
        source_type=source_type,
        independent_sources=max(0, independent_sources),
        direct=direct,
        consistent=consistent,
        contradiction=False,
        informant_quality=informant_quality,
        corroboration=corroboration,
    )


def score_for_config(
    factors: EvidenceFactors, config: AppConfig
) -> ScoreResult:
    """Score with the app config's method and band thresholds."""
    research = config.research
    return score_evidence(
        factors,
        config.scoring,
        auto_add_threshold=research.auto_add_threshold,
        propose_threshold=research.propose_threshold,
        lead_threshold=research.lead_threshold,
    )

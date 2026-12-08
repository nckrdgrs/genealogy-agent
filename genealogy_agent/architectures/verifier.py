"""LLM-never-invents-facts verifier (GEN-098, SPEC §9.3).

The LLM is used to *read* a source document, never as a source of
fact itself. This verifier is the mechanical check behind that
rule, applied in the shared tool layer (``extract_fields`` and
``propose_claim``) so no architecture can bypass it:

- a citation is required, with a non-empty exact quote;
- the quote must appear in the source document text;
- every extracted date, place, and name/value token must appear
  in the source document — a hallucinated date (a year the
  document never states) fails verification;
- an empty source document verifies nothing.

Matching is normalised (case, punctuation, whitespace) but not
fuzzy: "close to what the document says" is exactly how invented
facts slip through. Qualifiers (``abt``/``bef``/``aft``) are the
extractor's uncertainty label and need not appear verbatim; the
year they qualify must.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "VerificationResult",
    "normalise_for_verification",
    "verify_extracted_claim",
]

_QUALIFIERS = {"abt", "about", "bef", "before", "aft", "after", "circa", "c"}
_MONTHS = {
    "jan", "january", "feb", "february", "mar", "march", "apr", "april",
    "may", "jun", "june", "jul", "july", "aug", "august", "sep", "sept",
    "september", "oct", "october", "nov", "november", "dec", "december",
}
_GENERIC_PLACE_TOKENS = {"county", "parish", "township", "city", "town", "village"}


def normalise_for_verification(text: str) -> str:
    """Lowercase, punctuation to spaces, whitespace collapsed."""
    lowered = text.lower().replace("’", "'")
    spaced = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", spaced).strip()


def _tokens(text: str) -> list[str]:
    return normalise_for_verification(text).split()


@dataclass(frozen=True)
class VerificationResult:
    """Verifier verdict: accepted, or the reasons it was not."""

    accepted: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {"accepted": self.accepted, "reasons": list(self.reasons)}


def _check_date(date_raw: str, source_norm: str, source_tokens: set[str]) -> list[str]:
    reasons: list[str] = []
    years = re.findall(r"\b((?:1[0-9]|20)\d{2})\b", date_raw)
    if date_raw.strip() and not years:
        # A date with no year (e.g. "12 March") cannot be checked
        # against the document mechanically; treat as unverifiable
        # rather than waving it through.
        reasons.append(f"date {date_raw!r} has no year to verify")
    for year in years:
        if year not in source_tokens:
            reasons.append(
                f"date year {year} does not appear in the source document"
            )
    for token in _tokens(date_raw):
        if token in _QUALIFIERS or token.isdigit():
            continue
        if token in _MONTHS and token not in source_tokens:
            # Accept a month abbreviation/full-name swap only when
            # some month word is present; otherwise it is invented.
            if not (source_tokens & _MONTHS):
                reasons.append(
                    f"date month {token!r} does not appear in the source document"
                )
    return reasons


def _check_tokens(
    label: str,
    value: str,
    source_norm: str,
    source_tokens: set[str],
    *,
    generic: frozenset[str] | set[str] = frozenset(),
) -> list[str]:
    if not value.strip():
        return []
    if normalise_for_verification(value) in source_norm:
        return []
    significant = [
        token
        for token in _tokens(value)
        if len(token) > 2 and token not in generic
    ]
    missing = [token for token in significant if token not in source_tokens]
    if missing:
        return [
            f"{label} token(s) {missing} do not appear in the source document"
        ]
    if not significant:
        return [f"{label} {value!r} is too short to verify"]
    return []


def verify_extracted_claim(
    *,
    claim_type: str,
    value_raw: str = "",
    date_raw: str = "",
    place_raw: str = "",
    quote: str = "",
    citation: dict[str, Any] | None = None,
    source_text: str = "",
) -> VerificationResult:
    """Verify one extracted claim against its source document.

    ``citation`` must identify a source (title, source id, or
    evidence id) and ``quote`` must be an exact excerpt of
    ``source_text``. Any failure rejects the claim; the caller
    records the reasons and proposes nothing.
    """
    reasons: list[str] = []
    if not claim_type.strip():
        reasons.append("claim_type is empty")
    if not (value_raw.strip() or date_raw.strip() or place_raw.strip()):
        reasons.append("claim has no value, date, or place to verify")
    if not source_text.strip():
        reasons.append("no source document text to verify against")
        return VerificationResult(False, tuple(reasons))
    citation = citation or {}
    identified = any(
        str(citation.get(key) or "").strip()
        for key in ("source_title", "source_id", "evidence_id", "url_or_path")
    )
    if not identified:
        reasons.append("claim has no citation identifying a source")
    source_norm = normalise_for_verification(source_text)
    source_tokens = set(source_norm.split())
    if not quote.strip():
        reasons.append("claim has no supporting quote from the source document")
    elif normalise_for_verification(quote) not in source_norm:
        reasons.append("supporting quote does not appear in the source document")
    reasons.extend(_check_date(date_raw, source_norm, source_tokens))
    reasons.extend(
        _check_tokens(
            "place", place_raw, source_norm, source_tokens,
            generic=_GENERIC_PLACE_TOKENS,
        )
    )
    reasons.extend(_check_tokens("value", value_raw, source_norm, source_tokens))
    return VerificationResult(not reasons, tuple(reasons))

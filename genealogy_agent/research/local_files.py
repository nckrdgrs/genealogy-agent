"""Local-files adapter (GEN-081): own evidence first, no network.

Searches the evidence vault — imported documents and their
transcriptions — by name, date, and place. Always available; the
worker queries it first (registry order) so the owner's own
documents are used before any external provider is asked.

Matching is deliberately simple and explainable (no embeddings, no
invented relevance): a document must mention the searched surname
(or full name) in its title, filename, extracted text, or a
transcription; place, year, relative, and event-term matches raise
its rank. The snippet is the text around the first name match.
A claim candidate is only implied when the query's event type is
known AND a year appears in the matched text — the document
mentioning a person is not, by itself, a birth/death fact.

Results carry ``evidence_id``/``source_id`` so findings and the
eventual citation point at the exact vault bytes (hash-verified
on read, GEN-013). Source type is ``derivative`` unless the
source row says otherwise: an imported transcription/index is not
the original record, and scoring must not pretend it is.
"""

from __future__ import annotations

import re

from genealogy_agent.research.adapters import (
    AdapterError,
    ClaimCandidate,
    FetchedEvidence,
    SearchQuery,
    SearchResult,
    SourceType,
)
from genealogy_agent.tree.store import TreeStore

__all__ = ["LocalFilesAdapter"]

_YEAR_RE = re.compile(r"\b((?:1[6789]|20)\d{2})\b")
_CLAIM_EVENT_TYPES = frozenset(
    {"birth", "death", "marriage", "burial", "baptism", "residence"}
)
_SOURCE_TYPE_MAP: dict[str, SourceType] = {
    "primary": "primary",
    "derivative": "derivative",
    "authored": "authored",
}


def _snippet_around(text: str, needle: str, *, width: int = 140) -> str:
    """Text around the first (case-insensitive) match of ``needle``."""
    collapsed = " ".join(text.split())
    index = collapsed.lower().find(needle.lower()) if needle else -1
    if index < 0:
        return collapsed[: width * 2]
    start = max(0, index - width)
    end = min(len(collapsed), index + len(needle) + width)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(collapsed) else ""
    return f"{prefix}{collapsed[start:end]}{suffix}"


class LocalFilesAdapter:
    """Search the evidence vault (GEN-081)."""

    name = "local_files"
    cache_ttl_days = 0  # imports change the vault; same-day only

    def __init__(
        self,
        store: TreeStore,
        *,
        max_results: int = 10,
        min_interval_seconds: float = 0.0,
    ) -> None:
        self.store = store
        self.max_results = max(1, max_results)
        self._min_interval = min_interval_seconds

    def rate_limit_seconds(self) -> float:
        return self._min_interval

    def search(self, query: SearchQuery) -> list[SearchResult]:
        names = [n for n in (*query.names, *query.variants) if n.strip()]
        surnames = {
            name.split()[-1].lower() for name in names if name.split()
        }
        years = set(_YEAR_RE.findall(query.date_range))
        place = query.place.strip().lower()
        relatives = [r.lower() for r in query.relatives if r.strip()]
        event = query.event_type.strip().lower()

        sources = {s.id: s for s in self.store.list_sources()}
        transcriptions: dict[str, list[str]] = {}
        for row in self.store.list_transcriptions():
            text = row.text or row.normalised_text
            if text:
                transcriptions.setdefault(row.evidence_id, []).append(text)

        scored: list[tuple[int, SearchResult]] = []
        for evidence in self.store.list_evidence():
            source = sources.get(evidence.source_id)
            title = source.title if source else evidence.original_filename
            body_parts = [
                title,
                evidence.original_filename,
                evidence.extracted_text,
                *transcriptions.get(evidence.id, []),
            ]
            body = "\n".join(part for part in body_parts if part)
            haystack = body.lower()
            if not haystack.strip():
                continue

            full_name_hit = next(
                (n for n in names if n.lower() in haystack), ""
            )
            surname_hit = next(
                (s for s in surnames if s in haystack), ""
            )
            if names and not (full_name_hit or surname_hit):
                continue
            if not names and not (
                place and place in haystack
            ) and not any(
                keyword.lower() in haystack for keyword in query.keywords
            ):
                continue

            score = 0
            if full_name_hit:
                score += 4
            elif surname_hit:
                score += 2
            place_hit = bool(place and place in haystack)
            if place_hit:
                score += 2
            year_hits = [y for y in years if y in haystack]
            if year_hits:
                score += 2
            relative_hits = [r for r in relatives if r in haystack]
            score += min(len(relative_hits), 2)
            if event and event in haystack:
                score += 1

            needle = full_name_hit or surname_hit or place
            snippet = _snippet_around(body, needle)
            claim = None
            if event in _CLAIM_EVENT_TYPES:
                snippet_years = _YEAR_RE.findall(snippet) or year_hits
                if snippet_years:
                    claim = ClaimCandidate(
                        claim_type=event,
                        date_raw=snippet_years[0],
                        place_raw=query.place if place_hit else "",
                    )
            source_type = _SOURCE_TYPE_MAP.get(
                (source.type if source else "").lower(), "derivative"
            )
            scored.append(
                (
                    score,
                    SearchResult(
                        title=title or evidence.original_filename,
                        source=title,
                        date=year_hits[0] if year_hits else "",
                        place=query.place if place_hit else "",
                        snippet=snippet,
                        external_id=evidence.id,
                        url=source.url_or_path if source else "",
                        relevance_note=(
                            "local document in the evidence vault "
                            f"(match score {score}); cited to the "
                            "stored file, hash-verified on read"
                        ),
                        record_type="local document",
                        source_type=source_type,
                        direct=bool(full_name_hit),
                        person_name=names[0] if names else "",
                        relatives=tuple(
                            r for r in query.relatives
                            if r.lower() in relative_hits
                        ),
                        claim=claim,
                        evidence_id=evidence.id,
                        source_id=evidence.source_id,
                    ),
                )
            )
        scored.sort(key=lambda item: (-item[0], item[1].title))
        return [result for _, result in scored[: self.max_results]]

    def fetch(self, result_id: str) -> FetchedEvidence:
        """Full transcription for one vault evidence id."""
        evidence = self.store.get_evidence(result_id)
        if evidence is None:
            raise AdapterError(
                self.name, f"no local evidence with id {result_id!r}",
                status=404,
            )
        source = self.store.get_source(evidence.source_id)
        texts = [
            row.text or row.normalised_text
            for row in self.store.list_transcriptions(evidence.id)
        ]
        transcription = "\n\n".join(t for t in texts if t) or evidence.extracted_text
        return FetchedEvidence(
            result_id=result_id,
            title=(source.title if source else evidence.original_filename),
            source=(source.title if source else self.name),
            transcription=transcription,
            repository=(source.repository if source else "evidence vault"),
            url=(source.url_or_path if source else ""),
            external_id=evidence.id,
        )

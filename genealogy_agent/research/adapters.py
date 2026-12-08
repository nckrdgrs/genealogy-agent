"""Source adapters (GEN-154, SPEC §11 — GEN-080 pulled forward).

An adapter is one source the worker can search. The interface is
the SPEC §11 shape, made real in Sprint 4d (halftime hardening)
before three real adapters (Sprint 5: local files, FamilySearch,
public archives) are built on it:

- :class:`SearchQuery` — structured: names + variants, date range,
  place, event type, relatives, keywords. Not a bare string.
- :class:`SearchResult` — typed: title, source, date, place,
  snippet, external id, url, relevance note, plus the typed
  scoring/claim fields (``source_type``, ``direct``,
  ``person_name``, ``relatives``, and a :class:`ClaimCandidate`).
  The old untyped ``fields`` dict is gone: it was the claim source,
  and keyword-sniffing it would have mis-scored real records.
- :meth:`SourceAdapter.fetch` — full evidence for one result
  (:class:`FetchedEvidence`: transcription + citation fields).
- :meth:`SourceAdapter.rate_limit_seconds` — the adapter's own
  minimum interval between calls; the worker's limiter honours the
  larger of this and ``research.rate_limit_seconds``.

Real adapters arrive in Sprint 5. Until then the worker runs
against :class:`MockAdapter`, which returns canned results — the
worker, its bounds, the cache, and the rate limiter are all real;
only the source is fake. :data:`IMPLEMENTED_SOURCES` says which
configured sources actually exist, so ``genealogy status`` can
distinguish configured from implemented (GEN-159).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

__all__ = [
    "IMPLEMENTED_SOURCES",
    "AdapterBlockedError",
    "AdapterError",
    "AdapterRateLimited",
    "ClaimCandidate",
    "FetchedEvidence",
    "MockAdapter",
    "SearchAdapter",
    "SearchQuery",
    "SearchResult",
    "SourceAdapter",
    "SourceType",
]

SourceType = Literal["primary", "derivative", "authored"]

# Which configured sources have a real adapter behind them.
# ``mock`` is the only implemented source until Sprint 5; the
# config toggles (familysearch / local_files / public_archives)
# are configuration for adapters that do not exist yet, and status
# output must say so (GEN-159).
IMPLEMENTED_SOURCES: dict[str, bool] = {
    "familysearch": False,
    "local_files": False,
    "public_archives": False,
    "mock": True,
}


@dataclass(frozen=True)
class SearchQuery:
    """One structured search (SPEC §11).

    ``names`` are the person's names as stored; ``variants`` are the
    search variants actually tried (GEN-042), one query per variant
    in the worker. ``relatives`` carries family-member names for
    corroboration — the worker filters possibly-living relatives
    out before building the query (GEN-153), so an adapter never
    receives living-person data. ``keywords`` is free text (e.g.
    the hypothesis statement) for adapters that support it.
    """

    names: tuple[str, ...] = ()
    variants: tuple[str, ...] = ()
    date_range: str = ""
    place: str = ""
    event_type: str = ""
    relatives: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()

    @property
    def primary_text(self) -> str:
        """The main search text: first variant, else first name."""
        if self.variants:
            return self.variants[0]
        if self.names:
            return self.names[0]
        return " ".join(self.keywords)

    def cache_key_text(self) -> str:
        """Stable serialisation for the search cache key (GEN-049).

        The structured identity of the search — names, variants,
        place, event type, relatives, keywords — so two searches
        that differ in those do not collide. ``date_range`` is
        deliberately excluded: it is derived per hypothesis, and
        keying on it would make every hypothesis re-search the
        same name variants and burn the per-task search bound
        (pre-4d behaviour: the cache key was the variant string,
        date range was never keyed). Sprint 5 real adapters may
        revisit this if a source's results truly differ by range.
        """
        return json.dumps(
            {
                "names": list(self.names),
                "variants": list(self.variants),
                "place": self.place,
                "event_type": self.event_type,
                "relatives": list(self.relatives),
                "keywords": list(self.keywords),
            },
            sort_keys=True,
        )

    def match_text(self) -> str:
        """Lowercased text a substring-matching adapter searches in."""
        parts = [
            *self.names,
            *self.variants,
            self.place,
            self.event_type,
            *self.relatives,
            *self.keywords,
        ]
        return " ".join(p for p in parts if p).lower()


@dataclass(frozen=True)
class ClaimCandidate:
    """The claim one result implies, typed (GEN-154).

    Replaces the old untyped ``fields`` dict as the claim source:
    the worker turns this into an ``add_claim`` proposal verbatim.
    """

    claim_type: str
    value_raw: str = ""
    date_raw: str = ""
    place_raw: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "claim_type": self.claim_type,
            "value_raw": self.value_raw,
            "date_raw": self.date_raw,
            "place_raw": self.place_raw,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ClaimCandidate:
        return cls(
            claim_type=str(data.get("claim_type", "")),
            value_raw=str(data.get("value_raw", "")),
            date_raw=str(data.get("date_raw", "")),
            place_raw=str(data.get("place_raw", "")),
        )


@dataclass(frozen=True)
class SearchResult:
    """One record returned by an adapter (SPEC §11, typed).

    ``source_type`` / ``direct`` are the adapter's own assessment
    when it knows (a parish register is primary; a record naming
    the person + event is direct). ``None``/empty means "adapter
    does not know" and scoring falls back to inference — typed
    data wins over keyword-sniffing wherever it exists (GEN-154).
    """

    title: str
    source: str = ""
    date: str = ""
    place: str = ""
    snippet: str = ""
    external_id: str = ""
    url: str = ""
    relevance_note: str = ""
    record_type: str = ""
    source_type: SourceType | None = None
    direct: bool | None = None
    person_name: str = ""
    relatives: tuple[str, ...] = ()
    claim: ClaimCandidate | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialisable form for the search cache."""
        return {
            "title": self.title,
            "source": self.source,
            "date": self.date,
            "place": self.place,
            "snippet": self.snippet,
            "external_id": self.external_id,
            "url": self.url,
            "relevance_note": self.relevance_note,
            "record_type": self.record_type,
            "source_type": self.source_type,
            "direct": self.direct,
            "person_name": self.person_name,
            "relatives": list(self.relatives),
            "claim": self.claim.to_dict() if self.claim is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchResult:
        """Rebuild from the cache form.

        Also accepts the pre-4d cache shape (``fields`` dict) so a
        cache row written by Sprint 4a–4c still reads: the typed
        claim is recovered from ``fields`` instead of being lost.
        """
        claim_data = data.get("claim")
        claim: ClaimCandidate | None = None
        if isinstance(claim_data, dict) and claim_data.get("claim_type"):
            claim = ClaimCandidate.from_dict(claim_data)
        else:
            legacy = data.get("fields")
            if isinstance(legacy, dict) and legacy.get("claim_type"):
                claim = ClaimCandidate.from_dict(legacy)
        source_type = data.get("source_type")
        if source_type not in ("primary", "derivative", "authored"):
            source_type = None
        direct = data.get("direct")
        place = str(data.get("place", "") or "")
        if not place and claim is not None:
            place = claim.place_raw
        return cls(
            title=str(data.get("title", "")),
            source=str(data.get("source", "")),
            date=str(data.get("date", "") or (claim.date_raw if claim else "")),
            place=place,
            snippet=str(data.get("snippet", "")),
            external_id=str(data.get("external_id", "")),
            url=str(data.get("url", "")),
            relevance_note=str(data.get("relevance_note", "")),
            record_type=str(data.get("record_type", "")),
            source_type=source_type,
            direct=direct if isinstance(direct, bool) else None,
            person_name=str(data.get("person_name", "")),
            relatives=tuple(str(r) for r in data.get("relatives") or ()),
            claim=claim,
        )


@dataclass(frozen=True)
class FetchedEvidence:
    """Full evidence for one result (SPEC §11 ``fetch``).

    The transcription plus the citation fields a source/citation
    row needs. Sprint 5 adapters return real transcriptions; the
    mock synthesises one from its canned result.
    """

    result_id: str
    title: str
    source: str = ""
    transcription: str = ""
    repository: str = ""
    page: str = ""
    url: str = ""
    external_id: str = ""


class AdapterError(Exception):
    """An adapter call failed; ``status`` is the HTTP-like status."""

    def __init__(self, adapter: str, message: str, *, status: int = 0):
        super().__init__(message)
        self.adapter = adapter
        self.status = status


class AdapterRateLimited(AdapterError):
    """The adapter answered 429 — back off, do not hammer it."""

    def __init__(self, adapter: str, message: str = "rate limited"):
        super().__init__(adapter, message, status=429)


class AdapterBlockedError(AdapterError):
    """Retries are exhausted: the adapter is blocked for this run."""

    def __init__(self, adapter: str, message: str = "adapter blocked"):
        super().__init__(adapter, message, status=0)


class SourceAdapter(Protocol):
    """One searchable source (SPEC §11)."""

    name: str

    def search(self, query: SearchQuery) -> list[SearchResult]:
        """Search; may raise :class:`AdapterError` (429 / 5xx)."""
        ...

    def fetch(self, result_id: str) -> FetchedEvidence:
        """Full evidence for one result id from a previous search."""
        ...

    def rate_limit_seconds(self) -> float:
        """Minimum seconds between calls to this adapter."""
        ...


# Pre-4d name, kept as an alias so older imports keep working.
SearchAdapter = SourceAdapter


@dataclass
class MockAdapter:
    """A canned adapter for tests and the Sprint 4 worker.

    ``responses`` maps a case-insensitive substring to the results
    returned for any query whose match text contains it.
    ``fail_on`` maps a substring to an exception to raise instead —
    used to test back-off and blocked-source handling.
    """

    responses: dict[str, list[SearchResult]] = field(default_factory=dict)
    fail_on: dict[str, Exception] = field(default_factory=dict)
    min_interval_seconds: float = 0.0
    name: str = "mock"
    calls: list[SearchQuery] = field(default_factory=list)

    def __init__(
        self,
        responses: dict[str, list[SearchResult]] | None = None,
        *,
        fail_on: dict[str, Exception] | None = None,
        min_interval_seconds: float = 0.0,
    ) -> None:
        self.responses = responses or {}
        self.fail_on = fail_on or {}
        self.min_interval_seconds = min_interval_seconds
        self.calls = []

    def search(self, query: SearchQuery) -> list[SearchResult]:
        self.calls.append(query)
        haystack = query.match_text()
        for needle, error in self.fail_on.items():
            if needle.lower() in haystack:
                raise error
        found: list[SearchResult] = []
        for needle, results in self.responses.items():
            if needle.lower() in haystack:
                found.extend(results)
        return found

    def fetch(self, result_id: str) -> FetchedEvidence:
        """Evidence for a canned result, by external id, url, or title."""
        for results in self.responses.values():
            for result in results:
                if result_id in (result.external_id, result.url, result.title):
                    return FetchedEvidence(
                        result_id=result_id,
                        title=result.title,
                        source=result.source or self.name,
                        transcription=result.snippet or result.title,
                        url=result.url,
                        external_id=result.external_id,
                    )
        raise AdapterError(
            self.name, f"no mock result with id {result_id!r}", status=404
        )

    def rate_limit_seconds(self) -> float:
        return self.min_interval_seconds

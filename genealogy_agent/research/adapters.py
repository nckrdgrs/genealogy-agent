"""Search adapters (GEN-048, SPEC §11).

An adapter is one source the worker can search: it takes a query
and returns records. The interface is deliberately small so real
adapters (Sprint 5: FamilySearch, archives, local files) can plug
in behind it without the worker changing.

Real adapters arrive in Sprint 5. Until then the worker runs
against :class:`MockAdapter`, which returns canned results — the
worker, its bounds, the cache, and the rate limiter are all real;
only the source is fake.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

__all__ = [
    "AdapterBlockedError",
    "AdapterError",
    "AdapterRateLimited",
    "MockAdapter",
    "SearchAdapter",
    "SearchResult",
]


@dataclass(frozen=True)
class SearchResult:
    """One record returned by an adapter."""

    title: str
    url: str = ""
    snippet: str = ""
    date: str = ""
    record_type: str = ""
    # Structured fields the worker can turn into a claim, e.g.
    # {"claim_type": "birth", "date_raw": "1842", "place_raw": "Millbrook"}.
    fields: dict[str, Any] = field(default_factory=dict)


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


class SearchAdapter(Protocol):
    """One searchable source."""

    name: str

    def search(
        self, query: str, *, date_range: str = ""
    ) -> list[SearchResult]:
        """Search; may raise :class:`AdapterError` (429 / 5xx)."""
        ...


class MockAdapter:
    """A canned adapter for tests and the Sprint 4 worker.

    ``responses`` maps a case-insensitive query substring to the
    results returned for any query containing it. ``fail_on`` maps
    a substring to an exception to raise instead — used to test
    back-off and blocked-source handling.
    """

    name = "mock"

    def __init__(
        self,
        responses: dict[str, list[SearchResult]] | None = None,
        *,
        fail_on: dict[str, Exception] | None = None,
    ) -> None:
        self._responses = responses or {}
        self._fail_on = fail_on or {}
        self.calls: list[str] = []

    def search(
        self, query: str, *, date_range: str = ""
    ) -> list[SearchResult]:
        self.calls.append(query)
        lowered = query.lower()
        for needle, error in self._fail_on.items():
            if needle.lower() in lowered:
                raise error
        found: list[SearchResult] = []
        for needle, results in self._responses.items():
            if needle.lower() in lowered:
                found.extend(results)
        return found

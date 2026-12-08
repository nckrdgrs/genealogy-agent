"""Search cache & rate limiting (GEN-049, SPEC §10.2).

- **Cache**: key = ``query + adapter + date`` (the date is the day
  the search ran, so a new day re-queries). A hit never re-queries
  the adapter and does not consume the worker's per-task search
  budget — the budget limits external calls, and a cached answer
  costs none.
- **Rate limiting**: at most 1 request per
  ``research.rate_limit_seconds`` (default 2 s) per adapter.
- **Back-off**: on 429 / 5xx the call is retried with exponential
  back-off (1 s, 2 s, 4 s …). When retries are exhausted the
  adapter is blocked for the rest of the run: the worker logs it
  and skips that adapter instead of retrying aggressively.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from genealogy_agent.research.adapters import (
    AdapterBlockedError,
    AdapterError,
    SearchResult,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "RateLimiter",
    "SearchCacheStore",
    "cache_key",
    "call_with_backoff",
    "result_from_dict",
]

logger = logging.getLogger(__name__)

MAX_BACKOFF_ATTEMPTS = 3


def cache_key(query: str, adapter: str, on_date: str) -> tuple[str, str, str]:
    """The cache key: query + adapter + date."""
    return (query, adapter, on_date)


@dataclass
class SearchCacheStore:
    """The ``search_cache`` table, behind a small API."""

    store: TreeStore

    def lookup(
        self, query: str, adapter: str, *, on_date: str | None = None
    ) -> list[dict[str, Any]] | None:
        """Cached results for this key, or ``None`` on a miss."""
        day = on_date or date.today().isoformat()
        payload = self.store.lookup_search_cache(query, adapter, day)
        if payload is None:
            return None
        return list(json.loads(payload))

    def record(
        self,
        query: str,
        adapter: str,
        results: list[SearchResult],
        *,
        on_date: str | None = None,
    ) -> None:
        """Cache one adapter response (insert or replace the day's row)."""
        day = on_date or date.today().isoformat()
        payload = json.dumps([_result_to_dict(r) for r in results], sort_keys=True)
        self.store.record_search_cache(query, adapter, day, payload)


def _result_to_dict(result: SearchResult) -> dict[str, Any]:
    return {
        "title": result.title,
        "url": result.url,
        "snippet": result.snippet,
        "date": result.date,
        "record_type": result.record_type,
        "fields": dict(result.fields),
    }


def result_from_dict(data: dict[str, Any]) -> SearchResult:
    return SearchResult(
        title=str(data.get("title", "")),
        url=str(data.get("url", "")),
        snippet=str(data.get("snippet", "")),
        date=str(data.get("date", "")),
        record_type=str(data.get("record_type", "")),
        fields=dict(data.get("fields") or {}),
    )


@dataclass
class RateLimiter:
    """At most 1 request per interval, per adapter (GEN-049).

    ``monotonic`` and ``sleep`` are injectable so tests can prove
    the limit without waiting real seconds.
    """

    min_interval_seconds: float = 2.0
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _last_call: dict[str, float] = field(default_factory=dict)

    def acquire(self, adapter: str) -> float:
        """Wait until this adapter may be called again.

        Returns the seconds waited (0.0 when no wait was needed).
        """
        now = self.monotonic()
        last = self._last_call.get(adapter)
        if last is None:
            self._last_call[adapter] = now
            return 0.0
        wait = self.min_interval_seconds - (now - last)
        if wait > 0:
            self.sleep(wait)
            now = self.monotonic()
        self._last_call[adapter] = now
        return max(0.0, wait)


def call_with_backoff(
    adapter: str,
    fn: Callable[[], list[SearchResult]],
    *,
    max_attempts: int = MAX_BACKOFF_ATTEMPTS,
    base_delay_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> list[SearchResult]:
    """Call an adapter with exponential back-off on 429 / 5xx.

    Retries ``max_attempts`` times total, waiting
    ``base * 2**n`` seconds between attempts. Other errors are
    raised immediately. When retries are exhausted, raises
    :class:`AdapterBlockedError` — the caller logs it and skips
    that adapter for the rest of the run.
    """
    last_error: AdapterError | None = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except AdapterError as exc:
            retryable = exc.status == 429 or exc.status >= 500
            if not retryable:
                raise
            last_error = exc
            logger.warning(
                "adapter %s failed (%s), attempt %d/%d",
                adapter, exc, attempt + 1, max_attempts,
            )
            if attempt + 1 < max_attempts:
                sleep(base_delay_seconds * (2**attempt))
    assert last_error is not None  # max_attempts >= 1 by construction
    raise AdapterBlockedError(
        adapter,
        f"adapter {adapter} blocked after {max_attempts} attempts: {last_error}",
    ) from last_error

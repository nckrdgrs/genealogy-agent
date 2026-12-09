"""Search cache & rate limiting (GEN-049, SPEC §10.2).

- **Cache**: key = ``query + adapter + date`` (the date is the day
  the search ran). A provider may declare a cache TTL in days
  (GEN-132: remote providers default to a week, so an identical
  search earlier this week is reused instead of spending quota;
  local files use 0 — same-day only, imports change them). A hit
  never re-queries the adapter and does not consume the worker's
  per-task search budget — the budget limits external calls, and
  a cached answer costs none.
- **Rate limiting**: at most 1 request per
  ``research.rate_limit_seconds`` (default 2 s) per adapter.
  When a store is attached (the worker always attaches one) the
  slot is reserved in SQLite (``provider_rate_limits``, Sprint
  6), so daemon + manual + cron processes share one pacing
  state instead of each pacing independently.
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
from datetime import date, timedelta
from typing import Any

from genealogy_agent.research.adapters import (
    AdapterBlockedError,
    AdapterError,
    SearchQuery,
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


def _query_text(query: str | SearchQuery) -> str:
    """Cache-key text for a query (structured queries serialise whole)."""
    return query.cache_key_text() if isinstance(query, SearchQuery) else query


@dataclass
class SearchCacheStore:
    """The ``search_cache`` table, behind a small API."""

    store: TreeStore

    def lookup(
        self,
        query: str | SearchQuery,
        adapter: str,
        *,
        on_date: str | None = None,
        ttl_days: int = 0,
    ) -> list[dict[str, Any]] | None:
        """Cached results for this key, or ``None`` on a miss.

        ``ttl_days`` > 0 reuses the most recent entry whose age is
        at most that many days (GEN-132); 0 is the original
        same-day-only behaviour.
        """
        day = on_date or date.today().isoformat()
        if ttl_days > 0:
            earliest = (
                date.fromisoformat(day) - timedelta(days=ttl_days)
            ).isoformat()
            payload = self.store.lookup_search_cache_since(
                _query_text(query), adapter, earliest
            )
        else:
            payload = self.store.lookup_search_cache(
                _query_text(query), adapter, day
            )
        if payload is None:
            return None
        return list(json.loads(payload))

    def record(
        self,
        query: str | SearchQuery,
        adapter: str,
        results: list[SearchResult],
        *,
        on_date: str | None = None,
    ) -> None:
        """Cache one adapter response (insert or replace the day's row)."""
        day = on_date or date.today().isoformat()
        payload = json.dumps([r.to_dict() for r in results], sort_keys=True)
        self.store.record_search_cache(_query_text(query), adapter, day, payload)
        # GEN-131 retention: cached queries/results are plaintext
        # names; purge beyond 30 days (TTL max is 7 by default).
        earliest = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
        self.store.purge_search_cache_before(earliest)


def result_from_dict(data: dict[str, Any]) -> SearchResult:
    """Rebuild a result from its cache form (incl. pre-4d rows)."""
    return SearchResult.from_dict(data)


@dataclass
class RateLimiter:
    """At most 1 request per interval, per adapter (GEN-049).

    ``monotonic`` and ``sleep`` are injectable so tests can prove
    the limit without waiting real seconds. With ``store`` set,
    slots are reserved atomically in SQLite (Sprint 6) and
    ``wall_clock`` (epoch seconds) is the shared time base;
    without a store the limiter is process-local (tests/tools).
    """

    min_interval_seconds: float = 2.0
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    store: TreeStore | None = None
    wall_clock: Callable[[], float] = time.time
    _last_call: dict[str, float] = field(default_factory=dict)

    def acquire(
        self, adapter: str, *, min_interval_seconds: float | None = None
    ) -> float:
        """Wait until this adapter may be called again.

        Returns the seconds waited (0.0 when no wait was needed).
        ``min_interval_seconds`` is the adapter's own limit
        (GEN-154); the effective interval is the larger of it and
        the configured ``research.rate_limit_seconds``.
        """
        interval = max(
            self.min_interval_seconds, min_interval_seconds or 0.0
        )
        if interval <= 0:
            return 0.0
        if self.store is not None:
            wait = self.store.reserve_rate_limit(
                adapter,
                interval_seconds=interval,
                now_epoch=self.wall_clock(),
            )
            if wait > 0:
                self.sleep(wait)
            self._last_call[adapter] = self.monotonic()
            return wait
        now = self.monotonic()
        last = self._last_call.get(adapter)
        if last is None:
            self._last_call[adapter] = now
            return 0.0
        wait = interval - (now - last)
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
                delay = base_delay_seconds * (2**attempt)
                # Honour the provider's Retry-After when it sent
                # one (GEN-132), capped so a hostile/buggy header
                # cannot park the worker for hours.
                retry_after = getattr(exc, "retry_after_seconds", None)
                if retry_after:
                    delay = max(delay, min(float(retry_after), 60.0))
                sleep(delay)
    assert last_error is not None  # max_attempts >= 1 by construction
    raise AdapterBlockedError(
        adapter,
        f"adapter {adapter} blocked after {max_attempts} attempts: {last_error}",
    ) from last_error

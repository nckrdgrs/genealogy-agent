"""Search cache & rate limiting (GEN-049)."""

from __future__ import annotations

import pytest

from genealogy_agent.research.adapters import (
    AdapterBlockedError,
    AdapterError,
    AdapterRateLimited,
    ClaimCandidate,
    MockAdapter,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.cache import (
    RateLimiter,
    SearchCacheStore,
    call_with_backoff,
)


def _result(title="Parish register"):
    return SearchResult(title=title, url="mock://1")


def test_cache_key_is_query_adapter_date(tree_store) -> None:
    cache = SearchCacheStore(tree_store)
    cache.record("Samuel Hawthorne", "mock", [_result()], on_date="2026-12-08")
    assert cache.lookup("Samuel Hawthorne", "mock", on_date="2026-12-08") is not None
    # Different date -> miss. Different adapter -> miss.
    assert cache.lookup("Samuel Hawthorne", "mock", on_date="2026-12-09") is None
    assert cache.lookup("Samuel Hawthorne", "other", on_date="2026-12-08") is None
    assert cache.lookup("Other Person", "mock", on_date="2026-12-08") is None


def test_cache_round_trips_results(tree_store) -> None:
    cache = SearchCacheStore(tree_store)
    cache.record(
        "q", "mock",
        [SearchResult(
            title="T",
            claim=ClaimCandidate(claim_type="birth", date_raw="1842"),
        )],
        on_date="2026-12-08",
    )
    found = cache.lookup("q", "mock", on_date="2026-12-08")
    assert found is not None and found[0]["title"] == "T"
    assert found[0]["claim"]["date_raw"] == "1842"


def test_rate_limiter_waits_per_adapter() -> None:
    now = [0.0]
    slept: list[float] = []
    limiter = RateLimiter(
        2.0, monotonic=lambda: now[0], sleep=slept.append,
    )
    assert limiter.acquire("mock") == 0.0
    now[0] = 0.5
    waited = limiter.acquire("mock")
    assert waited == pytest.approx(1.5)
    assert slept == [pytest.approx(1.5)]
    # A different adapter is not limited by the first one's calls.
    assert limiter.acquire("other") == 0.0


def test_backoff_retries_then_succeeds() -> None:
    attempts = {"n": 0}
    slept: list[float] = []

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise AdapterRateLimited("mock")
        return [_result()]

    results = call_with_backoff("mock", flaky, sleep=slept.append)
    assert len(results) == 1 and attempts["n"] == 3
    assert slept == [1.0, 2.0]  # exponential: 1s, then 2s


def test_backoff_gives_up_and_blocks() -> None:
    def always_limited():
        raise AdapterRateLimited("mock")

    with pytest.raises(AdapterBlockedError, match="blocked after 3 attempts"):
        call_with_backoff("mock", always_limited, sleep=lambda s: None)


def test_backoff_ignores_5xx_too() -> None:
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise AdapterError("mock", "server error", status=500)
        return [_result()]

    assert len(call_with_backoff("mock", flaky, sleep=lambda s: None)) == 1


def test_backoff_does_not_retry_other_errors() -> None:
    attempts = {"n": 0}

    def bad_request():
        attempts["n"] += 1
        raise AdapterError("mock", "bad query", status=400)

    with pytest.raises(AdapterError, match="bad query"):
        call_with_backoff("mock", bad_request, sleep=lambda s: None)
    assert attempts["n"] == 1


def test_mock_adapter_matches_substrings() -> None:
    adapter = MockAdapter(
        {"hawthorne": [_result("Hawthorne record")], "smith": [_result("Smith record")]}
    )
    query = SearchQuery(names=("Samuel Hawthorne",))
    assert len(adapter.search(query)) == 1
    assert adapter.search(query)[0].title == "Hawthorne record"
    assert adapter.search(SearchQuery(names=("Nobody Here",))) == []
    assert [call.primary_text for call in adapter.calls] == [
        "Samuel Hawthorne", "Samuel Hawthorne", "Nobody Here",
    ]

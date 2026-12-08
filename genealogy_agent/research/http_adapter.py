"""Shared HTTP discipline for real source adapters (GEN-083/163/132).

One place owns how the agent talks to provider APIs, mirroring the
LLM client's discipline:

- **Per-call timeout** — the worker checks its wall-clock bound
  *between* operations (halftime finding), so a single adapter
  call must bound itself or it can overrun the task.
- ``trust_env=False`` — ambient proxy variables must neither
  reroute provider traffic nor break client construction.
- **Status mapping** — 429 → :class:`AdapterRateLimited` (with
  ``Retry-After`` honoured by the back-off), 403/5xx →
  :class:`AdapterError` with that status (the worker's back-off
  retries 429/5xx, then blocks the adapter for the run; a 403
  blocks immediately). A provider outage degrades to "blocked
  this run", never a crash or a retry storm.
- **No query strings in logs or errors** — URLs carry person
  names (and, for future providers, possibly credentials). Log
  lines and exception messages carry the adapter name and HTTP
  status only (GEN-130).
- **Response size cap** — a provider returning an unbounded
  payload (loc.gov's default response is very large) must not
  exhaust memory; adapters also trim with query parameters.

Tests inject ``httpx.MockTransport``; the suite never touches the
live network.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from genealogy_agent.research.adapters import AdapterError, AdapterRateLimited

__all__ = ["AdapterHttpClient", "parse_retry_after"]

logger = logging.getLogger(__name__)

USER_AGENT = "genealogy-agent/0.1 (local-first genealogy research)"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a ``Retry-After`` header, if it is numeric."""
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None  # HTTP-date form: not honoured, back-off guesses
    return seconds if seconds >= 0 else None


class AdapterHttpClient:
    """JSON GETs for one provider, with the discipline above."""

    def __init__(
        self,
        adapter_name: str,
        *,
        timeout_seconds: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.adapter_name = adapter_name
        if http_client is not None:
            self._client = http_client
            self._owns_client = False
        else:
            self._client = httpx.Client(
                timeout=httpx.Timeout(timeout_seconds),
                transport=transport,
                trust_env=False,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                follow_redirects=True,
            )
            self._owns_client = True

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get_json(
        self, url: str, params: dict[str, str | int] | None = None
    ) -> Any:
        """GET ``url`` and return parsed JSON.

        Raises AdapterRateLimited on 429, AdapterError (with the
        HTTP status) on other 4xx/5xx, on transport failure
        (status 503, so the back-off treats it as transient), on
        an oversized body, and on a non-JSON body (status 502 —
        e.g. an HTML outage page served with 200).
        """
        try:
            response = self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            # Never include the URL: it carries the query.
            raise AdapterError(
                self.adapter_name,
                f"{self.adapter_name} request failed ({type(exc).__name__})",
                status=503,
            ) from exc
        status = response.status_code
        if status == 429:
            raise AdapterRateLimited(
                self.adapter_name,
                f"{self.adapter_name} rate limited (HTTP 429)",
                retry_after_seconds=parse_retry_after(
                    response.headers.get("Retry-After")
                ),
            )
        if status >= 400:
            logger.warning(
                "adapter %s answered HTTP %d", self.adapter_name, status
            )
            raise AdapterError(
                self.adapter_name,
                f"{self.adapter_name} answered HTTP {status}",
                status=status,
            )
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise AdapterError(
                self.adapter_name,
                f"{self.adapter_name} response exceeded "
                f"{MAX_RESPONSE_BYTES} bytes; refusing to parse it",
                status=502,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise AdapterError(
                self.adapter_name,
                f"{self.adapter_name} returned a non-JSON response",
                status=502,
            ) from exc

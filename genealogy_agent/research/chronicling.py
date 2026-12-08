"""Chronicling America adapter (GEN-083) via the loc.gov JSON API.

US newspaper pages through 1963, keyless. The legacy
chroniclingamerica.loc.gov API retired in 2025; the collection is
served through ``https://www.loc.gov/collections/
chronicling-america/?...&fo=json`` (Library of Congress guide,
read 2026-12-08 — see SPRINT5_ADAPTER_SPIKE.md).

Availability is a design condition, not an exception: live checks
on 2026-12-08 got HTTP 403 (plain fetch) and 503 (browser, LoC
outage page). Secondary sources report a 20 requests/minute JSON
limit with an hour block if exceeded. So this adapter paces at
3 s by default, the worker caches responses for a week, and
403/429/503 map to blocked-for-this-run via the shared HTTP
discipline — never a crash, never a retry storm. The exact JSON
shape could not be re-verified live that day; parsing is
defensive and the shape assumptions are recorded in PROGRESS.md
for the owner's one-query smoke test.

Evidence labelling: a newspaper page is a contemporary report,
but the searchable text is OCR of it — results are typed
``source_type="derivative"``, ``direct=False``, and labelled
secondary/newspaper evidence. A name mention in a newspaper does
not by itself imply a birth/death claim, so results carry no
claim candidate; they corroborate as leads until a human (or a
record) ties the mention to the event.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from genealogy_agent.research.adapters import (
    AdapterError,
    FetchedEvidence,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.http_adapter import AdapterHttpClient

__all__ = ["ChroniclingAmericaAdapter", "us_state_from_place"]

logger = logging.getLogger(__name__)

COLLECTION_URL = "https://www.loc.gov/collections/chronicling-america/"
COLLECTION_END_YEAR = 1963
_YEAR_RE = re.compile(r"\b((?:1[6789]|20)\d{2})\b")

_US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california",
    "colorado", "connecticut", "delaware", "florida", "georgia",
    "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas",
    "kentucky", "louisiana", "maine", "maryland", "massachusetts",
    "michigan", "minnesota", "mississippi", "missouri", "montana",
    "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota",
    "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas",
    "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming", "district of columbia",
}
_US_STATE_ABBR = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas",
    "ca": "california", "co": "colorado", "ct": "connecticut",
    "de": "delaware", "fl": "florida", "ga": "georgia",
    "hi": "hawaii", "id": "idaho", "il": "illinois", "in": "indiana",
    "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts",
    "mi": "michigan", "mn": "minnesota", "ms": "mississippi",
    "mo": "missouri", "mt": "montana", "ne": "nebraska",
    "nv": "nevada", "nh": "new hampshire", "nj": "new jersey",
    "nm": "new mexico", "ny": "new york", "nc": "north carolina",
    "nd": "north dakota", "oh": "ohio", "ok": "oklahoma",
    "or": "oregon", "pa": "pennsylvania", "ri": "rhode island",
    "sc": "south carolina", "sd": "south dakota", "tn": "tennessee",
    "tx": "texas", "ut": "utah", "vt": "vermont", "va": "virginia",
    "wa": "washington", "wv": "west virginia", "wi": "wisconsin",
    "wy": "wyoming", "dc": "district of columbia",
}


def us_state_from_place(place: str) -> str:
    """The US state named in a place string, or empty.

    ``"Millbrook, Ohio"`` → ``"ohio"``; ``"Cedar County"`` → ``""``
    (no state facet sent rather than a guessed one).
    """
    lowered = place.lower()
    for state in sorted(_US_STATES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(state)}\b", lowered):
            return state
    for token in re.findall(r"\b[A-Za-z]{2}\b", place):
        abbr_state = _US_STATE_ABBR.get(token.lower())
        if abbr_state:
            return abbr_state
    return ""


def _first_text(value: Any) -> str:
    if isinstance(value, list):
        for item in value:
            text = _first_text(item)
            if text:
                return text
        return ""
    return str(value).strip() if value is not None else ""


class ChroniclingAmericaAdapter:
    """Chronicling America newspaper search (GEN-083)."""

    name = "public_archives"

    def __init__(
        self,
        *,
        max_results: int = 10,
        min_interval_seconds: float = 3.0,
        timeout_seconds: float = 20.0,
        cache_ttl_days: int = 7,
        transport: Any | None = None,
        http_client: Any | None = None,
    ) -> None:
        self.max_results = max(1, min(max_results, 25))
        self._min_interval = min_interval_seconds
        self.cache_ttl_days = cache_ttl_days
        self._http = AdapterHttpClient(
            self.name,
            timeout_seconds=timeout_seconds,
            transport=transport,
            http_client=http_client,
        )

    def close(self) -> None:
        self._http.close()

    def rate_limit_seconds(self) -> float:
        return self._min_interval

    def search(self, query: SearchQuery) -> list[SearchResult]:
        text = query.primary_text.strip()
        if not text:
            return []
        years = [int(y) for y in _YEAR_RE.findall(query.date_range)]
        if years and min(years) > COLLECTION_END_YEAR:
            # The collection ends in 1963; searching it for a later
            # event only spends quota (GEN-132).
            logger.info(
                "public_archives: date range %s is after the "
                "collection end (%d); not querying",
                query.date_range, COLLECTION_END_YEAR,
            )
            return []
        # searchType=advanced is required: without it loc.gov
        # silently ignores qs/ops/dates and returns the whole
        # collection (live-verified 2026-12-08: 6.6M unfiltered
        # results vs 830 filtered). Dates use the documented
        # full YYYY-MM-DD form.
        params: dict[str, str | int] = {
            "fo": "json",
            "searchType": "advanced",
            "c": self.max_results,
            "at": "results,pagination",
            "dl": "page",
            "qs": "+".join(text.split()),
            "ops": "PHRASE",
        }
        if years:
            params["start_date"] = f"{min(years)}-01-01"
            params["end_date"] = (
                f"{min(max(years), COLLECTION_END_YEAR)}-12-31"
            )
        state = us_state_from_place(query.place)
        if state:
            params["location_state"] = state

        payload = self._http.get_json(COLLECTION_URL, params)
        if not isinstance(payload, dict):
            raise AdapterError(
                self.name,
                "public_archives returned an unexpected JSON shape",
                status=502,
            )
        raw_results = payload.get("results") or []
        results: list[SearchResult] = []
        if isinstance(raw_results, list):
            for item in raw_results:
                if isinstance(item, dict):
                    result = self._result_from_item(item, query)
                    if result is not None:
                        results.append(result)
        return results[: self.max_results]

    def _result_from_item(
        self, item: dict[str, Any], query: SearchQuery
    ) -> SearchResult | None:
        url = _first_text(item.get("url") or item.get("id"))
        paper = _first_text(item.get("partof_title")) or _first_text(
            item.get("title")
        )
        if not url and not paper:
            return None
        date = _first_text(item.get("date"))
        city = _first_text(item.get("location_city"))
        state = _first_text(item.get("location_state"))
        place = ", ".join(part for part in (city, state) if part)
        snippet = (
            _first_text(item.get("description"))
            or _first_text(item.get("text"))
            or _first_text(item.get("ocr_eng"))
            or _first_text(item.get("snippet"))
        )
        title_bits = [paper or "Newspaper page", date]
        person_name = ""
        surname = query.primary_text.split()[-1].lower() if query.primary_text.split() else ""
        if surname and surname in f"{paper} {snippet}".lower():
            person_name = query.primary_text
        return SearchResult(
            title=" — ".join(bit for bit in title_bits if bit),
            source=paper or "Chronicling America",
            date=date,
            place=place,
            snippet=" ".join(snippet.split())[:600],
            external_id=url,
            url=url,
            relevance_note=(
                "secondary/newspaper evidence: Chronicling America "
                "page (OCR text is derivative); a name mention "
                "corroborates, it does not by itself prove the event"
            ),
            record_type="newspaper page",
            source_type="derivative",
            direct=False,
            person_name=person_name,
            claim=None,
        )

    def fetch(self, result_id: str) -> FetchedEvidence:
        """One newspaper item/page by loc.gov URL or id."""
        url = (
            result_id
            if result_id.startswith("http")
            else f"https://www.loc.gov/item/{result_id.strip('/')}/"
        )
        payload = self._http.get_json(
            url, {"fo": "json", "at": "item,resources"}
        )
        if not isinstance(payload, dict):
            raise AdapterError(
                self.name,
                "public_archives returned an unexpected JSON shape",
                status=502,
            )
        raw_item = payload.get("item")
        item: dict[str, Any] = raw_item if isinstance(raw_item, dict) else payload
        title = _first_text(item.get("title")) or "Chronicling America page"
        transcription = (
            _first_text(item.get("text"))
            or _first_text(item.get("ocr_eng"))
            or _first_text(item.get("description"))
        )
        return FetchedEvidence(
            result_id=result_id,
            title=title,
            source=_first_text(item.get("partof_title")) or "Chronicling America",
            transcription=transcription,
            repository="Library of Congress, Chronicling America",
            url=url,
            external_id=result_id,
        )

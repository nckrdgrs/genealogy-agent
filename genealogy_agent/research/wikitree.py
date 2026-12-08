"""WikiTree adapter (GEN-163): read-only person search.

WikiTree's API is keyless for public profiles. Verified live
2026-12-08 (SPRINT5_ADAPTER_SPIKE.md): ``searchPerson`` returned
real JSON with no account, key, or appId; queries should still
carry an ``appId`` (a self-chosen identifier, not a secret —
GEN-130) or they are strictly rate-limited.

Design rules from the spike:

- **Secondary evidence, always.** WikiTree is a contributor-built
  shared tree, not records: results are ``source_type="authored"``,
  ``direct=False``, and labelled secondary in the relevance note,
  so scoring and the review queue never treat a profile as a
  record. A profile date is a hypothesis to verify.
- **Public profiles only.** Non-public matches come back redacted
  to an Id with no name/dates — skipped, nothing to cite. A match
  flagged living is skipped too, and ``isLiving`` is never sent:
  the worker already keeps possibly-living people out of the
  query (GEN-153), and this adapter must not ask for them back.
- **Partial dates** (``1853-11-00``, ``1855-00-00``) mean unknown
  month/day: normalised to ``1853-11`` / ``1855``, never invented
  as January 1st.
- **Volume**: a common name returns hundreds of matches. The
  limit is capped small and date spread / locations / parents
  narrow the search; the returned ``total`` is logged so a
  too-broad search is visible instead of paged blindly.

Tests use recorded-shape mock HTTP responses; the suite never
touches the live API.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from genealogy_agent.research.adapters import (
    AdapterError,
    ClaimCandidate,
    FetchedEvidence,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.http_adapter import AdapterHttpClient

__all__ = ["WikiTreeAdapter", "normalise_wikitree_date", "split_name"]

logger = logging.getLogger(__name__)

API_URL = "https://api.wikitree.com/api.php"
PROFILE_FIELDS = (
    "Id,Name,FirstName,MiddleName,LastName,LastNameAtBirth,"
    "LastNameCurrent,BirthDate,BirthLocation,DeathDate,"
    "DeathLocation,Father,Mother,IsLiving"
)
_YEAR_RE = re.compile(r"\b((?:1[6789]|20)\d{2})\b")
_APP_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def split_name(name: str) -> tuple[str, str]:
    """(given, surname): last token is the surname.

    Multi-word surnames (``van der Berg``) split imperfectly —
    a known v1 limitation; variants search may still match.
    """
    parts = name.split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return "", parts[0]
    return " ".join(parts[:-1]), parts[-1]


def normalise_wikitree_date(raw: str) -> str:
    """``1853-11-00`` → ``1853-11``; ``1855-00-00`` → ``1855``.

    Unknown month/day (``00``) is dropped, never invented. A fully
    unknown date (``0000-00-00``) becomes empty.
    """
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", (raw or "").strip())
    if not match:
        return (raw or "").strip()
    year, month, day = match.groups()
    if year == "0000":
        return ""
    if month == "00":
        return year
    if day == "00":
        return f"{year}-{month}"
    return f"{year}-{month}-{day}"


def _first_item(data: Any) -> dict[str, Any]:
    """WikiTree wraps some responses in a one-element list."""
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    if isinstance(data, dict):
        return data
    return {}


def _check_status(payload: dict[str, Any], adapter: str) -> None:
    status = payload.get("status")
    if status in (0, "0", None):
        return
    raise AdapterError(
        adapter, f"{adapter} API returned status {status!r}", status=502
    )


class WikiTreeAdapter:
    """Read-only WikiTree person search (GEN-163)."""

    name = "wikitree"

    def __init__(
        self,
        *,
        app_id: str = "genealogy-agent",
        max_results: int = 10,
        min_interval_seconds: float = 2.0,
        timeout_seconds: float = 20.0,
        cache_ttl_days: int = 7,
        transport: Any | None = None,
        http_client: Any | None = None,
    ) -> None:
        if not _APP_ID_RE.fullmatch(app_id or ""):
            raise ValueError(
                "wikitree app_id must be letters/digits/underscore/hyphen"
            )
        self.app_id = app_id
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

    # -- search ------------------------------------------------------

    def search(self, query: SearchQuery) -> list[SearchResult]:
        name = query.primary_text
        given, surname = split_name(name)
        if not surname:
            return []
        params: dict[str, str | int] = {
            "action": "searchPerson",
            "appId": self.app_id,
            "LastName": surname,
            "fields": PROFILE_FIELDS,
            "limit": self.max_results,
        }
        if given:
            params["FirstName"] = given
        event = query.event_type.strip().lower()
        years = [int(y) for y in _YEAR_RE.findall(query.date_range)]
        if years:
            low, high = min(years), max(years)
            midpoint = (low + high) // 2
            spread = max(1, min(20, (high - low + 1) // 2)) if high > low else 2
            date_param = "DeathDate" if event == "death" else "BirthDate"
            params[date_param] = f"{midpoint:04d}-01-01"
            params["dateSpread"] = spread
        if query.place.strip():
            place_param = (
                "DeathLocation" if event == "death" else "BirthLocation"
            )
            params[place_param] = query.place.strip()
        father_given, father_surname = split_name(query.father_name)
        if father_surname:
            params["fatherLastName"] = father_surname
            if father_given:
                params["fatherFirstName"] = father_given
        mother_given, mother_surname = split_name(query.mother_name)
        if mother_surname:
            params["motherLastName"] = mother_surname
            if mother_given:
                params["motherFirstName"] = mother_given

        payload = _first_item(self._http.get_json(API_URL, params))
        _check_status(payload, self.name)
        matches = payload.get("matches") or []
        total = payload.get("total")
        if isinstance(total, int) and total > len(matches):
            logger.info(
                "wikitree search returned %d of %d matches; "
                "narrow with dates/place/parents",
                len(matches), total,
            )
        results: list[SearchResult] = []
        for match in matches:
            if not isinstance(match, dict):
                continue
            result = self._result_from_match(match, query)
            if result is not None:
                results.append(result)
        return results[: self.max_results]

    def _result_from_match(
        self, match: dict[str, Any], query: SearchQuery
    ) -> SearchResult | None:
        profile_name = str(match.get("Name") or "").strip()
        first = str(match.get("FirstName") or "").strip()
        last = str(
            match.get("LastNameCurrent")
            or match.get("LastName")
            or match.get("LastNameAtBirth")
            or ""
        ).strip()
        if not profile_name or not (first or last):
            return None  # non-public profile redacted to Id only
        if str(match.get("IsLiving")) in ("1", "True", "true"):
            return None  # never surface a living profile
        birth_date = normalise_wikitree_date(str(match.get("BirthDate") or ""))
        death_date = normalise_wikitree_date(str(match.get("DeathDate") or ""))
        birth_place = str(match.get("BirthLocation") or "").strip()
        death_place = str(match.get("DeathLocation") or "").strip()
        person_name = " ".join(part for part in (first, last) if part)
        event = query.event_type.strip().lower()
        claim = None
        if event == "death" and death_date:
            claim = ClaimCandidate(
                claim_type="death", date_raw=death_date,
                place_raw=death_place,
            )
        elif event in ("", "birth") and birth_date:
            claim = ClaimCandidate(
                claim_type="birth", date_raw=birth_date,
                place_raw=birth_place,
            )
        snippet_bits = [
            f"WikiTree profile {profile_name}",
            f"born {birth_date}" if birth_date else "",
            f"in {birth_place}" if birth_place else "",
            f"died {death_date}" if death_date else "",
            f"in {death_place}" if death_place else "",
        ]
        return SearchResult(
            title=f"{person_name} ({profile_name})",
            source="WikiTree",
            date=birth_date,
            place=birth_place,
            snippet=" ".join(bit for bit in snippet_bits if bit),
            external_id=profile_name,
            url=f"https://www.wikitree.com/wiki/{profile_name}",
            relevance_note=(
                "secondary evidence: WikiTree contributor-tree "
                "profile, not a record — verify against records"
            ),
            record_type="contributor tree profile",
            source_type="authored",
            direct=False,
            person_name=person_name,
            claim=claim,
        )

    # -- fetch / traversal --------------------------------------------

    def fetch(self, result_id: str) -> FetchedEvidence:
        """One public profile by WikiTree name (e.g. ``Clemens-1``)."""
        payload = _first_item(
            self._http.get_json(
                API_URL,
                {
                    "action": "getProfile",
                    "appId": self.app_id,
                    "key": result_id,
                    "fields": PROFILE_FIELDS + ",Bio",
                },
            )
        )
        _check_status(payload, self.name)
        profile = payload.get("profile")
        if not isinstance(profile, dict) or not profile.get("Name"):
            raise AdapterError(
                self.name,
                f"no public WikiTree profile for {result_id!r}",
                status=404,
            )
        if str(profile.get("IsLiving")) in ("1", "True", "true"):
            raise AdapterError(
                self.name,
                "refusing to fetch a living WikiTree profile",
                status=403,
            )
        lines = [
            f"Name: {profile.get('Name', '')}",
            f"Born: {normalise_wikitree_date(str(profile.get('BirthDate') or ''))}"
            f" {profile.get('BirthLocation') or ''}".strip(),
            f"Died: {normalise_wikitree_date(str(profile.get('DeathDate') or ''))}"
            f" {profile.get('DeathLocation') or ''}".strip(),
        ]
        bio = str(profile.get("Bio") or "").strip()
        if bio:
            lines.append(bio)
        return FetchedEvidence(
            result_id=result_id,
            title=f"WikiTree profile {profile.get('Name', result_id)}",
            source="WikiTree",
            transcription="\n".join(lines),
            repository="WikiTree (contributor tree, secondary evidence)",
            url=f"https://www.wikitree.com/wiki/{result_id}",
            external_id=result_id,
        )

    def ancestors(
        self, key: str, *, depth: int = 3
    ) -> list[SearchResult]:
        """Ancestor profiles of ``key`` (traversal, GEN-163)."""
        payload = _first_item(
            self._http.get_json(
                API_URL,
                {
                    "action": "getAncestors",
                    "appId": self.app_id,
                    "key": key,
                    "depth": max(1, min(depth, 10)),
                    "fields": PROFILE_FIELDS,
                },
            )
        )
        _check_status(payload, self.name)
        people = payload.get("ancestors") or []
        return self._results_from_people(people)

    def relatives(self, key: str) -> list[SearchResult]:
        """Parent/spouse/sibling/child profiles of ``key``.

        Live-verified 2026-12-08 (Clemens-1): the parameter is
        ``keys`` (plural — singular ``key`` returns empty items),
        and relatives are nested in ``items[].person`` as dicts
        keyed by numeric user-id strings under ``Parents`` /
        ``Children`` / ``Siblings`` / ``Spouses``. Spouse entries
        merge profile fields flat with marriage fields. The
        starting profile itself is excluded.
        """
        payload = _first_item(
            self._http.get_json(
                API_URL,
                {
                    "action": "getRelatives",
                    "appId": self.app_id,
                    "keys": key,
                    "getParents": 1,
                    "getChildren": 1,
                    "getSiblings": 1,
                    "getSpouses": 1,
                    "fields": PROFILE_FIELDS,
                },
            )
        )
        _check_status(payload, self.name)
        people: list[Any] = []
        seen_names: set[str] = set()
        items = payload.get("items") or []
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                person = item.get("person")
                if not isinstance(person, dict):
                    continue
                for group in (
                    "Parents", "Children", "Siblings", "Spouses",
                ):
                    members = person.get(group)
                    if not isinstance(members, dict):
                        continue
                    for member in members.values():
                        if not isinstance(member, dict):
                            continue
                        name = member.get("Name")
                        if (
                            name
                            and name != key
                            and name not in seen_names
                        ):
                            seen_names.add(str(name))
                            people.append(member)
        return self._results_from_people(people)

    def _results_from_people(self, people: Any) -> list[SearchResult]:
        results: list[SearchResult] = []
        if isinstance(people, list):
            for person in people:
                if isinstance(person, dict):
                    result = self._result_from_match(person, SearchQuery())
                    if result is not None:
                        results.append(result)
        return results

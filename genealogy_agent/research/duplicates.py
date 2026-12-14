"""Duplicate detection / entity resolution (GEN-070–072, SPEC §10.4, D5).

Both D5 methods are implemented behind one interface,
:func:`detect_duplicates`, with the mode chosen in config
(``duplicates.method: fuzzy | llm | both``).

**Blocking (GEN-070)** — comparing every pair of people is O(n²),
so candidates are blocked first: two people are compared only when
they share a surname (normalised) or a Soundex code, and their
birth-year ranges are within ``duplicates.birth_year_window`` years
of each other (default 10). A missing birth year never blocks a
comparison — it only means the window cannot rule the pair out.

**Fuzzy scoring (GEN-070)** — four factors, each 0–100, combined
by weights (name 40, dates 30, places 15, relatives 15):

- ``name`` — Jaro-Winkler on the full name, best match across the
  person's stored name variants (maiden/married/aka/spelling).
- ``dates`` — birth and death year ranges (parsed with the Sprint 1
  uncertain-date parser, so ``abt 1842`` spans 1840–1844); the
  score falls with the gap between the ranges. A missing date on
  either side is neutral (50), not damning.
- ``places`` — token overlap (Jaccard) on birth places, falling
  back to death places; missing on either side is neutral (50).
- ``relatives`` — token overlap on the names of family members
  (spouses, parents, children, siblings). No relatives on either
  side is neutral (50); relatives on one side only scores 30.

Every pair keeps its full breakdown (factor scores + weights +
what was compared), so the user can audit why a pair scored 82
and not 64 — the same discipline as the D6 scorer.

**LLM judge (GEN-071)** — in ``llm`` and ``both`` modes each
candidate pair is also judged by the LLM, which receives both
records (names, dates, places, relatives, sources) plus the fuzzy
breakdown and returns ``{"verdict": "same" | "different",
"justification": ...}`` as JSON, validated by the Pydantic model
:class:`DuplicateVerdict`. The prompt is versioned
(``DUPLICATE_JUDGE_PROMPT_VERSION``); the version and the
justification are stored with the pair. A judge failure (bad JSON,
bad verdict, endpoint error) never drops a pair silently — the
pair is kept on its fuzzy score and the failure is recorded.

**Modes (GEN-072)** — ``fuzzy`` lists every pair at or above
``duplicates.review_threshold``. In ``both``, a pair must also pass
the judge (a ``different`` verdict drops it). In ``llm`` the judge
is the decision-maker: the fuzzy score is recorded for audit but
does not gate which pairs reach the judge. When no LLM client is
available (scan-gaps, or the placeholder model), detection
degrades to fuzzy candidates and the judge runs later, in the
worker, which owns the LLM client.

**Privacy at the LLM boundary (GEN-153)** — the judge never sees
possibly-living data. If either side of the pair, or any relative
named in either record, is possibly living, :func:`judge_pair`
refuses *before* building a prompt: no LLM call is made, the fuzzy
score stands, and the refusal is recorded on the pair
(``judge_refused``). This holds for every caller — worker, CLI
``duplicates --judge``, and detection — because the guard lives
in ``judge_pair`` itself, not at task selection.

**What detection never does** — it never merges anyone. Merging is
the review workflow's job (GEN-073): pairs at or above
``duplicates.merge_threshold`` become merge proposals, and are
auto-merged only when auto-add is explicitly enabled in config
(the Sprint 4b rule, mirrored here). Pairs a human marked
``keep_separate`` are never returned again.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import LLMClient, llm_model_name
from genealogy_agent.research.variants import soundex
from genealogy_agent.tree import privacy as privacy_module
from genealogy_agent.tree.dates import DateParseError, parse_date
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.models import Claim
from genealogy_agent.tree.places import normalise_name
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "DUPLICATE_JUDGE_PROMPT_VERSION",
    "DuplicatePair",
    "DuplicateVerdict",
    "build_duplicate_judge_prompt",
    "choose_keep_remove",
    "detect_duplicates",
    "find_candidate_pairs",
    "format_duplicate_note",
    "jaro_winkler",
    "judge_pair",
    "parse_duplicate_note",
    "person_record",
    "score_pair",
]

logger = logging.getLogger(__name__)

# Version of the judge prompt (GEN-071). Bump when the prompt text
# changes, so a stored justification can always be traced to the
# prompt that produced it.
DUPLICATE_JUDGE_PROMPT_VERSION = "v1"

# Factor weights for the fuzzy score (GEN-070). Code constants, not
# config: only the thresholds are config (SPEC §10.4). The owner may
# correct these weights — they are recorded in PROGRESS.md.
FACTOR_WEIGHTS: dict[str, int] = {
    "name": 40,
    "dates": 30,
    "places": 15,
    "relatives": 15,
}

# Date-range gap (years) → sub-score (GEN-070). Exact agreement is
# 100; a 3-year gap (the planted fixture distractor: 1842 vs 1845)
# is 55; 8+ years apart is 0.
_DATE_GAP_SCORES = (100, 85, 70, 55, 40, 25, 15, 8, 0)

# Neutral sub-score when a factor has no data on one side (GEN-070):
# missing evidence is not evidence against a match.
_NEUTRAL = 50
# Relatives on one side only: weak evidence, below neutral.
_ONE_SIDED_RELATIVES = 30

_DUPLICATE_NOTE_RE = re.compile(r"^duplicate ([0-9a-f]{32}) \(score \d+\)")


def format_duplicate_note(pair: DuplicatePair) -> str:
    """The queue task's due note for a pair (machine-parseable)."""
    return f"duplicate {pair.person_b_id} (score {pair.score})"


def parse_duplicate_note(due_note: str) -> str | None:
    """The second person id from a duplicate task note, or None."""
    match = _DUPLICATE_NOTE_RE.match(due_note)
    return match.group(1) if match else None


# -- string similarity -------------------------------------------------------


def _jaro(s1: str, s2: str) -> float:
    """Jaro similarity on already-normalised strings (0.0–1.0)."""
    if s1 == s2:
        return 1.0
    len1, len2 = len(s1), len(s2)
    if len1 == 0 or len2 == 0:
        return 0.0
    match_distance = max(len1, len2) // 2 - 1
    if match_distance < 0:
        match_distance = 0
    s1_matches = [False] * len1
    s2_matches = [False] * len2
    matches = 0
    for i, char1 in enumerate(s1):
        start = max(0, i - match_distance)
        end = min(i + match_distance + 1, len2)
        for j in range(start, end):
            if not s2_matches[j] and s2[j] == char1:
                s1_matches[i] = True
                s2_matches[j] = True
                matches += 1
                break
    if matches == 0:
        return 0.0
    transpositions = 0
    k = 0
    for i in range(len1):
        if s1_matches[i]:
            while not s2_matches[k]:
                k += 1
            if s1[i] != s2[k]:
                transpositions += 1
            k += 1
    transpositions //= 2
    return (
        matches / len1 + matches / len2 + (matches - transpositions) / matches
    ) / 3.0


def jaro_winkler(s1: str, s2: str) -> float:
    """Jaro-Winkler similarity (0.0–1.0) on normalised strings.

    Jaro plus a boost (up to 0.1) for a shared prefix of up to 4
    characters — the standard formulation, implemented here rather
    than adding a dependency for one function.
    """
    first = normalise_name(s1)
    second = normalise_name(s2)
    jaro = _jaro(first, second)
    prefix = 0
    for char1, char2 in zip(first, second, strict=False):
        if char1 == char2 and prefix < 4:
            prefix += 1
        else:
            break
    return jaro + prefix * 0.1 * (1.0 - jaro)


def _token_jaccard(first: str, second: str) -> float:
    """Token overlap (Jaccard) on normalised words, 0.0–1.0."""
    tokens1 = set(re.findall(r"[a-z0-9]+", normalise_name(first)))
    tokens2 = set(re.findall(r"[a-z0-9]+", normalise_name(second)))
    if not tokens1 or not tokens2:
        return 0.0
    return len(tokens1 & tokens2) / len(tokens1 | tokens2)


# -- person records ----------------------------------------------------------


class _ScoreCache:
    """Per-detection-run cache for pair scoring (GEN-161).

    Scoring thousands of candidate pairs re-queried the same
    persons, variants, best claims, and relatives for every pair
    (~9.5 ms/pair measured on a 2,000-person tree). One cache per
    ``detect_duplicates`` run keeps each person's data to one
    round of queries; scores are identical.
    """

    def __init__(self, store: TreeStore) -> None:
        self.store = store
        self._persons: dict[str, Any] = {}
        self._variants: dict[str, list[Any]] = {}
        self._best: dict[tuple[str, str], Claim | None] = {}
        self._relatives: dict[str, set[str]] = {}

    def person(self, person_id: str) -> Any:
        if person_id not in self._persons:
            self._persons[person_id] = self.store.get_person(person_id)
        return self._persons[person_id]

    def variants(self, person_id: str) -> list[Any]:
        if person_id not in self._variants:
            self._variants[person_id] = self.store.list_name_variants(person_id)
        return self._variants[person_id]

    def best_claim(self, person_id: str, claim_type: str) -> Claim | None:
        key = (person_id, claim_type)
        if key not in self._best:
            self._best[key] = _best_claim(self.store, person_id, claim_type)
        return self._best[key]

    def relative_names(self, person_id: str) -> set[str]:
        if person_id not in self._relatives:
            self._relatives[person_id] = _relative_names(self.store, person_id)
        return self._relatives[person_id]


def _best_claim(
    store: TreeStore, person_id: str, claim_type: str
) -> Claim | None:
    """The preferred claim of a type, else the first live one."""
    preferred = store.preferred_claim(person_id, "person", claim_type)
    if preferred is not None:
        return preferred
    for claim in store.list_claims(subject_id=person_id, subject_kind="person"):
        if claim.claim_type == claim_type and claim.status != "rejected":
            return claim
    return None


def _year_range(date_raw: str) -> tuple[int | None, int | None] | None:
    """(start_year, end_year) for a date string, or None if unknown."""
    if not date_raw.strip():
        return None
    try:
        parsed = parse_date(date_raw)
    except DateParseError:
        return None
    if parsed.start_year is None and parsed.end_year is None:
        return None
    return (parsed.start_year, parsed.end_year)


def _range_gap(
    first: tuple[int | None, int | None],
    second: tuple[int | None, int | None],
) -> int:
    """Years between two year ranges (0 when they overlap)."""
    low = -10**9
    high = 10**9
    start1 = first[0] if first[0] is not None else low
    end1 = first[1] if first[1] is not None else high
    start2 = second[0] if second[0] is not None else low
    end2 = second[1] if second[1] is not None else high
    return max(0, max(start1, start2) - min(end1, end2))


def _date_gap_score(
    first: tuple[int | None, int | None] | None,
    second: tuple[int | None, int | None] | None,
) -> int:
    """Sub-score for one date comparison (birth or death)."""
    if first is None or second is None:
        return _NEUTRAL
    gap = _range_gap(first, second)
    return _DATE_GAP_SCORES[min(gap, len(_DATE_GAP_SCORES) - 1)]


def _relative_names(store: TreeStore, person_id: str) -> set[str]:
    """Normalised names of a person's family members."""
    names: set[str] = set()
    for membership in store.list_person_families(person_id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id == person_id:
                continue
            relative = store.get_person(other.person_id)
            if relative is not None:
                names.add(normalise_name(person_display_name(relative)))
    return names


def _relative_ids(store: TreeStore, person_id: str) -> set[str]:
    """Ids of a person's family members (relatives named in records)."""
    ids: set[str] = set()
    for membership in store.list_person_families(person_id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id != person_id:
                ids.add(other.person_id)
    return ids


def person_record(store: TreeStore, person_id: str) -> dict[str, Any]:
    """One person's record for the LLM judge (GEN-071).

    Names, dates, places, relatives, name variants, and the titles
    of the sources cited for their claims — everything the judge
    needs, and nothing it does not (no ids, no internal state).
    """
    person = store.get_person(person_id)
    if person is None:
        raise ValueError(f"no such person: {person_id}")
    claims = store.list_claims(subject_id=person_id, subject_kind="person")
    live = [c for c in claims if c.status != "rejected"]

    def fact(claim_type: str) -> dict[str, str]:
        claim = _best_claim(store, person_id, claim_type)
        if claim is None:
            return {"date": "", "place": ""}
        return {"date": claim.date_raw, "place": claim.place_raw}

    relatives: list[dict[str, str]] = []
    for membership in store.list_person_families(person_id):
        for other in store.list_family_members(membership.family_id):
            if other.person_id == person_id:
                continue
            relative = store.get_person(other.person_id)
            if relative is not None:
                relatives.append(
                    {
                        "name": person_display_name(relative),
                        "role": other.role,
                    }
                )
    sources: list[str] = []
    for claim in live:
        for detail in store.list_citations(claim_id=claim.id):
            source = store.get_source(detail.source_id)
            if source is not None and source.title not in sources:
                sources.append(source.title)
    return {
        "name": person_display_name(person),
        "sex": person.sex,
        "status": person.status,
        "birth": fact("birth"),
        "death": fact("death"),
        "residences": sorted(
            {c.place_raw for c in live if c.claim_type == "residence" and c.place_raw}
        ),
        "name_variants": [
            v.value_raw for v in store.list_name_variants(person_id)
        ],
        "relatives": relatives,
        "sources": sources,
    }


# -- fuzzy scoring (GEN-070) ---------------------------------------------------


@dataclass(frozen=True)
class DuplicatePair:
    """One candidate pair with its fuzzy score and breakdown.

    ``factors`` maps factor name → 0–100 sub-score; ``notes`` says
    what was compared for each factor. ``llm_verdict`` is ``"same"``,
    ``"different"``, or None (judge not run, or judge failed);
    ``llm_justification`` holds the judge's reasoning or the
    failure note. The pair is immutable: judging returns a new one.
    """

    person_a_id: str
    person_b_id: str
    score: int
    factors: dict[str, int] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    method: str = "fuzzy"
    llm_verdict: str | None = None
    llm_justification: str = ""
    prompt_version: str | None = None
    # GEN-153: judge refused (possibly-living side or named
    # relative); no LLM call was made, fuzzy score stands.
    judge_refused: bool = False
    # GEN-160: model that produced the verdict ("" if none ran).
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialisable form, stored with findings and proposals."""
        return {
            "person_a_id": self.person_a_id,
            "person_b_id": self.person_b_id,
            "score": self.score,
            "factors": dict(self.factors),
            "factor_weights": dict(FACTOR_WEIGHTS),
            "notes": dict(self.notes),
            "method": self.method,
            "llm_verdict": self.llm_verdict,
            "llm_justification": self.llm_justification,
            "prompt_version": self.prompt_version,
            "judge_refused": self.judge_refused,
            "model": self.model,
        }


def score_pair(
    store: TreeStore,
    person_a_id: str,
    person_b_id: str,
    *,
    birth_year_window: int = 10,
    _cache: _ScoreCache | None = None,
) -> DuplicatePair:
    """Fuzzy-score one pair (GEN-070). Raises on a missing person."""
    cache = _cache if _cache is not None else _ScoreCache(store)
    person_a = cache.person(person_a_id)
    person_b = cache.person(person_b_id)
    if person_a is None:
        raise ValueError(f"no such person: {person_a_id}")
    if person_b is None:
        raise ValueError(f"no such person: {person_b_id}")
    if person_a_id == person_b_id:
        raise ValueError("cannot score a person against themselves")

    # Name: best Jaro-Winkler across each person's name + variants.
    names_a = {normalise_name(person_display_name(person_a))}
    names_a.update(
        normalise_name(v.value_raw)
        for v in cache.variants(person_a_id)
    )
    names_b = {normalise_name(person_display_name(person_b))}
    names_b.update(
        normalise_name(v.value_raw)
        for v in cache.variants(person_b_id)
    )
    name_score = max(
        jaro_winkler(a, b) for a in names_a for b in names_b
    )
    name_factor = round(name_score * 100)

    # Dates: birth and death year ranges, averaged when both exist.
    birth_claim_a = cache.best_claim(person_a_id, "birth")
    birth_claim_b = cache.best_claim(person_b_id, "birth")
    death_claim_a = cache.best_claim(person_a_id, "death")
    death_claim_b = cache.best_claim(person_b_id, "death")
    birth_a = _year_range(birth_claim_a.date_raw) if birth_claim_a else None
    birth_b = _year_range(birth_claim_b.date_raw) if birth_claim_b else None
    death_a = _year_range(death_claim_a.date_raw) if death_claim_a else None
    death_b = _year_range(death_claim_b.date_raw) if death_claim_b else None
    date_scores = [
        _date_gap_score(birth_a, birth_b),
        _date_gap_score(death_a, death_b),
    ]
    # A factor with no data on either side stays neutral; it still
    # counts, so a missing death date neither helps nor hurts much.
    date_factor = round(sum(date_scores) / len(date_scores))

    # Places: birth places first, death places as fallback.
    place_a = ""
    if birth_claim_a is not None and birth_claim_a.place_raw:
        place_a = birth_claim_a.place_raw
    elif death_claim_a is not None:
        place_a = death_claim_a.place_raw
    place_b = ""
    if birth_claim_b is not None and birth_claim_b.place_raw:
        place_b = birth_claim_b.place_raw
    elif death_claim_b is not None:
        place_b = death_claim_b.place_raw
    if place_a and place_b:
        place_factor = round(_token_jaccard(place_a, place_b) * 100)
    else:
        place_factor = _NEUTRAL

    # Relatives: shared family-member names.
    relatives_a = cache.relative_names(person_a_id)
    relatives_b = cache.relative_names(person_b_id)
    if not relatives_a and not relatives_b:
        relatives_factor = _NEUTRAL
        relatives_note = "no relatives recorded on either side"
    elif not relatives_a or not relatives_b:
        relatives_factor = _ONE_SIDED_RELATIVES
        relatives_note = "relatives recorded on one side only"
    else:
        shared = relatives_a & relatives_b
        relatives_factor = round(
            len(shared) / len(relatives_a | relatives_b) * 100
        )
        relatives_note = (
            f"{len(shared)} shared of {len(relatives_a | relatives_b)} relatives"
        )

    factors = {
        "name": name_factor,
        "dates": date_factor,
        "places": place_factor,
        "relatives": relatives_factor,
    }
    score = round(
        sum(factors[name] * FACTOR_WEIGHTS[name] for name in factors)
        / sum(FACTOR_WEIGHTS.values())
    )
    notes = {
        "name": (
            f"{person_display_name(person_a)} vs "
            f"{person_display_name(person_b)}"
        ),
        "dates": (
            f"birth {birth_a} vs {birth_b}; death {death_a} vs {death_b}"
        ),
        "places": f"{place_a or '?'} vs {place_b or '?'}",
        "relatives": relatives_note,
    }
    return DuplicatePair(
        person_a_id=person_a_id,
        person_b_id=person_b_id,
        score=score,
        factors=factors,
        notes=notes,
        method="fuzzy",
    )


def find_candidate_pairs(
    store: TreeStore, *, birth_year_window: int = 10
) -> list[tuple[str, str]]:
    """Blocked candidate pairs (GEN-070): same surname / Soundex.

    Same normalised surname or same Soundex code, and birth-year
    ranges no further apart than ``birth_year_window``. A missing
    birth year never blocks. Pairs come out in the store's
    person-list order (Person.id order) — deterministic for a
    given tree, though not creation order.
    """
    persons = store.list_persons()
    birth_ranges: dict[str, tuple[int | None, int | None] | None] = {}
    for person in persons:
        claim = _best_claim(store, person.id, "birth")
        birth_ranges[person.id] = (
            _year_range(claim.date_raw) if claim is not None else None
        )
    buckets: dict[str, list[str]] = {}
    for person in persons:
        keys = set()
        for surname in {person.surname, person.birth_surname or ""}:
            surname = surname.strip()
            if not surname:
                continue
            keys.add(f"name:{normalise_name(surname)}")
            code = soundex(surname)
            if code:
                keys.add(f"soundex:{code}")
        for key in keys:
            buckets.setdefault(key, []).append(person.id)
    seen: set[tuple[str, str]] = set()
    pairs: list[tuple[str, str]] = []
    order = {person.id: index for index, person in enumerate(persons)}
    for ids in buckets.values():
        for i, first in enumerate(ids):
            for second in ids[i + 1 :]:
                pair = (first, second) if order[first] < order[second] else (second, first)
                if pair in seen:
                    continue
                seen.add(pair)
                range_a = birth_ranges.get(pair[0])
                range_b = birth_ranges.get(pair[1])
                if (
                    range_a is not None
                    and range_b is not None
                    and _range_gap(range_a, range_b) > birth_year_window
                ):
                    continue
                pairs.append(pair)
    pairs.sort(key=lambda pair: (order[pair[0]], order[pair[1]]))
    return pairs


def choose_keep_remove(
    store: TreeStore, person_a_id: str, person_b_id: str
) -> tuple[str, str]:
    """Which person a merge keeps (GEN-073).

    The person with more live claims is kept — the fuller record
    survives. Tie: the earlier-created person. Final tie: the
    smaller id (deterministic).
    """
    def live_claims(person_id: str) -> int:
        return len(
            [
                c
                for c in store.list_claims(
                    subject_id=person_id, subject_kind="person"
                )
                if c.status != "rejected"
            ]
        )

    counts = {
        person_a_id: live_claims(person_a_id),
        person_b_id: live_claims(person_b_id),
    }
    if counts[person_a_id] != counts[person_b_id]:
        keep = max(counts, key=lambda pid: counts[pid])
        return keep, person_b_id if keep == person_a_id else person_a_id
    person_a = store.get_person(person_a_id)
    person_b = store.get_person(person_b_id)
    if person_a is not None and person_b is not None:
        if person_a.created_at != person_b.created_at:
            keep = (
                person_a_id
                if person_a.created_at < person_b.created_at
                else person_b_id
            )
            return keep, person_b_id if keep == person_a_id else person_a_id
    keep = min(person_a_id, person_b_id)
    return keep, person_b_id if keep == person_a_id else person_a_id


# -- LLM judge (GEN-071) -------------------------------------------------------


class DuplicateVerdict(BaseModel):
    """The judge's answer, Pydantic-validated (GEN-071)."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["same", "different"]
    justification: str


def build_duplicate_judge_prompt(
    record_a: dict[str, Any],
    record_b: dict[str, Any],
    breakdown: dict[str, Any],
) -> str:
    """The versioned judge prompt (GEN-071, prompt v1).

    Both records plus the fuzzy breakdown, so the judge can weigh
    the same evidence a human would: names, dates, places, and —
    decisively for same-name people — relatives and counties.
    """
    return (
        "You are judging whether two genealogy records describe the "
        "same person or two different people. Same name alone is not "
        "enough: different birth years, different counties, and "
        "different relatives mean different people, even with an "
        "identical name. Answer with JSON only.\n\n"
        f"Record A:\n{json.dumps(record_a, indent=2, sort_keys=True)}\n\n"
        f"Record B:\n{json.dumps(record_b, indent=2, sort_keys=True)}\n\n"
        "Fuzzy similarity breakdown (0-100 per factor):\n"
        f"{json.dumps(breakdown, indent=2, sort_keys=True)}\n\n"
        'Reply as JSON: {"verdict": "same" or "different", '
        '"justification": "one or two sentences saying why"}.'
    )


def judge_refusal_reason(
    store: TreeStore, pair: DuplicatePair, *, cutoff_years: int = 110,
    include_living: bool = False,
) -> str:
    """Why the judge must not run on this pair, or "" (GEN-153).

    Checks both sides *and* every relative who would be named in
    either judge record. The reason names the role, not the
    person's name, so recording it cannot leak what it protects.
    With ``include_living`` (Sprint 9 config default) never refuses.
    """
    if include_living:
        return ""
    checks: list[tuple[str, str]] = [
        (pair.person_a_id, "one side of the pair"),
        (pair.person_b_id, "one side of the pair"),
    ]
    for person_id in (pair.person_a_id, pair.person_b_id):
        for relative_id in sorted(_relative_ids(store, person_id)):
            checks.append((relative_id, "a relative named in the record"))
    for person_id, role in checks:
        person = store.get_person(person_id)
        if person is None:
            continue
        claims = store.list_claims(subject_id=person_id, subject_kind="person")
        if privacy_module.is_possibly_living(
            person, claims, cutoff_years=cutoff_years
        ):
            return (
                f"judge refused: {role} is possibly living; "
                "no LLM call made, fuzzy score stands (GEN-153)"
            )
    return ""


def judge_pair(
    store: TreeStore,
    pair: DuplicatePair,
    llm_client: LLMClient,
    *,
    cutoff_years: int = 110,
    system_prompt: str | None = None,
    include_living: bool = False,
) -> DuplicatePair:
    """Run the LLM judge on a pair (GEN-071, guard GEN-153).

    Returns a new pair with ``llm_verdict``, ``llm_justification``,
    ``prompt_version``, and ``model`` set. If either side — or any
    relative named in either record — is possibly living, the
    judge refuses before any prompt is built: no LLM call, fuzzy
    score stands, ``judge_refused`` set. A judge failure (endpoint
    error, bad JSON, bad verdict) likewise never raises and never
    drops the pair. ``system_prompt`` carries the loaded skills
    file when called through the D7 tools (GEN-092/093); the
    judge prompt itself stays versioned ``v1`` either way.
    """
    refusal = judge_refusal_reason(
        store, pair, cutoff_years=cutoff_years,
        include_living=include_living,
    )
    if refusal:
        logger.info(
            "duplicate judge refused for %s/%s: possibly living",
            pair.person_a_id, pair.person_b_id,
        )
        return DuplicatePair(
            person_a_id=pair.person_a_id,
            person_b_id=pair.person_b_id,
            score=pair.score,
            factors=dict(pair.factors),
            notes=dict(pair.notes),
            method=pair.method,
            llm_verdict=None,
            llm_justification=refusal,
            prompt_version=None,
            judge_refused=True,
            model="",
        )
    record_a = person_record(store, pair.person_a_id)
    record_b = person_record(store, pair.person_b_id)
    prompt = build_duplicate_judge_prompt(
        record_a, record_b, pair.to_dict()
    )
    # GEN-131: free text in records (source titles, variants,
    # places) can name a living non-relative. Sweep the whole
    # prompt against every possibly-living person before sending.
    persons = store.list_persons()
    claims_by_person = {
        p.id: store.list_claims(subject_id=p.id, subject_kind="person")
        for p in persons
    }
    variants_by_person: dict[str, list[str]] = {}
    for variant in store.list_all_name_variants():
        variants_by_person.setdefault(variant.person_id, []).append(
            variant.value_raw
        )
    if privacy_module.living_names_in_text(
        prompt, persons, claims_by_person, cutoff_years=cutoff_years,
        variants_by_person=variants_by_person,
        include_living=include_living,
    ):
        return DuplicatePair(
            person_a_id=pair.person_a_id,
            person_b_id=pair.person_b_id,
            score=pair.score,
            factors=dict(pair.factors),
            notes=dict(pair.notes),
            method=pair.method,
            llm_verdict=None,
            llm_justification=(
                "judge refused: record text names a possibly-living "
                "person; no LLM call made, fuzzy score stands (GEN-131)"
            ),
            prompt_version=None,
            judge_refused=True,
            model="",
        )
    model = llm_model_name(llm_client)
    try:
        raw = llm_client.complete_json(prompt, system=system_prompt)
        verdict = DuplicateVerdict.model_validate(raw)
    except Exception as exc:  # LLM error, bad JSON, or bad verdict
        logger.warning("duplicate judge failed for %s/%s: %s",
                       pair.person_a_id, pair.person_b_id,
                       type(exc).__name__)
        return DuplicatePair(
            person_a_id=pair.person_a_id,
            person_b_id=pair.person_b_id,
            score=pair.score,
            factors=dict(pair.factors),
            notes=dict(pair.notes),
            method=pair.method,
            llm_verdict=None,
            llm_justification="judge failed (endpoint/parse error); fuzzy score stands",
            prompt_version=DUPLICATE_JUDGE_PROMPT_VERSION,
            model=model,
        )
    return DuplicatePair(
        person_a_id=pair.person_a_id,
        person_b_id=pair.person_b_id,
        score=pair.score,
        factors=dict(pair.factors),
        notes=dict(pair.notes),
        method=pair.method,
        llm_verdict=verdict.verdict,
        llm_justification=verdict.justification,
        prompt_version=DUPLICATE_JUDGE_PROMPT_VERSION,
        model=model,
    )


# -- one interface (GEN-072) ---------------------------------------------------


def detect_duplicates(
    store: TreeStore,
    config: AppConfig,
    *,
    llm_client: LLMClient | None = None,
) -> list[DuplicatePair]:
    """Detect duplicate pairs by the configured method (GEN-072).

    Blocking + fuzzy scoring always run. In ``fuzzy`` mode every
    pair at or above ``review_threshold`` is returned. In ``both``
    mode the judge also runs and a ``different`` verdict drops the
    pair. In ``llm`` mode the judge is the decision-maker: the
    fuzzy score is recorded but does not gate which pairs reach
    the judge. With no LLM client (scan-gaps, placeholder model)
    every mode degrades to fuzzy candidates at the review
    threshold, and the worker judges them later. Pairs a human
    already marked ``keep_separate`` are never returned. Highest
    score first.
    """
    duplicates = config.duplicates
    judge_now = llm_client is not None and duplicates.method in ("llm", "both")
    gate_by_threshold = duplicates.method != "llm" or not judge_now
    found: list[DuplicatePair] = []
    cache = _ScoreCache(store)
    for person_a_id, person_b_id in find_candidate_pairs(
        store, birth_year_window=duplicates.birth_year_window
    ):
        if store.get_duplicate_decision(person_a_id, person_b_id) is not None:
            continue
        pair = score_pair(
            store, person_a_id, person_b_id,
            birth_year_window=duplicates.birth_year_window,
            _cache=cache,
        )
        pair = DuplicatePair(
            person_a_id=pair.person_a_id,
            person_b_id=pair.person_b_id,
            score=pair.score,
            factors=dict(pair.factors),
            notes=dict(pair.notes),
            method=duplicates.method,
            llm_verdict=pair.llm_verdict,
            llm_justification=pair.llm_justification,
            prompt_version=pair.prompt_version,
        )
        if gate_by_threshold and pair.score < duplicates.review_threshold:
            continue
        if judge_now and llm_client is not None:
            pair = judge_pair(
                store, pair, llm_client,
                cutoff_years=config.privacy.living_cutoff_years,
                include_living=config.privacy.include_living,
            )
            if pair.llm_verdict == "different":
                logger.info(
                    "duplicate judge: %s vs %s are different people "
                    "(fuzzy score %d); not listed",
                    pair.person_a_id, pair.person_b_id, pair.score,
                )
                continue
        found.append(pair)
    found.sort(key=lambda p: (-p.score, p.person_a_id, p.person_b_id))
    return found

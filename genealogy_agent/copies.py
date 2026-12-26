"""Telling one event's paperwork from two witnesses.

An index entry, the certificate it was made from and the county's copy all repeat one clerk. They count once, however
many there are. The records compared here are already held to be about one person, so names need no checking.
"""

from __future__ import annotations

from typing import Any

from .dates import years
from .matching import independent, place_words

# These happen once to a person, so an undated index entry still means the same event.
ONCE = {"birth", "death", "burial"}
# These can happen again, so only the same year makes two records one.
DATED = {"baptism", "marriage", "census"}


def same(a: Any, b: Any) -> bool:
    """Whether two records come from one act of writing down, by their text or by what they record."""
    kind, other = a["record_type"], b["record_type"]
    if kind != other and {kind, other} <= ONCE | DATED:
        return False  # two events, however alike the forms are
    if not independent(a["transcription"], b["transcription"]):
        return True
    if kind != other or kind not in ONCE | DATED:
        return False
    here, there = place_words(a["record_place"]), place_words(b["record_place"])
    if here and there and not here & there:
        return False
    (low_a, high_a), (low_b, high_b) = years(a["record_date"]), years(b["record_date"])
    if None in (low_a, high_a, low_b, high_b):
        return kind in ONCE
    slack = 1 if kind in ONCE else 0  # filed in January for a death in December
    return low_a - slack <= high_b and low_b - slack <= high_a  # type: ignore[operator]


def repeats(rows: list[Any]) -> dict[int, int]:
    """For each record that repeats an earlier one, which one, both by their place in the list."""
    found: dict[int, int] = {}
    for n, r in enumerate(rows):
        for earlier in range(n):
            if earlier not in found and (r["doc_id"] == rows[earlier]["doc_id"] or same(r, rows[earlier])):
                found[n] = earlier
                break
    return found

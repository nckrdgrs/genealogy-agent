"""Records that should have named the person and were not found. Light evidence, told to the judge as such."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from . import coverage
from .connectors.base import Connector
from .db import Database
from .tree import Known

MOST = 6


def _expected(kind: str, low: int | None, high: int | None, places: Iterable[str]) -> bool:
    """Whether a record of this kind and time would normally exist, so that missing it means something."""
    if not low or not high:
        return False
    if kind == "census":
        # Only a census year that is still there, in a country that took one every ten years.
        years = [y for y in range(low, high + 1) if y % 10 == 0 and 1850 <= y <= 1950 and y != 1890]
        return bool(years) and coverage.in_united_states(places)
    whole = coverage.regular_from(kind, places)
    return whole is not None and low >= whole


def lines(db: Database, person: Known, sources: Mapping[str, Connector]) -> list[str]:
    """What was looked for and not found. Nothing is said of sources that never promised to have it."""
    found = []
    for r in db.all("SELECT * FROM request WHERE person_id = ? AND status = 'nothing' ORDER BY id DESC", person.id):
        kind, _, rest = r["key"].partition("|")
        years = rest.rpartition("|")[2].split("-")
        low, high = (int(x) if x.isdigit() else None for x in (years if len(years) == 2 else ("", "")))
        if kind in ("birth", "death", "census") and _expected(kind, low, high, person.places):
            source = sources.get(r["source"])
            when = f"{low}" if low == high else f"{low}–{high}"
            found.append(f"{r['title']}, {when}, searched by a person in {source.name if source else r['source']}")
    for r in db.all("SELECT * FROM search WHERE person_id = ? AND outcome = 'nothing' ORDER BY id DESC", person.id):
        source = sources.get(r["source"])
        if source and source.complete:
            found.append(f"{source.name}: {r['description']}. {source.complete}")
    return list(dict.fromkeys(found))[:MOST]


def told(found: list[str]) -> str:
    if not found:
        return ""
    listed = "\n".join(f"- {x}" for x in found)
    return (f"Looked for and not found, although such a record would normally exist:\n{listed}\n"
            "An absence is light evidence. Names were misspelled, pages were lost and indexes have gaps. It can lower "
            "confidence in a claim that such a record should bear out, but it never disproves one.\n\n")

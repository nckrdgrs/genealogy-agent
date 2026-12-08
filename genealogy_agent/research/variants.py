"""Name-variant & search-variant generation (GEN-042).

Searches must not be silently narrow: for one person the worker
searches the base name plus spelling, maiden/married, initial, and
phonetic variants — and logs the exact list it used, so a later
reader can see what was already tried.

Variant kinds, in the order they are searched:

- ``base`` — the person's name as stored.
- ``maiden`` / ``married`` — the birth surname vs the current
  surname, and any maiden/married rows in the name-variants table.
- ``spelling`` — spelling / aka rows from the name-variants table.
- ``initial`` — first initial + surname (``"J. Hawthorne"``).
- ``phonetic`` — the Soundex code of the surname, as a search
  token (``"Hawthorne [soundex H365]"``).

The list is bounded: ``research.max_variants_per_task`` in config
(default 8). The bound is applied after de-duplication, keeping
the order above — the base name is never cut.
"""

from __future__ import annotations

from dataclasses import dataclass

from genealogy_agent.tree.places import normalise_name
from genealogy_agent.tree.store import TreeStore

__all__ = ["Variant", "generate_variants", "soundex", "variants_log_line"]


@dataclass(frozen=True)
class Variant:
    """One search variant: what to search, and why."""

    kind: str  # base | maiden | married | spelling | initial | phonetic
    value: str


def soundex(name: str) -> str:
    """American Soundex code for one word (``Smith`` → ``S530``).

    Standard algorithm: keep the first letter, map the rest to
    digits (b/f/p/v → 1, c/g/j/k/q/s/x/z → 2, d/t → 3, l → 4,
    m/n → 5, r → 6; vowels and h/w drop out), collapse adjacent
    duplicates (including across an h/w), pad/truncate to 3 digits.
    """
    word = "".join(ch for ch in name.strip().upper() if ch.isalpha())
    if not word:
        return ""
    codes = {
        **dict.fromkeys("BFPV", "1"),
        **dict.fromkeys("CGJKQSXZ", "2"),
        **dict.fromkeys("DT", "3"),
        "L": "4",
        **dict.fromkeys("MN", "5"),
        "R": "6",
    }
    first = word[0]
    digits: list[str] = []
    previous = codes.get(first, "")
    for char in word[1:]:
        if char in "HW":
            continue
        code = codes.get(char, "")
        if code and code != previous:
            digits.append(code)
        previous = code
    return (first + "".join(digits) + "000")[:4]


def generate_variants(
    store: TreeStore, person_id: str, *, max_variants: int = 8
) -> list[Variant]:
    """Search variants for one person, bounded and de-duplicated.

    Raises ValueError on a missing person, and on a non-positive
    ``max_variants`` (a bound of zero would mean "never search").
    """
    if max_variants < 1:
        raise ValueError("max_variants must be at least 1")
    person = store.get_person(person_id)
    if person is None:
        raise ValueError(f"no such person: {person_id}")
    surname = person.surname.strip()
    given = person.given_names.strip()
    base = f"{given} {surname}".strip()
    found: list[Variant] = []
    seen: set[str] = set()

    def add(kind: str, value: str) -> None:
        value = value.strip()
        if not value:
            return
        key = normalise_name(value)
        if key in seen:
            return
        seen.add(key)
        found.append(Variant(kind=kind, value=value))

    add("base", base)
    if person.birth_surname and normalise_name(
        person.birth_surname
    ) != normalise_name(surname):
        add("maiden", f"{given} {person.birth_surname}".strip())
    for row in store.list_name_variants(person_id):
        kind = row.variant_type
        if kind not in ("maiden", "married", "spelling", "aka"):
            continue
        if kind == "aka":
            kind = "spelling"
        add(kind, row.value_raw)
    if given and surname:
        add("initial", f"{given[0]}. {surname}")
    if surname:
        code = soundex(surname)
        if code:
            add("phonetic", f"{surname} [soundex {code}]")
    return found[:max_variants]


def variants_log_line(variants: list[Variant]) -> str:
    """One log line for the variant list used by a search."""
    if not variants:
        return "variants: none"
    joined = "; ".join(f"{v.kind}: {v.value}" for v in variants)
    return f"variants ({len(variants)}): {joined}"

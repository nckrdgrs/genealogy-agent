"""Name and place normalisation (GEN-012, SPEC §8 / FR-T4).

v1 normalisation is cosmetic only — there is no external gazetteer
(SPEC §3.3 defers place standardisation to v2). The raw text is always
kept alongside the normalised form, so a round-trip preserves exactly
what the source said.

- Names: lower-cased, punctuation stripped (except hyphens and
  apostrophes inside a word), whitespace collapsed. Used for
  comparison / duplicate-candidate matching, never for display.
- Places: whitespace collapsed, each comma-separated component
  title-cased, with a small list of all-caps abbreviations (USA, UK,
  US) kept upper-case. Used for comparison, never as a claim that the
  place is "correct" — a normalised place is not a standardised one.
"""

from __future__ import annotations

import re

__all__ = ["normalise_name", "normalise_place"]

_UPPER_ABBREVIATIONS = {"usa", "uk", "us", "u.s.a.", "u.k.", "u.s."}


def normalise_name(raw: str) -> str:
    """Lower-case comparison form of a name; raw text is kept elsewhere."""
    text = raw.strip().lower()
    text = re.sub(r"[^\w\s'-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalise_place(raw: str) -> str:
    """Cosmetic normal form of a place; raw text is kept elsewhere."""
    parts = [p.strip() for p in raw.strip().split(",")]
    normalised: list[str] = []
    for part in parts:
        words = re.sub(r"\s+", " ", part).split(" ")
        fixed = [
            word.upper() if word.lower() in _UPPER_ABBREVIATIONS else word.capitalize()
            for word in words
            if word
        ]
        normalised.append(" ".join(fixed))
    return ", ".join(p for p in normalised if p)

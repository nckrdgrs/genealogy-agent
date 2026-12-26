"""Comparing what OCR read with what the deposition says."""

from __future__ import annotations

import re
from difflib import get_close_matches
from typing import Any

from .names import words


def compare(person: Any, text: str) -> dict[str, Any]:
    """Whether the OCR reading has the same name, age and years as the deposition gives one person.

    A difference means one of the two readers slipped. It does not say which, so it is something to look at.
    """
    if not text.strip():
        return {"agrees": False, "notes": []}
    seen = words(text)
    notes, exact, looked = [], 0, 0
    for word in dict.fromkeys(words(f"{person['given']} {person['surname']}")):
        if len(word) < 3:
            continue
        looked += 1
        if word in seen:
            exact += 1
        elif close := get_close_matches(word, seen, 1, 0.7):
            notes.append(f"OCR read “{close[0].capitalize()}” where this says “{word.capitalize()}”.")
        else:
            notes.append(f"OCR did not find “{word.capitalize()}” on the page.")
    numbers = set(re.findall(r"\d+", text))
    for label, value in (("age", person["age"]), ("birth year", person["birth_date"]),
                         ("death year", person["death_date"])):
        pattern = r"\d+" if label == "age" else r"\b\d{4}\b"
        if any(n not in numbers for n in re.findall(pattern, value or "")):
            notes.append(f"OCR did not find the {label} {value} on the page.")
    return {"agrees": bool(looked) and exact == looked and not notes, "notes": notes}

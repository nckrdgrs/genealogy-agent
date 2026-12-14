"""Privacy: living-person guardrails (GEN-016, SPEC §14).

Owner decision 2026-12-13 (Sprint 9): guardrails are governed by
``privacy.include_living`` in config, default True (no redaction
or blocking — the owner's own tree, local model). Every guard
function here takes ``include_living``; when True it is a no-op.
When False, the Sprint 8 behaviour below applies in full.

Rule (SPEC §7.1 FR-T6 / §15 ``privacy.living_cutoff_years``):

- A person is *possibly living* — and therefore private — when:
  - their ``privacy_flag`` is set, or
  - their status is ``living``, or
  - they have no approved/preferred death claim AND no recorded
    deceased status AND (no known birth year OR born less than
    ``cutoff_years`` ago).
- A person is *not* living when a death claim is approved/preferred,
  their status is ``deceased``, or a known birth year puts them at
  least ``cutoff_years`` old (default 110).

The rule is deliberately conservative: an unknown birth date with no
death date is treated as possibly living. The only way out is an
approved death fact or a birth year old enough to rule life out.

What this module enforces:

- :func:`is_possibly_living` — the per-person decision.
- :func:`filter_for_export` — drop possibly-living persons from an
  export/report unless ``include_living`` was passed explicitly.
- :func:`persons_safe_for_adapter` / :func:`assert_safe_for_adapter`
  — no living-person data is ever sent to a source adapter (SPEC §14).
  Adapters in later sprints must call this; there is no other path
  to adapter input.
- :func:`assert_safe_for_llm` / :func:`living_names_in_text` — the
  same guard at the LLM boundary (GEN-153, halftime blocker): no
  possibly-living person's data — including relatives named in a
  judge prompt — ever reaches the configured LLM endpoint, local
  or remote. Callers at the boundary (duplicate judge, worker
  judge) must check before building/sending a prompt and record
  the refusal instead of calling.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Literal

from genealogy_agent.tree.dates import parse_date
from genealogy_agent.tree.models import Claim, Person

__all__ = [
    "PrivacyError",
    "assert_safe_for_adapter",
    "assert_safe_for_llm",
    "birth_year_from_claims",
    "filter_for_export",
    "is_possibly_living",
    "living_name_forms",
    "living_names_in_text",
    "persons_safe_for_adapter",
    "redact_living_names",
]


class PrivacyError(ValueError):
    """Raised when living-person data is about to leave the machine."""


def birth_year_from_claims(claims: list[Claim]) -> int | None:
    """Latest possible birth year from the preferred, else
    highest-confidence approved, birth claim — ``None`` when no usable
    birth claim exists.

    The *latest* possible year is the conservative choice for a living
    test: ``abt 1842`` could mean born as late as 1844, and ``bef
    1900`` as late as 1899. A person is possibly living only if even
    their latest possible birth year is within the cutoff.
    """
    births = [
        c for c in claims
        if c.claim_type == "birth" and c.status in ("preferred", "approved")
    ]
    if not births:
        return None
    # Conservative (Sprint 8 audit): the latest end-year across ALL
    # approved/preferred birth claims — a preferred old claim must
    # not mask a conflicting approved recent one.
    years: list[int] = []
    for claim in births:
        if not claim.date_norm:
            continue
        try:
            end_year = parse_date(claim.date_norm).end_year
        except ValueError:
            continue
        if end_year is not None:
            years.append(end_year)
    return max(years) if years else None


def has_death_claim(claims: list[Claim]) -> bool:
    """True when an approved/preferred death claim exists."""
    return any(
        c.claim_type == "death" and c.status in ("preferred", "approved")
        for c in claims
    )


def is_possibly_living(
    person: Person,
    claims: list[Claim],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
) -> bool:
    """Apply the living rule. Conservative: unknown means possibly living."""
    if person.privacy_flag:
        return True
    if person.status == "living":
        return True
    if has_death_claim(claims):
        return False
    today = today or date.today()
    birth_year = birth_year_from_claims(claims)
    if person.status == "deceased":
        # Sprint 8 audit: a bare deceased status must not override
        # a recent birth year with no death claim (bad import /
        # manual edit) — that person stays possibly living.
        return (
            birth_year is not None
            and birth_year > today.year - cutoff_years
        )
    if birth_year is None:
        return True
    return birth_year > today.year - cutoff_years


def filter_for_export(
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    include_living: bool,
    cutoff_years: int = 110,
    today: date | None = None,
) -> list[Person]:
    """Persons allowed in an export/report.

    Living persons are excluded unless ``include_living`` was passed
    explicitly (CLI ``--include-living`` or
    ``tree.include_living_in_exports`` in config).
    """
    if include_living:
        return list(persons)
    return [
        p for p in persons
        if not is_possibly_living(
            p, claims_by_person.get(p.id, []),
            cutoff_years=cutoff_years, today=today,
        )
    ]


def persons_safe_for_adapter(
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
    include_living: bool = False,
) -> list[Person]:
    """Only non-living persons may be sent to a source adapter.

    With ``include_living`` (config ``privacy.include_living``,
    default True since Sprint 9) everyone is safe to send.
    """
    if include_living:
        return list(persons)
    return [
        p for p in persons
        if not is_possibly_living(
            p, claims_by_person.get(p.id, []),
            cutoff_years=cutoff_years, today=today,
        )
    ]


def assert_safe_for_adapter(
    person: Person,
    claims: list[Claim],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
    include_living: bool = False,
) -> None:
    """Raise :class:`PrivacyError` if this person must not go to an adapter."""
    if include_living:
        return
    if is_possibly_living(person, claims, cutoff_years=cutoff_years, today=today):
        raise PrivacyError(
            f"person {person.id} is possibly living; "
            "living-person data is never sent to a source adapter "
            "(set privacy.include_living: true to allow it)"
        )


def assert_safe_for_llm(
    person: Person,
    claims: list[Claim],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
    include_living: bool = False,
) -> None:
    """Raise :class:`PrivacyError` if this person must not go to the LLM.

    The LLM-boundary guard (GEN-153): identical rule to the adapter
    guard, enforced where prompts are built/sent — duplicate judge,
    worker judge, and any future tool — not only at task selection.
    A remote endpoint must never receive possibly-living data
    (SPEC §14); a local endpoint gets the same treatment so the
    behaviour does not change when the model does.
    """
    if include_living:
        return
    if is_possibly_living(person, claims, cutoff_years=cutoff_years, today=today):
        raise PrivacyError(
            f"person {person.id} is possibly living; "
            "living-person data is never sent to the LLM endpoint "
            "(set privacy.include_living: true to allow it)"
        )


def _normalise(text: str) -> str:
    """Lowercase, strip diacritics/punctuation, collapse spaces."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


def living_name_forms(
    person: Person, variant_values: list[str] | None = None
) -> list[str]:
    """Name forms that identify this person in free text (GEN-131).

    Display name, birth-surname (maiden) combination, reversed
    "Surname, Given", first-given-token + surname, and every
    name-variant value. Exact-full-name-only matching was the
    root cause of the Sprint 8 audit's indirect leaks.
    """
    forms: set[str] = set()
    givens = [person.given_names.strip()]
    first = person.given_names.strip().split()
    if first:
        givens.append(first[0])
    surnames = [person.surname.strip()]
    if person.birth_surname:
        surnames.append(person.birth_surname.strip())
    for given in givens:
        for surname in surnames:
            if given and surname:
                forms.add(f"{given} {surname}")
                forms.add(f"{surname}, {given}")
                forms.add(f"{surname} {given}")
    for value in variant_values or []:
        cleaned = value.replace("/", " ").strip()
        if cleaned:
            forms.add(cleaned)
    return sorted(forms, key=len, reverse=True)


def _living_persons(
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    cutoff_years: int,
    today: date | None,
    include_living: bool = False,
) -> list[Person]:
    if include_living:
        return []
    return [
        p for p in persons
        if is_possibly_living(
            p, claims_by_person.get(p.id, []),
            cutoff_years=cutoff_years, today=today,
        )
    ]


def living_names_in_text(
    text: str,
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
    variants_by_person: dict[str, list[str]] | None = None,
    include_living: bool = False,
) -> list[str]:
    """Display names of possibly-living persons named in ``text``.

    Catches the relatives case (GEN-153) and, since Sprint 8,
    maiden/birth-surname, reversed, first-name-only-given, and
    name-variant forms, normalised for case/diacritics/
    punctuation. A bare surname shared with deceased ancestors
    still does not block.
    """
    haystack = f" {_normalise(text)} "
    found: list[str] = []
    for person in _living_persons(
        persons, claims_by_person, cutoff_years=cutoff_years, today=today,
        include_living=include_living,
    ):
        variants = (variants_by_person or {}).get(person.id)
        if any(
            f" {_normalise(form)} " in haystack
            for form in living_name_forms(person, variants)
            if _normalise(form)
        ):
            name = f"{person.given_names} {person.surname}".strip()
            found.append(name or person.id)
    return found


def redact_living_names(
    text: str,
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
    variants_by_person: dict[str, list[str]] | None = None,
    replacement: str = "[possibly living — private]",
    include_living: bool = False,
) -> str:
    """Replace every living name form in ``text`` (GEN-131).

    Normalised matching with original-text replacement: each
    form is matched case/diacritic-insensitively via a regex
    over its normalised tokens.
    """
    if include_living:
        return text
    out = text
    for person in _living_persons(
        persons, claims_by_person, cutoff_years=cutoff_years, today=today,
        include_living=include_living,
    ):
        variants = (variants_by_person or {}).get(person.id)
        for form in living_name_forms(person, variants):
            tokens = _normalise(form).split()
            if not tokens:
                continue
            pattern = r"[^A-Za-z0-9]+".join(re.escape(tok) for tok in tokens)
            out = re.sub(pattern, replacement, out, flags=re.IGNORECASE)
    return out


def living_status_label(
    person: Person, claims: list[Claim], *, cutoff_years: int = 110,
    today: date | None = None,
) -> Literal["living", "deceased", "unknown"]:
    """Best-effort label for display (not a privacy decision)."""
    if person.status == "deceased" or has_death_claim(claims):
        return "deceased"
    if person.status == "living" or is_possibly_living(
        person, claims, cutoff_years=cutoff_years, today=today
    ):
        return "living"
    return "unknown"

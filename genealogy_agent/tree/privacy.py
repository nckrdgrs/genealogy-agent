"""Privacy: living persons are private by default (GEN-016, SPEC §14).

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
    "living_names_in_text",
    "persons_safe_for_adapter",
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
    births.sort(
        key=lambda c: (0 if c.status == "preferred" else 1, -c.confidence)
    )
    claim = births[0]
    if not claim.date_norm:
        return None
    try:
        parsed = parse_date(claim.date_norm)
    except ValueError:
        return None
    return parsed.end_year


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
    if person.status == "deceased" or has_death_claim(claims):
        return False
    today = today or date.today()
    birth_year = birth_year_from_claims(claims)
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
) -> list[Person]:
    """Only non-living persons may be sent to a source adapter."""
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
) -> None:
    """Raise :class:`PrivacyError` if this person must not go to an adapter."""
    if is_possibly_living(person, claims, cutoff_years=cutoff_years, today=today):
        raise PrivacyError(
            f"person {person.id} is possibly living; "
            "living-person data is never sent to a source adapter"
        )


def assert_safe_for_llm(
    person: Person,
    claims: list[Claim],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
) -> None:
    """Raise :class:`PrivacyError` if this person must not go to the LLM.

    The LLM-boundary guard (GEN-153): identical rule to the adapter
    guard, enforced where prompts are built/sent — duplicate judge,
    worker judge, and any future tool — not only at task selection.
    A remote endpoint must never receive possibly-living data
    (SPEC §14); a local endpoint gets the same treatment so the
    behaviour does not change when the model does.
    """
    if is_possibly_living(person, claims, cutoff_years=cutoff_years, today=today):
        raise PrivacyError(
            f"person {person.id} is possibly living; "
            "living-person data is never sent to the LLM endpoint"
        )


def living_names_in_text(
    text: str,
    persons: list[Person],
    claims_by_person: dict[str, list[Claim]],
    *,
    cutoff_years: int = 110,
    today: date | None = None,
) -> list[str]:
    """Display names of possibly-living persons named in ``text``.

    Catches the relatives case (GEN-153): a hypothesis or prompt
    about a deceased subject can still name a living spouse/child.
    Matching is on the full display name (given + surname),
    case-insensitive — a bare surname shared with deceased
    ancestors does not block the call.
    """
    haystack = text.lower()
    found: list[str] = []
    for person in persons:
        name = f"{person.given_names} {person.surname}".strip()
        if not name or name.lower() not in haystack:
            continue
        if is_possibly_living(
            person, claims_by_person.get(person.id, []),
            cutoff_years=cutoff_years, today=today,
        ):
            found.append(name)
    return found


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

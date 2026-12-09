"""GEDCOM 7 export (GEN-015/016/023, SPEC §7.5 FR-I2).

The export is a view of the tree, not the canonical copy — the JSON
file in ``sync.py`` is canonical and round-trips everything; GEDCOM
carries persons, families, preferred-claim events, citations, notes,
and name variants (GEN-023). GEDCOM *import* is GEN-021 (Sprint 2),
and the two are written to round-trip each other (see
``tests/test_gedcom_roundtrip.py``).

Rules:

- Only **approved/preferred** claims are exported (a proposed claim
  is not a tree fact yet). Single-valued facts (birth, death, burial,
  baptism — and marriage/divorce on a family) export the *preferred*
  claim only, so a rival birth year does not leak out as fact.
  Multi-valued facts (residence, occupation, immigration, military,
  relationship — a person can live in many places over a lifetime)
  export *every* approved/preferred claim, oldest first; exporting
  only the preferred one would silently drop real history (found by
  the Sprint 2 round-trip test: two census residences lost).
  Claim types map to GEDCOM tags: birth → ``BIRT``,
  death → ``DEAT``, burial → ``BURI``, baptism → ``BAPM``, marriage
  (on a family) → ``MARR``, divorce → ``DIV``, residence → ``RESI``,
  occupation → ``OCCU``, immigration → ``IMMI``; ``military`` and
  ``relationship`` have no dedicated tag, so they export as
  ``EVEN`` with a ``TYPE`` child, which the importer maps back.
  The ``name`` claim is the person's ``NAME`` line, not an event.
- Living persons are excluded unless ``include_living`` is set
  (GEN-016). A family is exported when at least one spouse is
  included; references to excluded persons are omitted.
- Dates use GEDCOM 7 words (``ABT``, ``BEF``, ``AFT``, ``BET … AND …``).
  A quarter (``1871-Q1``) has no GEDCOM word, so it is rendered as
  ``BET JAN 1871 AND MAR 1871``. An exact ISO date renders as
  ``12 MAR 1842``.
- Citations export as ``SOUR`` + ``PAGE`` + (``DATA`` / ``TEXT``
  for the quote). Person/family/source notes export as ``NOTE``
  (multiline via ``CONT``). Name variants export as extra ``NAME``
  lines with a ``TYPE`` child (``aka`` / ``maiden`` / ``married`` /
  ``birth`` / ``spelling``).
- Xref ids (``@I1@``, ``@F1@``, ``@S1@``) are assigned in sorted
  person/family/source UUID order, so the same tree always exports
  the same file.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from genealogy_agent.tree.dates import DateParseError, parse_date
from genealogy_agent.tree.models import (
    Citation,
    Claim,
    Family,
    NameVariant,
    Person,
    PersonFamily,
    Source,
)
from genealogy_agent.tree.privacy import filter_for_export, redact_living_names

__all__ = ["export_gedcom", "gedcom_date"]

# Preferred-claim type → GEDCOM tag. Types without a dedicated tag
# (military, relationship) export as EVEN + TYPE (see _EVENT_TAGS).
# Single-valued: export the preferred claim only.
_PERSON_SINGLE_EVENT_TAGS: list[tuple[str, str]] = [
    ("birth", "BIRT"),
    ("death", "DEAT"),
    ("burial", "BURI"),
    ("baptism", "BAPM"),
]
# Multi-valued: export every approved/preferred claim, oldest first.
_PERSON_MULTI_EVENT_TAGS: list[tuple[str, str]] = [
    ("residence", "RESI"),
    ("occupation", "OCCU"),
    ("immigration", "IMMI"),
]
_PERSON_EVEN_TYPES = ("military", "relationship")
_FAMILY_EVENT_TAGS: list[tuple[str, str]] = [
    ("marriage", "MARR"),
    ("divorce", "DIV"),
]

_MONTH_ABBR = [
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
]


def gedcom_date(date_norm: str) -> str:
    """Render a normalised date as a GEDCOM 7 date string."""
    if not date_norm:
        return ""
    try:
        parsed = parse_date(date_norm)
    except DateParseError:
        return ""
    if parsed.qualifier == "range" and parsed.start is not None and parsed.end is not None:
        start, end = parsed.start, parsed.end
        if start.year == end.year and start.month == 1 and end.month == 3:
            return f"BET JAN {start.year} AND MAR {end.year}"
        if start.year == end.year and start.month == 4 and end.month == 6:
            return f"BET APR {start.year} AND JUN {end.year}"
        if start.year == end.year and start.month == 7 and end.month == 9:
            return f"BET JUL {start.year} AND SEP {end.year}"
        if start.year == end.year and start.month == 10 and end.month == 12:
            return f"BET OCT {start.year} AND DEC {end.year}"
        start_s = f"{start.day} {_MONTH_ABBR[start.month - 1]} {start.year}"
        end_s = f"{end.day} {_MONTH_ABBR[end.month - 1]} {end.year}"
        return f"BET {start_s} AND {end_s}"
    if parsed.qualifier == "exact" and parsed.start is not None:
        start = parsed.start
        if len(date_norm) == 4:  # bare year
            return f"{start.year}"
        if len(date_norm) == 7:  # year-month
            return f"{_MONTH_ABBR[start.month - 1]} {start.year}"
        return f"{start.day} {_MONTH_ABBR[start.month - 1]} {start.year}"
    return parsed.norm


def _person_display_name(person: Person, name_claims: list[Claim]) -> tuple[str, str]:
    """(given, surname) from the preferred *name* claim, else the person row."""
    preferred = [
        c for c in name_claims
        if c.claim_type == "name" and c.status == "preferred"
    ]
    if preferred:
        raw = preferred[0].value_raw.strip()
        if "/" in raw:
            # "Given /Surname/" — partition() would keep the trailing
            # slash on the surname, so split and take the two parts.
            parts = raw.split("/")
            return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""
        parts = raw.split()
        if len(parts) >= 2:
            return " ".join(parts[:-1]), parts[-1]
        return raw, ""
    return person.given_names, person.surname


def export_gedcom(
    session: Session,
    *,
    include_living: bool = False,
    cutoff_years: int = 110,
    today: date | None = None,
) -> str:
    """Export the tree as GEDCOM 7 text (privacy-filtered)."""
    today = today or date.today()
    persons = session.query(Person).order_by(Person.id).all()
    claims = session.query(Claim).all()
    claims_by_subject: dict[str, list[Claim]] = {}
    for claim in claims:
        claims_by_subject.setdefault(claim.subject_id, []).append(claim)
    claims_by_person = {
        p.id: claims_by_subject.get(p.id, []) for p in persons
    }
    included = filter_for_export(
        persons, claims_by_person,
        include_living=include_living, cutoff_years=cutoff_years, today=today,
    )
    included_ids = {p.id for p in included}

    families = session.query(Family).order_by(Family.id).all()
    memberships = session.query(PersonFamily).all()
    members_by_family: dict[str, list[PersonFamily]] = {}
    families_by_person: dict[str, list[PersonFamily]] = {}
    for m in memberships:
        members_by_family.setdefault(m.family_id, []).append(m)
        families_by_person.setdefault(m.person_id, []).append(m)

    sources = session.query(Source).order_by(Source.id).all()
    citations = session.query(Citation).all()
    citations_by_claim: dict[str, list[Citation]] = {}
    for c in citations:
        citations_by_claim.setdefault(c.claim_id, []).append(c)

    person_xref = {p.id: f"@I{i + 1}@" for i, p in enumerate(included)}
    # Families: keep only those with at least one included spouse.
    kept_families: list[Family] = []
    for family in families:
        spouses = [
            m for m in members_by_family.get(family.id, [])
            if m.role == "spouse" and m.person_id in included_ids
        ]
        if spouses:
            kept_families.append(family)
    family_xref = {f.id: f"@F{i + 1}@" for i, f in enumerate(kept_families)}
    if not include_living:
        # GEN-131: export only sources cited by included subjects;
        # a source cited only by a hidden person (title/notes/path
        # may name them) stays out.
        visible_subjects = included_ids | {f.id for f in kept_families}
        cited_source_ids = {
            citation.source_id
            for claim in claims
            if claim.subject_id in visible_subjects
            for citation in citations_by_claim.get(claim.id, [])
        }
        sources = [s for s in sources if s.id in cited_source_ids]
    source_xref = {s.id: f"@S{i + 1}@" for i, s in enumerate(sources)}

    lines: list[str] = [
        "0 HEAD",
        "1 SOUR genealogy-agent",
        "2 VERS 1.0.0",
        "1 GEDC",
        "2 VERS 7.0",
        "1 CHAR UTF-8",
    ]

    variants_by_person: dict[str, list[NameVariant]] = {}
    for variant in session.query(NameVariant).order_by(NameVariant.id).all():
        variants_by_person.setdefault(variant.person_id, []).append(variant)

    def preferred_claim(subject_id: str, claim_type: str) -> Claim | None:
        for claim in claims_by_subject.get(subject_id, []):
            if claim.claim_type == claim_type and claim.status == "preferred":
                return claim
        return None

    def _approved_claims(subject_id: str, claim_type: str) -> list[Claim]:
        """Every approved/preferred claim of this type, oldest first."""
        rows = [
            c for c in claims_by_subject.get(subject_id, [])
            if c.claim_type == claim_type and c.status in ("approved", "preferred")
        ]
        return sorted(rows, key=lambda c: (c.date_norm, c.id))

    def citation_lines(claim: Claim, level: int) -> list[str]:
        """SOUR + PAGE + DATA/TEXT lines for one claim's citations."""
        out: list[str] = []
        for citation in citations_by_claim.get(claim.id, []):
            xref = source_xref.get(citation.source_id)
            if xref:
                out.append(f"{level} SOUR {xref}")
                if citation.page:
                    out.append(f"{level + 1} PAGE {citation.page}")
                if citation.quote:
                    out.append(f"{level + 1} DATA")
                    out.extend(_note_lines(citation.quote, level + 2, tag="TEXT"))
        return out

    def event_lines(claim: Claim, tag: str) -> list[str]:
        out = [f"1 {tag}"]
        if claim.date_norm:
            rendered = gedcom_date(claim.date_norm)
            if rendered:
                out.append(f"2 DATE {rendered}")
        place = claim.place_norm or claim.place_raw
        if place:
            out.append(f"2 PLAC {place}")
        if claim.value_raw and claim.claim_type in ("occupation", "residence"):
            # OCCU/RESI carry their value on the tag line itself.
            out[0] = f"1 {tag} {claim.value_raw}"
        out.extend(citation_lines(claim, 2))
        return out

    def even_lines(claim: Claim) -> list[str]:
        """A generic event: EVEN + TYPE + DATE/PLAC/SOUR."""
        out = ["1 EVEN", f"2 TYPE {claim.claim_type}"]
        if claim.date_norm:
            rendered = gedcom_date(claim.date_norm)
            if rendered:
                out.append(f"2 DATE {rendered}")
        place = claim.place_norm or claim.place_raw
        if place:
            out.append(f"2 PLAC {place}")
        out.extend(citation_lines(claim, 2))
        return out

    for person in included:
        lines.append(f"0 {person_xref[person.id]} INDI")
        given, surname = _person_display_name(
            person, claims_by_subject.get(person.id, [])
        )
        lines.append(f"1 NAME {given} /{surname}/" if surname else f"1 NAME {given} //")
        for variant in variants_by_person.get(person.id, []):
            lines.append(f"1 NAME {variant.value_raw}")
            lines.append(f"2 TYPE {variant.variant_type}")
        sex = {"M": "M", "F": "F"}.get(person.sex, "U")
        lines.append(f"1 SEX {sex}")
        if person.privacy_flag:
            lines.append("1 RESN privacy")
        if person.notes:
            lines.extend(_note_lines(person.notes, 1))
        for membership in families_by_person.get(person.id, []):
            xref = family_xref.get(membership.family_id)
            if xref is None:
                continue
            lines.append(f"1 {'FAMS' if membership.role == 'spouse' else 'FAMC'} {xref}")
        for claim_type, tag in _PERSON_SINGLE_EVENT_TAGS:
            event_claim = preferred_claim(person.id, claim_type)
            if event_claim is not None:
                lines.extend(event_lines(event_claim, tag))
        for claim_type, tag in _PERSON_MULTI_EVENT_TAGS:
            for event_claim in _approved_claims(person.id, claim_type):
                lines.extend(event_lines(event_claim, tag))
        for claim_type in _PERSON_EVEN_TYPES:
            for event_claim in _approved_claims(person.id, claim_type):
                lines.extend(even_lines(event_claim))

    for family in kept_families:
        lines.append(f"0 {family_xref[family.id]} FAM")
        for membership in members_by_family.get(family.id, []):
            if membership.person_id not in included_ids:
                continue
            xref = person_xref[membership.person_id]
            if membership.role == "spouse":
                person = next(p for p in included if p.id == membership.person_id)
                lines.append(f"1 {'HUSB' if person.sex == 'M' else 'WIFE'} {xref}")
            else:
                lines.append(f"1 CHIL {xref}")
        spouse_ids = [
            m.person_id for m in members_by_family.get(family.id, [])
            if m.role == "spouse"
        ]
        spouse_hidden = any(sid not in included_ids for sid in spouse_ids)
        if family.notes and not spouse_hidden:
            lines.extend(_note_lines(family.notes, 1))
        if spouse_hidden:
            # Marriage/divorce date+place would identify the
            # hidden spouse's event (GEN-131).
            continue
        for claim_type, tag in _FAMILY_EVENT_TAGS:
            event_claim = preferred_claim(family.id, claim_type)
            if event_claim is not None:
                lines.extend(event_lines(event_claim, tag))

    for source in sources:
        lines.append(f"0 {source_xref[source.id]} SOUR")
        lines.append(f"1 TITL {source.title}")
        if source.type and source.type != "unknown":
            lines.append(f"1 TYPE {source.type}")
        if source.repository:
            lines.append(f"1 REPO {source.repository}")
        if source.url_or_path:
            lines.append(f"1 NOTE {source.url_or_path}")
        if source.notes:
            lines.extend(_note_lines(source.notes, 1))

    lines.append("0 TRLR")
    rendered = "\n".join(lines) + "\n"
    if include_living:
        return rendered
    variants_map: dict[str, list[str]] = {}
    for variant in session.query(NameVariant).all():
        variants_map.setdefault(variant.person_id, []).append(variant.value_raw)
    return redact_living_names(
        rendered, persons, claims_by_person,
        cutoff_years=cutoff_years, today=today,
        variants_by_person=variants_map,
    )


def _note_lines(text: str, level: int, *, tag: str = "NOTE") -> list[str]:
    """NOTE/TEXT lines: first line on the tag, the rest as CONT."""
    parts = text.split("\n")
    out = [f"{level} {tag} {parts[0]}"]
    for part in parts[1:]:
        out.append(f"{level + 1} CONT {part}")
    return out

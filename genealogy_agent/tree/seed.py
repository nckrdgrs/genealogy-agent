"""Seed from user-supplied facts (GEN-020, Sprint 2).

The seed is the owner's own knowledge: the root person plus known
parents/grandparents. Rules, decided here (the owner may correct them):

- **The agent never invents seed facts.** Only facts the user typed
  (interactive prompt) or wrote (``seed.json``) are created. A blank
  field means "unknown" — no date, no place, no person is guessed.
- Seed facts are claims with status ``approved`` and confidence 100
  ("the owner stated it"), cited to the source row
  ``User-supplied facts`` (type ``user-supplied``). They are the
  ground the agent builds on, so they start approved — unlike
  imported facts (GEN-021/022), which start proposed.
- The seed is logged as **run 0**: a ``runs`` row with run id
  ``seed-0``, and every audit entry of the seed carries that run id.
- A tree can be seeded once. Seeding into a tree that already has
  persons is refused — use import (GEN-021) to add to an existing
  tree instead. This stops a second seed from silently duplicating
  the root family.
- Families are derived from the relationships the user states:
  a person with a father and a mother gets a family with those two
  as spouses and the person as a child; a stated spouse makes a
  family with the two spouses. No other family is created.

``seed.json`` shape (see also ``config.example.yaml``-style docs in
the README)::

    {
      "root_key": "root",
      "persons": [
        {"key": "root", "given_names": "Ada", "surname": "Hawthorne",
         "sex": "F", "birth_date": "1912", "birth_place": "Millbrook",
         "father_key": "father", "mother_key": "mother"},
        {"key": "father", "given_names": "Samuel", "surname": "Hawthorne",
         "sex": "M", "birth_date": "1880"}
      ]
    }

Dates use the same uncertain-date words as everywhere else
(``abt 1842``, ``bef 1900``, ``Q1 1871``); an unparseable date is a
validation error, not a silent skip.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import typer
from pydantic import BaseModel, ConfigDict, field_validator

from genealogy_agent.tree.dates import DateParseError, parse_date
from genealogy_agent.tree.models import Family
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    RunCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "SeedFile",
    "SeedPerson",
    "SeedResult",
    "interactive_seed_data",
    "seed_from_data",
]

logger = logging.getLogger(__name__)

SEED_RUN_ID = "seed-0"
SEED_SOURCE_TITLE = "User-supplied facts"


class SeedPerson(BaseModel):
    """One person as the user states them (keys link the family)."""

    model_config = ConfigDict(extra="forbid")

    key: str
    given_names: str = ""
    surname: str = ""
    sex: str = "U"
    birth_date: str = ""
    birth_place: str = ""
    death_date: str = ""
    death_place: str = ""
    father_key: str = ""
    mother_key: str = ""
    spouse_key: str = ""

    @field_validator("sex")
    @classmethod
    def _sex_must_be_valid(cls, value: str) -> str:
        if value not in ("M", "F", "X", "U"):
            raise ValueError("sex must be M, F, X, or U")
        return value

    @field_validator("birth_date", "death_date")
    @classmethod
    def _date_must_parse(cls, value: str) -> str:
        if value.strip():
            try:
                parse_date(value)
            except DateParseError as exc:
                raise ValueError(f"unparseable date {value!r}: {exc}") from exc
        return value


class SeedFile(BaseModel):
    """A whole seed: the people plus which one is the root."""

    model_config = ConfigDict(extra="forbid")

    root_key: str
    persons: list[SeedPerson]

    @field_validator("persons")
    @classmethod
    def _must_have_people(cls, value: list[SeedPerson]) -> list[SeedPerson]:
        if not value:
            raise ValueError("seed needs at least one person")
        return value


@dataclass
class SeedResult:
    """What one seed run did."""

    run_id: str
    root_person_id: str
    persons_created: int
    families_created: int
    claims_created: int


def _find_family_by_members(
    store: TreeStore, spouses: set[str], children: set[str]
) -> Family | None:
    """An existing family with exactly these members, if any."""
    for family in store.list_families():
        members = store.list_family_members(family.id)
        fam_spouses = {m.person_id for m in members if m.role == "spouse"}
        fam_children = {m.person_id for m in members if m.role == "child"}
        if fam_spouses == spouses and fam_children == children:
            return family
    return None


def _add_membership(
    store: TreeStore, person_id: str, family_id: str, role: str
) -> None:
    if any(
        m.family_id == family_id and m.role == role
        for m in store.list_person_families(person_id)
    ):
        return
    store.add_person_to_family(
        PersonFamilyCreate(person_id=person_id, family_id=family_id, role=role)  # type: ignore[arg-type]
    )


def seed_from_data(
    store: TreeStore,
    seed: SeedFile,
    *,
    run_id: str = SEED_RUN_ID,
) -> SeedResult:
    """Create the seed tree. Refuses when the tree already has people."""
    if store.stats()["persons"] > 0:
        raise ValueError(
            "tree already has persons — seed only into an empty tree; "
            "use 'genealogy import-gedcom' to add to an existing tree"
        )
    keys = {p.key for p in seed.persons}
    if seed.root_key not in keys:
        raise ValueError(f"root_key {seed.root_key!r} is not in persons")
    for entry in seed.persons:
        for ref in (entry.father_key, entry.mother_key, entry.spouse_key):
            if ref and ref not in keys:
                raise ValueError(
                    f"person {entry.key!r} references unknown key {ref!r}"
                )
    if not any(p.given_names or p.surname for p in seed.persons if p.key == seed.root_key):
        raise ValueError("the root person needs a name")

    old_run_id = store.run_id
    old_auto_sync = store.auto_sync
    store.run_id = run_id
    store.auto_sync = False
    try:
        store.start_run(RunCreate(run_id=run_id))
        source = store.add_source(
            SourceCreate(
                title=SEED_SOURCE_TITLE,
                type="user-supplied",
                notes="Facts stated by the owner at seed time (run 0).",
            )
        )
        ids_by_key: dict[str, str] = {}
        claims_created = 0
        for seed_person in seed.persons:
            person = store.create_person(
                PersonCreate(
                    given_names=seed_person.given_names,
                    surname=seed_person.surname,
                    sex=seed_person.sex,  # type: ignore[arg-type]
                    status="deceased" if seed_person.death_date.strip() else "unknown",
                )
            )
            ids_by_key[seed_person.key] = person.id
        for seed_person in seed.persons:
            person_id = ids_by_key[seed_person.key]
            name_value = (
                f"{seed_person.given_names} /{seed_person.surname}/"
                if seed_person.surname
                else seed_person.given_names
            )
            facts = [
                ("name", name_value, "", ""),
                ("birth", "", seed_person.birth_date, seed_person.birth_place),
                ("death", "", seed_person.death_date, seed_person.death_place),
            ]
            for claim_type, value, date_raw, place_raw in facts:
                if claim_type != "name" and not date_raw.strip() and not place_raw.strip():
                    continue
                claim = store.add_claim(
                    ClaimCreate(
                        subject_id=person_id,
                        claim_type=claim_type,  # type: ignore[arg-type]
                        value_raw=value,
                        date_raw=date_raw,
                        place_raw=place_raw,
                        status="approved",
                        confidence=100,
                    )
                )
                claims_created += 1
                store.add_citation(
                    CitationCreate(claim_id=claim.id, source_id=source.id)
                )
        families_created = 0
        # One person can imply two families (their parents' family and
        # their own spouse family), so collect the specs first.
        family_specs: list[tuple[set[str], set[str]]] = []
        for seed_person in seed.persons:
            person_id = ids_by_key[seed_person.key]
            if seed_person.father_key and seed_person.mother_key:
                family_specs.append(
                    (
                        {
                            ids_by_key[seed_person.father_key],
                            ids_by_key[seed_person.mother_key],
                        },
                        {person_id},
                    )
                )
            if seed_person.spouse_key:
                family_specs.append(
                    ({person_id, ids_by_key[seed_person.spouse_key]}, set())
                )
        for spouses, children in family_specs:
            family = _find_family_by_members(store, spouses, children)
            if family is None:
                family = store.create_family(
                    FamilyCreate(
                        type="married" if len(spouses) == 2 else "unknown"
                    )
                )
                families_created += 1
            for spouse_id in spouses:
                _add_membership(store, spouse_id, family.id, "spouse")
            for child_id in children:
                _add_membership(store, child_id, family.id, "child")
        store.finish_run(
            run_id,
            tasks_attempted=len(seed.persons),
            findings_count=claims_created,
        )
    finally:
        store.run_id = old_run_id
        store.auto_sync = old_auto_sync
    store.write_files()
    logger.info(
        "seed %s: %s persons, %s families, %s claims",
        run_id, len(seed.persons), families_created, claims_created,
    )
    return SeedResult(
        run_id=run_id,
        root_person_id=ids_by_key[seed.root_key],
        persons_created=len(seed.persons),
        families_created=families_created,
        claims_created=claims_created,
    )


def _prompt_person(label: str, *, required: bool) -> SeedPerson | None:
    """Prompt for one person; None when the user does not know them."""
    if not required and not typer.confirm(f"Do you know the {label}?", default=False):
        return None
    typer.echo(f"--- {label} ---")
    given = typer.prompt("Given names", default="").strip()
    surname = typer.prompt("Surname", default="").strip()
    if not given and not surname:
        if required:
            typer.echo("The root person needs a name — try again.")
            return _prompt_person(label, required=True)
        return None
    sex = typer.prompt("Sex (M/F/X/U)", default="U").strip().upper() or "U"
    if sex not in ("M", "F", "X", "U"):
        sex = "U"
    birth_date = typer.prompt(
        "Birth date (blank if unknown; e.g. abt 1842)", default=""
    ).strip()
    birth_place = typer.prompt("Birth place (blank if unknown)", default="").strip()
    death_date = typer.prompt("Death date (blank if unknown / still living)", default="").strip()
    death_place = typer.prompt("Death place (blank if unknown)", default="").strip()
    return SeedPerson(
        key="",
        given_names=given,
        surname=surname,
        sex=sex,
        birth_date=birth_date,
        birth_place=birth_place,
        death_date=death_date,
        death_place=death_place,
    )


def interactive_seed_data() -> SeedFile:
    """Prompt for root + parents + grandparents; returns a SeedFile.

    Only what the user types is recorded. A blank answer is unknown,
    never guessed.
    """
    typer.echo(
        "Seeding the tree from what you know. Leave anything blank "
        "you don't know — blanks stay unknown, nothing is guessed."
    )
    people: dict[str, SeedPerson] = {}

    def add(key: str, person: SeedPerson | None) -> str:
        if person is None:
            return ""
        person.key = key
        people[key] = person
        return key

    root = _prompt_person("root person (you, or the starting person)", required=True)
    assert root is not None
    add("root", root)
    father = _prompt_person("father", required=False)
    father_key = add("father", father)
    mother = _prompt_person("mother", required=False)
    mother_key = add("mother", mother)
    root.father_key = father_key
    root.mother_key = mother_key
    for parent_key, parent_label in (
        ("father", "father"),
        ("mother", "mother"),
    ):
        if parent_key not in people:
            continue
        parent = people[parent_key]
        gf = _prompt_person(f"{parent_label}'s father (grandfather)", required=False)
        gf_key = add(f"{parent_key}_father", gf)
        gm = _prompt_person(f"{parent_label}'s mother (grandmother)", required=False)
        gm_key = add(f"{parent_key}_mother", gm)
        parent.father_key = gf_key
        parent.mother_key = gm_key
    return SeedFile(root_key="root", persons=list(people.values()))

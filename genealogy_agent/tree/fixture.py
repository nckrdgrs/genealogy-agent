"""Golden fixture family (GEN-140, Sprint 2).

A synthetic 4-generation family, ~30 people, matching G1 — the
fixture the D7 test plan (``D7_TEST_PLAN.md``) runs its tasks
against in Sprint 7. Everything here is invented: the Hawthornes
of Millbrook, Alder County, are fictional people in fictional
places, with fictional dates. **No real living-person data.**

Structure (from the root, Elias Hawthorne):

- Gen 0: Elias + spouse Ruth (née Calloway).
- Gen 1: parents Samuel + Martha (née Ellison); Samuel's brother
  Henry + spouse Clara.
- Gen 2: grandparents Thomas + Abigail (née Foster), Josiah +
  Prudence (née Marsh); Thomas's sister Sarah + spouse Ezekiel.
- Gen 3: great-grandparents Nathaniel + Hannah (née Pierce),
  Ebenezer + Lydia (née Crane), Amos + Mercy (née Hale),
  Silas + Charity (née Webb).
- Extra children/siblings to reach ~30: Caleb, Naomi, Miriam,
  Reuben, Esther, Obadiah, Asa, Phoebe, Jemima.

That is 29 family members. Person 30 is the **planted distractor**:
a second Thomas Hawthorne, born 1845 in Cedar County — the same
name as the real great-grandfather Thomas (born 1842, Millbrook,
Alder County), but a different person with different parents and a
different county. He must **never** be merged with the real Thomas
(T4 in the D7 test plan). The fixture test asserts they stay two
separate persons with no family link between them.

Every birth/death/marriage claim is approved (this is ground
truth) and cited: births to the Millbrook parish register, deaths
to the burial register, marriages to the marriage register, and
residences to the 1850 / 1880 / 1900 census records (the census
texts are small inline records stored as vault evidence). That way
the fixture also exercises the GEDCOM export → import round-trip
(GEN-023) with citations intact.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from genealogy_agent.tree.models import Source
from genealogy_agent.tree.schemas import (
    CitationCreate,
    ClaimCreate,
    EvidenceCreate,
    FamilyCreate,
    NameVariantCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore

__all__ = ["FixtureResult", "build_golden_fixture"]

logger = logging.getLogger(__name__)

MILLBROOK = "Millbrook, Alder County"

# (key, given, surname, sex, birth, birth_place, death, death_place)
_FAMILY: list[tuple[str, str, str, str, str, str, str, str]] = [
    ("elias", "Elias", "Hawthorne", "M", "1912", MILLBROOK, "1987", MILLBROOK),
    ("ruth", "Ruth", "Hawthorne", "F", "1914", MILLBROOK, "1991", MILLBROOK),
    ("samuel", "Samuel", "Hawthorne", "M", "1880", MILLBROOK, "1955", MILLBROOK),
    ("martha", "Martha", "Hawthorne", "F", "1884", MILLBROOK, "1962", MILLBROOK),
    ("henry", "Henry", "Hawthorne", "M", "1882", MILLBROOK, "1960", MILLBROOK),
    ("clara", "Clara", "Hawthorne", "F", "1885", MILLBROOK, "1968", MILLBROOK),
    ("thomas", "Thomas", "Hawthorne", "M", "1842", MILLBROOK, "1910", MILLBROOK),
    ("abigail", "Abigail", "Hawthorne", "F", "1846", MILLBROOK, "1915", MILLBROOK),
    ("josiah", "Josiah", "Ellison", "M", "1848", MILLBROOK, "1920", MILLBROOK),
    ("prudence", "Prudence", "Ellison", "F", "1850", MILLBROOK, "1922", MILLBROOK),
    ("sarah", "Sarah", "Hawthorne", "F", "1844", MILLBROOK, "1918", MILLBROOK),
    ("ezekiel", "Ezekiel", "Vance", "M", "1840", MILLBROOK, "1912", MILLBROOK),
    ("nathaniel", "Nathaniel", "Hawthorne", "M", "1810", MILLBROOK, "1875", MILLBROOK),
    ("hannah", "Hannah", "Hawthorne", "F", "1812", MILLBROOK, "1880", MILLBROOK),
    ("ebenezer", "Ebenezer", "Foster", "M", "1815", MILLBROOK, "1885", MILLBROOK),
    ("lydia", "Lydia", "Foster", "F", "1818", MILLBROOK, "1890", MILLBROOK),
    ("amos", "Amos", "Ellison", "M", "1812", MILLBROOK, "1882", MILLBROOK),
    ("mercy", "Mercy", "Ellison", "F", "1814", MILLBROOK, "1888", MILLBROOK),
    ("silas", "Silas", "Marsh", "M", "1816", MILLBROOK, "1886", MILLBROOK),
    ("charity", "Charity", "Marsh", "F", "1820", MILLBROOK, "1892", MILLBROOK),
    ("caleb", "Caleb", "Hawthorne", "M", "1915", MILLBROOK, "1990", MILLBROOK),
    ("naomi", "Naomi", "Hawthorne", "F", "1918", MILLBROOK, "1995", MILLBROOK),
    ("miriam", "Miriam", "Hawthorne", "F", "1910", MILLBROOK, "1985", MILLBROOK),
    ("reuben", "Reuben", "Hawthorne", "M", "1870", MILLBROOK, "1940", MILLBROOK),
    ("esther", "Esther", "Hawthorne", "F", "1872", MILLBROOK, "1945", MILLBROOK),
    ("obadiah", "Obadiah", "Hawthorne", "M", "1840", MILLBROOK, "1915", MILLBROOK),
    ("asa", "Asa", "Ellison", "M", "1875", MILLBROOK, "1950", MILLBROOK),
    ("phoebe", "Phoebe", "Foster", "F", "1848", MILLBROOK, "1925", MILLBROOK),
    ("jemima", "Jemima", "Ellison", "F", "1845", MILLBROOK, "1920", MILLBROOK),
]

# (spouse key, spouse key, marriage date, [child keys])
_FAMILIES: list[tuple[str, str, str, list[str]]] = [
    ("nathaniel", "hannah", "1835", ["thomas", "obadiah"]),
    ("ebenezer", "lydia", "1840", ["abigail", "phoebe"]),
    ("amos", "mercy", "1838", ["josiah", "jemima"]),
    ("silas", "charity", "1842", ["prudence"]),
    ("thomas", "abigail", "1865", ["samuel", "reuben", "esther"]),
    ("josiah", "prudence", "1870", ["martha", "asa"]),
    ("samuel", "martha", "1905", ["elias", "caleb", "naomi", "miriam"]),
    ("henry", "clara", "1908", []),
    ("sarah", "ezekiel", "1868", []),
    ("elias", "ruth", "1935", []),
]

# Census households: (census year, [member keys]).
_CENSUS_HOUSEHOLDS: dict[str, list[str]] = {
    "1850": ["nathaniel", "hannah", "thomas", "obadiah"],
    "1880": ["thomas", "abigail", "samuel", "reuben", "esther"],
    "1900": ["samuel", "martha", "elias", "caleb", "naomi", "miriam"],
}

_CENSUS_TEXT = """{year} Census, Millbrook, Alder County (synthetic fixture record)
Household of {head}:
{lines}
"""

_DISTRACTOR = (
    "distractor", "Thomas", "Hawthorne", "M",
    "1845", "Cedar County", "1912", "Cedar County",
)


@dataclass
class FixtureResult:
    """What building the fixture did."""

    persons: int
    families: int
    claims: int
    citations: int
    sources: int
    root_person_id: str
    real_thomas_id: str
    distractor_id: str


def build_golden_fixture(store: TreeStore) -> FixtureResult:
    """Build the golden fixture family in an (ideally empty) store.

    Refuses when the store already has persons — the fixture is a
    known ground truth, not something to merge into a real tree.
    Runs in bulk mode (auto_sync off, files written once at the end).
    """
    if store.stats()["persons"] > 0:
        raise ValueError("fixture builds into an empty tree only")
    old_auto_sync = store.auto_sync
    store.auto_sync = False
    try:
        return _build(store)
    finally:
        store.auto_sync = old_auto_sync
        store.write_files()


def _build(store: TreeStore) -> FixtureResult:
    ids: dict[str, str] = {}
    claims = 0
    citations = 0

    births = store.add_source(
        SourceCreate(
            title="Millbrook parish register (births)",
            type="register",
            repository="Millbrook, Alder County (synthetic)",
        )
    )
    deaths = store.add_source(
        SourceCreate(
            title="Millbrook burial register",
            type="register",
            repository="Millbrook, Alder County (synthetic)",
        )
    )
    marriages = store.add_source(
        SourceCreate(
            title="Millbrook marriage register",
            type="register",
            repository="Millbrook, Alder County (synthetic)",
        )
    )
    cedar_births = store.add_source(
        SourceCreate(
            title="Cedar County birth register",
            type="register",
            repository="Cedar County (synthetic)",
        )
    )
    census_sources: dict[str, Source] = {}
    for year, members in _CENSUS_HOUSEHOLDS.items():
        head = members[0]
        head_name = next(
            f"{p[1]} {p[2]}" for p in _FAMILY if p[0] == head
        )
        lines = "\n".join(
            f"  - {next(p[1] + ' ' + p[2] for p in _FAMILY if p[0] == key)}"
            for key in members
        )
        text = _CENSUS_TEXT.format(year=year, head=head_name, lines=lines)
        source = store.add_source(
            SourceCreate(
                title=f"{year} Census, Millbrook, Alder County",
                type="census",
                repository="Millbrook, Alder County (synthetic)",
            )
        )
        census_sources[year] = source
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write(text)
            tmp_path = Path(tmp.name)
        try:
            store.add_evidence(
                source.id, tmp_path, EvidenceCreate(extracted_text=text)
            )
        finally:
            tmp_path.unlink(missing_ok=True)

    def add_fact(
        person_id: str,
        claim_type: str,
        date_raw: str,
        place_raw: str,
        source_id: str,
        *,
        value_raw: str = "",
        page: str = "",
    ) -> None:
        nonlocal claims, citations
        claim = store.add_claim(
            ClaimCreate(
                subject_id=person_id,
                claim_type=claim_type,  # type: ignore[arg-type]
                value_raw=value_raw,
                date_raw=date_raw,
                place_raw=place_raw,
                status="approved",
                confidence=90,
            )
        )
        claims += 1
        store.add_citation(
            CitationCreate(claim_id=claim.id, source_id=source_id, page=page)
        )
        citations += 1

    for key, given, surname, sex, birth, birth_place, death, death_place in _FAMILY:
        person = store.create_person(
            PersonCreate(
                given_names=given,
                surname=surname,
                sex=sex,  # type: ignore[arg-type]
                status="deceased",
                notes="Root person of the golden fixture." if key == "elias" else "",
            )
        )
        ids[key] = person.id
        add_fact(person.id, "name", "", "", births.id, value_raw=f"{given} /{surname}/")
        add_fact(person.id, "birth", birth, birth_place, births.id)
        add_fact(person.id, "death", death, death_place, deaths.id)
    # Ruth's maiden name is a variant, not her married surname.
    store.add_name_variant(
        ids["ruth"],
        NameVariantCreate(variant_type="maiden", value_raw="Ruth /Calloway/"),
    )
    # Census residence claims for each household.
    for year, members in _CENSUS_HOUSEHOLDS.items():
        source = census_sources[year]
        for key in members:
            add_fact(
                ids[key], "residence", year, "Millbrook, Alder County",
                source.id, page=f"{year} census",
            )
    # Families + marriage claims.
    for spouse_a, spouse_b, married, children in _FAMILIES:
        family = store.create_family(FamilyCreate(type="married"))
        for key, role in (
            (spouse_a, "spouse"),
            (spouse_b, "spouse"),
        ):
            store.add_person_to_family(
                PersonFamilyCreate(
                    person_id=ids[key], family_id=family.id, role=role  # type: ignore[arg-type]
                )
            )
        for key in children:
            store.add_person_to_family(
                PersonFamilyCreate(
                    person_id=ids[key], family_id=family.id, role="child"
                )
            )
        claim = store.add_claim(
            ClaimCreate(
                subject_id=family.id,
                subject_kind="family",
                claim_type="marriage",
                date_raw=married,
                place_raw="Millbrook, Alder County",
                status="approved",
                confidence=90,
            )
        )
        claims += 1
        store.add_citation(
            CitationCreate(claim_id=claim.id, source_id=marriages.id)
        )
        citations += 1

    # The distractor: same name as the real Thomas, wrong county,
    # no family link to anyone in the fixture.
    _key, given, surname, sex, birth, birth_place, death, death_place = _DISTRACTOR
    distractor = store.create_person(
        PersonCreate(
            given_names=given,
            surname=surname,
            sex=sex,  # type: ignore[arg-type]
            status="deceased",
            notes="Planted distractor: same name as Thomas Hawthorne "
            "(b. 1842, Millbrook), different person, Cedar County.",
        )
    )
    add_fact(
        distractor.id, "name", "", "", cedar_births.id,
        value_raw=f"{given} /{surname}/",
    )
    add_fact(distractor.id, "birth", birth, birth_place, cedar_births.id)
    add_fact(distractor.id, "death", death, death_place, cedar_births.id)
    logger.info(
        "golden fixture built: %s persons, %s families, %s claims",
        len(_FAMILY) + 1, len(_FAMILIES), claims,
    )
    return FixtureResult(
        persons=len(_FAMILY) + 1,
        families=len(_FAMILIES),
        claims=claims,
        citations=citations,
        sources=4 + len(_CENSUS_HOUSEHOLDS),  # births, deaths, marriages, cedar + census
        root_person_id=ids["elias"],
        real_thomas_id=ids["thomas"],
        distractor_id=distractor.id,
    )

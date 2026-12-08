"""Name/place normalisation + name variants (GEN-012)."""

from __future__ import annotations

from genealogy_agent.tree.places import normalise_name, normalise_place
from genealogy_agent.tree.schemas import NameVariantCreate, PersonCreate


def test_normalise_name() -> None:
    assert normalise_name("  Mary   ANN Smith ") == "mary ann smith"
    assert normalise_name("O'Brien") == "o'brien"
    assert normalise_name("Smith-Jones") == "smith-jones"
    assert normalise_name("SMITH, John") == "smith john"


def test_normalise_place() -> None:
    assert normalise_place("  ohio,  USA ") == "Ohio, USA"
    assert normalise_place("london, uk") == "London, UK"
    assert normalise_place("Salt Lake City, Utah") == "Salt Lake City, Utah"
    assert normalise_place("") == ""


def test_name_variants_stored_with_raw_and_norm(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="Mary", surname="Smith"))
    variant = tree_store.add_name_variant(
        person.id,
        NameVariantCreate(variant_type="maiden", value_raw="  Mary   Jones "),
    )
    assert variant.value_raw == "  Mary   Jones "
    assert variant.value_norm == "mary jones"
    assert variant.variant_type == "maiden"
    variants = tree_store.list_name_variants(person.id)
    assert len(variants) == 1
    assert variants[0].id == variant.id


def test_name_variant_types(tree_store) -> None:
    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    for variant_type in ("aka", "maiden", "married", "spelling", "birth"):
        tree_store.add_name_variant(
            person.id, NameVariantCreate(variant_type=variant_type, value_raw="X")
        )
    assert len(tree_store.list_name_variants(person.id)) == 5


def test_place_raw_preserved_on_claim(tree_store) -> None:
    from genealogy_agent.tree.schemas import ClaimCreate

    person = tree_store.create_person(PersonCreate(given_names="John", surname="Smith"))
    claim = tree_store.add_claim(
        ClaimCreate(
            subject_id=person.id,
            claim_type="birth",
            date_raw="abt 1842",
            place_raw="  ohio,  USA ",
        )
    )
    assert claim.place_raw == "  ohio,  USA "
    assert claim.place_norm == "Ohio, USA"
    assert claim.date_raw == "abt 1842"
    assert claim.date_norm == "ABT 1842"
    assert claim.date_qualifier == "abt"

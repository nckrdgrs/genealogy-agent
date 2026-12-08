"""Name/search variants (GEN-042): bounded, logged, phonetic."""

from __future__ import annotations

import pytest

from genealogy_agent.research import variants as variants_module
from genealogy_agent.tree.places import normalise_name
from genealogy_agent.tree.schemas import NameVariantCreate, PersonCreate
from genealogy_agent.tree.store import TreeStore


def _person(store: TreeStore):
    person = store.create_person(
        PersonCreate(
            given_names="Samuel", surname="Hawthorne", sex="M",
            status="deceased", birth_surname="Hawthorn",
        )
    )
    store.add_name_variant(
        person.id, NameVariantCreate(variant_type="spelling", value_raw="Hathorne"),
    )
    store.add_name_variant(
        person.id, NameVariantCreate(variant_type="maiden", value_raw="Hawthorne"),
    )
    return person


def test_soundex_known_values() -> None:
    assert variants_module.soundex("Smith") == "S530"
    assert variants_module.soundex("Smyth") == "S530"  # same sound
    assert variants_module.soundex("Hawthorne") == "H365"
    assert variants_module.soundex("Ashcraft") == "A261"
    assert variants_module.soundex("Jackson") == "J250"
    assert variants_module.soundex("") == ""


def test_variants_include_all_kinds(tree_store) -> None:
    person = _person(tree_store)
    variants = variants_module.generate_variants(tree_store, person.id)
    kinds = [v.kind for v in variants]
    assert kinds[0] == "base"
    assert "maiden" in kinds  # birth surname Hawthorn
    assert "spelling" in kinds  # Hathorne
    assert "initial" in kinds  # S. Hawthorne
    assert "phonetic" in kinds  # soundex H365
    assert any("H365" in v.value for v in variants if v.kind == "phonetic")


def test_variants_bounded(tree_store) -> None:
    person = _person(tree_store)
    variants = variants_module.generate_variants(tree_store, person.id, max_variants=2)
    assert len(variants) == 2
    assert variants[0].kind == "base"  # base is never cut
    with pytest.raises(ValueError, match="max_variants"):
        variants_module.generate_variants(tree_store, person.id, max_variants=0)


def test_variants_deduplicated(tree_store) -> None:
    person = _person(tree_store)
    variants = variants_module.generate_variants(tree_store, person.id)
    norms = [normalise_name(v.value) for v in variants]
    assert len(norms) == len(set(norms))


def test_variants_for_missing_person(tree_store) -> None:
    with pytest.raises(ValueError, match="no such person"):
        variants_module.generate_variants(tree_store, "missing")


def test_variants_log_line(tree_store) -> None:
    person = _person(tree_store)
    variants = variants_module.generate_variants(tree_store, person.id)
    line = variants_module.variants_log_line(variants)
    assert line.startswith("variants (")
    assert "base: Samuel Hawthorne" in line
    assert "phonetic" in line
    assert variants_module.variants_log_line([]) == "variants: none"

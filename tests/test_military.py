"""The prepared searches in FamilySearch's collections of military records."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from conftest import World

from genealogy_agent.connectors.military import (
    COLLECTIONS,
    DraftWorldWarOne,
    DraftWorldWarTwo,
    Enlistments,
    Pensions,
)
from genealogy_agent.court import Wanted
from genealogy_agent.tree import Known, known


def man(born: int | None, died: int | None = None, place: str = "Akron, Ohio") -> Known:
    return Known(1, "Amos", "Reed", "M", [("Amos", "Reed")], (born, born), True, (died, died), [place])


def fitting(person: Known) -> set[str]:
    return {c.id for c in COLLECTIONS if c().applies(person)}


def test_the_year_of_birth_decides_the_collection() -> None:
    assert fitting(man(1840)) == {"pension-index", "army-enlistments"}
    assert fitting(man(1890)) == {"draft-1917", "draft-1942", "army-enlistments"}
    assert fitting(man(1900)) == {"draft-1917"}
    assert not fitting(man(1901)) and not fitting(man(None))
    assert "draft-1917" in fitting(replace(man(None), birth_guess=1910))  # the guess may be off


def test_nobody_is_looked_for_where_they_cannot_be() -> None:
    assert "draft-1917" not in fitting(man(1890, 1916)) and "draft-1942" not in fitting(man(1890, 1941))
    assert fitting(replace(man(1880), sex="F")) == {"pension-index"}  # as a widow
    assert fitting(replace(man(1880), stated=frozenset({"draft only"}))) == {"draft-1917", "draft-1942"}
    assert not DraftWorldWarTwo().covers(man(1890, place="Macon, Georgia"))  # those cards were destroyed
    assert DraftWorldWarTwo().covers(replace(man(1890), places=["Macon, Georgia", "Akron, Ohio"]))


def test_the_link_opens_the_collection_itself() -> None:
    for c in (DraftWorldWarOne(), DraftWorldWarTwo(), Enlistments(), Pensions()):
        q = parse_qs(urlsplit(c.link(man(1880))).query)
        assert q["f.collectionId"] == [str(c.number)] and c.website.endswith(str(c.number))
        assert q["q.surname"] == ["Reed"]
        assert ("q.birthLikeDate.from" in q) == (c.id != "pension-index")  # its cards give no birth


def test_a_military_record_is_looked_for_in_its_collection(world: World) -> None:
    for c in COLLECTIONS:
        world.registry.connectors[c.id].enabled_by_default = True

    def asked(born: str, died: str) -> str:
        person = known(world.db, world.person("Amos", "Reed", "M", born, "Akron, Ohio", died))
        ask = world.agent._ask_for(person, [Wanted("military", "person", "Amos", "Reed", None, None, "", "")], {},
                                   "", True)
        return ask.connector.id if ask else ""

    assert asked("1840", "1910") == "pension-index" and asked("1895", "1960") == "draft-1917"


def test_the_switches_of_familysearch_alone_decide_about_its_pages(world: World) -> None:
    url = "https://www.familysearch.org/ark:/61903/1:1:TEST"
    assert world.registry.barred(url) and not world.registry.page_ai_allowed(url)
    world.settings.update({"sources": {"draft-1917": {"override_ai": True, "override_programs": True}}})
    assert world.registry.barred(url) and not world.registry.page_ai_allowed(url)
    world.settings.update({"sources": {"familysearch": {"override_ai": True, "override_programs": True}}})
    assert not world.registry.barred(url) and world.registry.page_ai_allowed(url)

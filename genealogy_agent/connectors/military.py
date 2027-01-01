"""FamilySearch's collections of American military records, each offered to those born in the right years for it."""

from __future__ import annotations

from urllib.parse import urlencode

from ..places import states
from ..tree import Known
from .assisted import FamilySearch

GUESS = 15  # years a birth worked out from the family may be off


def _born(person: Known) -> tuple[int, int] | None:
    low, high = person.birth
    if low or high:
        return low or high or 0, high or low or 9999
    return (person.birth_guess - GUESS, person.birth_guess + GUESS) if person.birth_guess else None


class Collection(FamilySearch):
    """One collection. Nobody is looked for without a year of birth, because that tells which war it could be."""

    part_of = "familysearch"
    records = ("military",)
    american = True
    general = False
    number = 0  # FamilySearch's own number for it
    born = (0, 9999)  # when those in it were born
    men_only = True
    draft = False
    dated = True  # whether its index gives a birth, so that one can be searched for
    why = ""

    def link(self, person: Known) -> str:
        sought = person if self.dated else Known(
            person.id, person.given, person.surname, person.sex, person.names, (None, None), False, person.death,
            person.places)
        return f"{super().link(sought)}&{urlencode({'f.collectionId': self.number})}"

    def covers(self, person: Known) -> bool:
        born = _born(person)
        if born is None or born[0] > self.born[1] or born[1] < self.born[0]:
            return False
        if person.death[1] and person.death[1] < self.years[0] or self.men_only and person.sex == "F":
            return False
        return self.draft or "draft only" not in person.stated

    def applies(self, person: Known) -> str:
        return self.why if person.given and person.surname and self.covers(person) else ""


class Pensions(Collection):
    id = "pension-index"
    name = "Pension index, 1861 to 1934"
    about = "Cards for the pensions of Union and later soldiers and their widows. They lead to the pension file."
    limits = "Free account. The card names no parents. Use its numbers to ask the National Archives for the file"
    website = "https://www.familysearch.org/search/collection/1919699"
    number = 1919699
    order = 16
    years = (1861, 1934)
    born = (1800, 1885)
    men_only = False
    dated = False
    why = "The card leads to the pension file, which often names the wife and children, and sometimes the parents."


class DraftWorldWarOne(Collection):
    id = "draft-1917"
    name = "First World War draft cards"
    about = "Cards of nearly all men born from 1873 to 1900, whether they served or not."
    website = "https://www.familysearch.org/search/collection/1968530"
    number = 1968530
    order = 17
    years = (1917, 1918)
    born = (1873, 1900)
    general = True  # nearly every man of these years has a card
    draft = True
    why = "Nearly every man of his age has a card. It gives his birth, and often his nearest relative or birthplace."


class DraftWorldWarTwo(Collection):
    id = "draft-1942"
    name = "Second World War draft cards of older men"
    about = "Cards from 1942 of men born from April 1877 to February 1897."
    limits = "Free account. Only some of the cards can be found by name"
    website = "https://www.familysearch.org/search/collection/1861144"
    number = 1861144
    order = 18
    years = (1942, 1942)
    born = (1877, 1897)
    draft = True
    why = "The card gives his date and place of birth, and names someone who would always know his address."
    DESTROYED = frozenset({"alabama", "florida", "georgia", "maine", "mississippi", "new mexico", "north carolina",
                           "south carolina", "tennessee"})

    def covers(self, person: Known) -> bool:
        lived = set(states(person.places))
        return super().covers(person) and not (lived and lived <= self.DESTROYED)


class Enlistments(Collection):
    id = "army-enlistments"
    name = "Army enlistments, 1798 to 1914"
    about = "Registers of men who joined the regular Army. Those who only joined for a war are mostly not in them."
    website = "https://www.familysearch.org/search/collection/1880762"
    number = 1880762
    order = 19
    years = (1798, 1914)
    born = (1750, 1898)
    why = "The register gives his age and where he was born, which tells him from others of his name."


COLLECTIONS = (Pensions, DraftWorldWarOne, DraftWorldWarTwo, Enlistments)

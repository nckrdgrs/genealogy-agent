"""A site the user added on the Sources page. The agent only ever prepares searches there."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus, urlsplit

from ..names import fold
from ..places import states
from ..settings import OwnSource
from ..tree import Known
from .assisted import Assisted
from .policies import Policy

US = {"united states", "usa", "us", "united states of america"}
BLANKS = ("given", "surname", "name", "birth_year", "death_year", "place")
FIRST, LAST = 0, 9999


class OwnSite(Assisted):
    order = 38  # after the free sites that hold most, before the newspapers

    def __init__(self, site: OwnSource) -> None:
        self.site = site
        self.id, self.name, self.website = site.id, site.name, site.website
        self.about = site.about or "A site you added."
        self.cost = site.cost
        self.records = tuple(site.records)
        self.places = tuple(fold(p) for p in site.places)
        self.years = site.first or FIRST, site.last or LAST
        self.ai_allowed = site.ai != "barred"
        self.policy = Policy(site.ai, site.programs, site.bulk, (), "As you entered it", site.terms)
        super().__init__()

    def has(self, url: str) -> bool:
        """Whether a web page is on this site."""
        def host(address: str) -> str:
            try:
                return (urlsplit(address).hostname or "").lower().removeprefix("www.")
            except ValueError:
                return ""

        here, there = host(self.website), host(url)
        return bool(here) and (there == here or there.endswith(f".{here}"))

    def covers(self, person: Known) -> bool:
        if not self.places:
            return True
        lived = [f" {fold(p)} " for p in person.places]
        return any(f" {place} " in x for place in self.places for x in lived) or (
            bool(US & set(self.places)) and bool(states(person.places)))

    def applies(self, person: Known) -> str:
        return super().applies(person) if self.covers(person) else ""

    def link(self, person: Known) -> str:
        if not self.site.search:
            return self.website
        given: dict[str, Any] = {
            "given": person.given, "surname": person.surname, "name": person.name,
            "birth_year": person.birth_year or "", "death_year": person.death_year or "",
            "place": person.places[0] if person.places else ""}
        url = self.site.search
        for blank in BLANKS:
            url = url.replace(f"{{{blank}}}", quote_plus(str(given[blank])))
        return url

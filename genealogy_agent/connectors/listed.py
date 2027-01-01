"""The sites in ``catalog``, each described in a few lines of data. A new site needs no code.

A site with ``records`` gets a prepared search when someone needs such a record and it covers their place and years. The
others, such as maps and family trees, are only offered on a person's page.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from .. import coverage
from ..tree import Known
from .assisted import RobotsKept, filled
from .policies import LISTED, Policy, Stand

CATALOG = Path(__file__).parent.parent / "catalog"


class Site(BaseModel):
    """One site, as its file describes it. The names mean what they do on ``Connector`` and ``Policy``."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    name: str
    website: str = Field(pattern=r"^https://")
    about: str
    search: str = Field("", pattern=r"^(https://|$)")  # with blanks to fill in, such as {name}
    sites: list[str] = []  # its addresses, if they are more than those above
    records: list[str] = []
    holds: list[str] = []
    places: list[str] = []
    years: tuple[int, int] = (0, 9999)
    cost: Literal["open", "free", "paid"] = "open"
    kind: Literal["record", "clue"] = "record"
    stones: bool = False
    limits: str = ""
    # What the list says of its terms, left out where it says nothing.
    ai: Stand = "unchecked"
    programs: Stand = "unchecked"
    bulk: Stand = "unchecked"
    also: list[str] = []
    note: str = ""


@cache
def catalog() -> tuple[Site, ...]:
    return tuple(Site.model_validate(x) for f in sorted(CATALOG.glob("*.toml"))
                 for x in tomllib.loads(f.read_text("utf-8"))["source"])


class Listed(RobotsKept):
    order = 110  # after the sites that are good for everyone
    general = False

    def __init__(self, site: Site) -> None:
        self.site = site
        self.id, self.name, self.website, self.about = site.id, site.name, site.website, site.about
        self.limits, self.cost, self.kind, self.stones = site.limits, site.cost, site.kind, site.stones
        self.records, self.holds = tuple(site.records), tuple(site.holds)
        self.places, self.years = tuple(site.places), site.years
        self.enabled_by_default = site.cost != "paid"
        self.ai_allowed = site.ai != "barred"
        self.sites = tuple(site.sites) or tuple(dict.fromkeys((urlsplit(x).hostname or "").removeprefix("www.")
                                         for x in (site.website, site.search) if x))
        self.policy = Policy(site.ai, site.programs, site.bulk, tuple(site.also),
                             site.note and site.note + LISTED)
        super().__init__()

    def covers(self, person: Known) -> bool:
        return coverage.reaches(self, person.places)

    def applies(self, person: Known) -> str:
        return super().applies(person) if self.covers(person) else ""

    def link(self, person: Known) -> str:
        return filled(self.site.search, person) if self.site.search else self.website

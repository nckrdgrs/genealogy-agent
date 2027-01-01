"""What is known of each country's records, from the files beside this one. A new country needs only a new file.

``birth`` and ``death`` hold two years: the earliest at which such records were kept anywhere there, and the one from
which they were kept everywhere, or 0 where that is not known. ``basis`` says where each file's facts come from.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ..names import fold

HERE = Path(__file__).parent
Kept = tuple[int, int]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Census(_Strict):
    years: list[int] = []  # those that can be searched, where they are known one by one
    lost: list[int] = []
    names_from: int = 0  # the first that names everyone in a household
    last: int = 0  # the last one open to the public

    @property
    def latest(self) -> int:
        return self.last or max(self.years, default=0)


class Part(_Strict):
    """A state or province with years of its own."""

    name: str
    birth: Kept | None = None
    death: Kept | None = None
    basis: list[str] = []


class Country(_Strict):
    name: str
    forms: list[str] = Field(min_length=1)  # how the last part of a place says it, in lower case
    wider: list[str] = []  # those of ``forms`` that take in other countries too, so the part before is looked at first
    birth: Kept | None = None
    death: Kept | None = None
    church_beside: bool = False  # church books are worth a search until civil records were kept everywhere
    church_only: bool = False  # births and deaths are in the church books
    parents: str = ""  # which records name them
    keeper: str = ""  # who has the records, to say where to ask
    note: str = ""
    home: bool = False  # the United States, whose places are told by state
    basis: list[str] = Field(min_length=1)
    census: Census = Census()
    part: list[Part] = []

    @property
    def key(self) -> str:
        return fold(self.name)


def read(folder: Path) -> dict[str, Country]:
    found = [Country.model_validate(tomllib.loads(f.read_text("utf-8"))) for f in sorted(folder.glob("*.toml"))]
    return {c.key: c for c in found}


@cache
def world() -> dict[str, Country]:
    return read(HERE)


def abroad(places: Iterable[str]) -> list[str]:
    """Countries other than the United States named at the end of some places, in order.

    "New Holland, Pennsylvania" is not in Holland, and "Leith, Scotland, United Kingdom" is in Scotland.
    """
    forms = {x for c in world().values() for x in c.forms}
    wider = {x for c in world().values() for x in c.wider}
    found: list[str] = []
    for place in places:
        parts = [fold(x) for x in place.split(",")]
        while len(parts) > 1 and parts[-1] in wider and parts[-2] in forms:
            parts.pop()
        last = parts[-1]
        found += [k for k, c in world().items() if not c.home and last in c.forms and k not in found]
    return found


def wide() -> set[str]:
    """Every name of a country or one of its parts."""
    return {x for c in world().values() for x in (*c.forms, *(fold(p.name) for p in c.part))}

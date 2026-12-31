"""Which records exist for a place and time, and which sources can be searched for them.

What each country kept is in ``atlas``. What each source holds is written on its connector: the kinds of record, the
years and the places. Everything here puts the two together, so that nobody searches for a birth certificate from
before there were any, and a record that no source covers is told apart from one that was not found.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from dataclasses import replace as changed
from typing import TYPE_CHECKING, Any

from . import atlas
from .court import Wanted, same_record
from .names import fold
from .places import states

if TYPE_CHECKING:
    from .connectors import Registry
    from .connectors.base import Connector
    from .tree import Known

# What to look for in the years before.
_BEFORE = {"birth": "baptism", "death": "burial"}
# Records that may name someone's parents, in the order they are told.
NAMING = ("birth", "baptism", "marriage", "death", "burial", "census")


@dataclass
class Home:
    """A state, province or country, with the years from which it kept a kind of record."""

    name: str
    birth: atlas.Kept | None
    death: atlas.Kept | None
    country: atlas.Country

    def kept(self, record: str) -> atlas.Kept | None:
        return self.birth if record == "birth" else self.death


def _united_states() -> atlas.Country:
    return next(c for c in atlas.world().values() if c.home)


def _homes(places: Iterable[str]) -> list[Home]:
    """Where these places are, as narrowly as their records are known. A state of which nothing is known is left out."""
    given = list(places)
    us = _united_states()
    kept = {fold(p.name): p for p in us.part}
    found = [Home(kept[s].name, kept[s].birth, kept[s].death, us) for s in states(given) if s in kept]
    for place in given:
        if states([place]):
            continue
        said = {fold(x) for x in place.split(",")}
        for key in atlas.abroad([place]):
            c = atlas.world()[key]
            part = next((p for p in c.part if fold(p.name) in said), None)
            home = Home(part.name, part.birth, part.death, c) if part else Home(c.name, c.birth, c.death, c)
            if home not in found:
                found.append(home)
    return found


def _known(places: Iterable[str]) -> list[Home]:
    """The same, or nothing when a state among them is not known, since the record may be from there."""
    given = list(places)
    homes = _homes(given)
    return homes if sum(h.country.home for h in homes) >= len(states(given)) else []


def first_year(record: str, place: str, usual: Iterable[str]) -> int | None:
    """The first year such a record can be from, or None when it is not known. ``usual`` is used without a place."""
    if record not in _BEFORE:
        return None
    years = [h.kept(record) for h in _known([place] if place else usual)]
    return min(x[0] for x in years if x) if years and all(years) else None


def possible(wanted: Iterable[Wanted], places: Iterable[str]) -> list[Wanted]:
    """The same records, with those that never existed replaced by what the church or the graveyard may have."""
    result: list[Wanted] = []
    places = list(places)

    def take(w: Wanted) -> None:
        if not any(same_record(w.key, x.key) for x in result):
            result.append(w)

    for w in wanted:
        homes = _known([w.place] if w.place else places)
        if w.record == "census" and w.low and w.low == w.high and homes and all(
                w.low in h.country.census.lost for h in homes) or (
                w.record == "census" and w.low == w.high == 1890 and not homes):
            continue  # it burned
        instead, first = _BEFORE.get(w.record, ""), first_year(w.record, w.place, places)
        if instead and homes and all(h.country.church_only for h in homes):
            take(changed(w, record=instead, why=f"{homes[0].country.note} {w.why}".strip()))
        elif first and w.high and w.high < first:
            take(changed(w, record=instead, why=f"No official {w.record} records were kept there before {first}, so a "
                                                f"{instead} is looked for. {w.why}".strip()))
        else:
            take(w)
            if instead and w.high and any(h.country.church_beside and (
                    not (k := h.kept(w.record)) or not k[1] or w.high < k[1]) for h in homes):
                take(changed(w, record=instead, why=f"Not every place there kept {w.record} records yet, so a "
                                                    f"{instead} is looked for as well. {w.why}".strip()))
    return result


def told(places: Iterable[str]) -> list[str]:
    """What the case review should know about the records of these places."""
    lines, given = [], list(places)
    homes = _homes(given)
    for h in homes:
        if h.birth is None or h.death is None:
            lines.append(f"{h.name}: {h.country.note}")
            continue
        (births, whole), deaths = h.birth, h.death[0]
        begun = f"births and deaths from {births}"
        if births != deaths:
            begun = f"births from {births} and deaths from {deaths}"
        lines.append(f"{h.name}: official {begun} at the earliest"
                     + (f", in every {'county' if h.country.home else 'place'} only from about {whole}. "
                        if whole > births else ". ")
                     + "Before that, look for baptisms, burials and probate."
                     + ("" if h.country.home else f" {h.country.parents}".rstrip()))
    if states(given):
        us = _united_states()
        lines.append(f"{us.name}: {us.note[0].lower()}{us.note[1:]}")
    return lines


def census_years(places: Iterable[str]) -> list[int]:
    """The censuses that should name everyone in all of these places, where they are known one by one."""
    given = list(places)
    lands = [h.country for h in _homes(given)] or ([_united_states()] if states(given) else [])
    if not lands or any(not c.census.years for c in lands):
        return []
    return [y for y in lands[0].census.years if y >= lands[0].census.names_from and all(
        y in c.census.years for c in lands)]


def last_census(place: str) -> int:
    """The last census open to the public there."""
    return max((atlas.world()[k].census.latest for k in atlas.abroad([place]) if atlas.world()[k].census.latest),
               default=_united_states().census.latest)


def regular_from(record: str, places: Iterable[str]) -> int | None:
    """The year from which such records were kept throughout these places, or None when it is not known."""
    if record not in _BEFORE:
        return None
    years = [h.kept(record) for h in _known(places)]
    return max(x[1] for x in years if x) if years and all(x and x[1] for x in years) else None


# Which sources cover what ---------------------------------------------------------------


def reaches(source: Connector, places: Iterable[str]) -> bool:
    """Whether a source holds records of any of these places. One that names no place, or a place not known, may."""
    given = list(places)
    here = {*atlas.abroad(given), *states(given)}
    if not here:
        return not source.places
    if states(given):
        here.add("united states")
    return bool(here & set(source.places)) if source.places else not source.american or bool(states(given))


@dataclass
class Need:
    """One kind of record that may name someone's parents, and where it can be looked for."""

    record: str
    low: int
    high: int
    agent: list[str]  # sources the agent searches itself
    you: list[str]  # sources only the user can search
    keeper: str  # who has it, when no source here does

    @property
    def missing(self) -> bool:
        return not self.agent and not self.you


def needs(person: Known, registry: Registry) -> list[Need]:
    """The records that should exist and may name the parents, with the sources that cover them. Worked out from what
    is written of the places and the sources alone."""
    from .fitting import fits, span

    homes = _homes(person.places)
    found: list[Need] = []
    for record in ("birth", "marriage", "death", "census"):
        window = _window(record, person, span(record, person))
        if window is None or record == "census" and homes and not _taken(homes, *window):
            continue
        for w in possible([Wanted(record, "person", person.given, person.surname, *window, "", "")], person.places):
            low, high = w.low or window[0], w.high or window[1]
            able: dict[str, list[str]] = {"automatic": [], "assisted": []}
            for mode, names in able.items():
                names += [c.name for c in registry.ready(mode) if w.record in c.records and c.id != "own-papers"
                          and reaches(c, person.places) and fits(c, person, (w.record,), low, high)]
            found.append(Need(w.record, low, high, able["automatic"],
                              [x for x in able["assisted"] if x not in able["automatic"]],
                              " or ".join(dict.fromkeys(h.country.keeper for h in homes if h.country.keeper))))
    return sorted(found, key=lambda n: NAMING.index(n.record))


def _window(record: str, person: Known, years: tuple[int, int] | None) -> tuple[int, int] | None:
    """The years in which one kind of record would name the parents, or None when that is not known well enough."""
    if years is None:
        return None
    born = person.birth if person.birth[0] else (person.birth_guess, person.birth_guess)
    if record == "birth":
        return (born[0], born[1] or born[0]) if born[0] else None
    if record == "death":
        return (person.death[0], person.death[1] or person.death[0]) if person.death[0] else None
    if born[0] is None:
        return None
    # As a child at home, or at a first marriage.
    low, high = (born[0], born[0] + 20) if record == "census" else (born[0] + 16, born[0] + 45)
    low, high = max(low, years[0]), min(high, years[1])
    return (low, high) if low <= high else None


def _taken(homes: list[Home], low: int, high: int) -> bool:
    """Whether a census that names children was taken in these years, or may have been."""
    return any(bool(h.country.census.last) if not h.country.census.years else any(
        max(low, h.country.census.names_from) <= y <= high for y in h.country.census.years) for h in homes)


def not_here(found: list[Need]) -> str:
    """What cannot be searched for in any source that is on, and who has it. Empty when everything can."""
    gone = [n for n in found if n.missing]
    if not gone:
        return ""
    listed = ", ".join(f"{n.record} {n.low}" + (f"–{n.high}" if n.high != n.low else "") for n in gone)
    return f"Not searchable here: {listed}." + (f" Ask {gone[0].keeper}." if gone[0].keeper else "")


def shown(person: Known, registry: Registry) -> list[dict[str, Any]]:
    return [asdict(n) | {"missing": n.missing} for n in needs(person, registry)]

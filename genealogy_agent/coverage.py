"""Which official records exist at all, so nobody searches for a birth certificate from before there were any.

The first years are the earliest at which a town or county of the state kept them, not when the state required them.
Reference works differ by some years, and the earlier year is taken, because a search too many costs less than a record
never looked for. New England is left out: its towns kept such records from the start.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from .court import Wanted, same_record
from .names import fold
from .places import states

# State: the first births and the first deaths kept anywhere in it, then when the whole state kept both.
_STATES = {name: tuple(map(int, years.split())) for name, years in (x.split(":") for x in """
alabama:1881 1881 1908|alaska:1890 1890 1913|arizona:1887 1887 1909|arkansas:1881 1881 1914|california:1850 1850 1905|
colorado:1860 1860 1907|delaware:1861 1861 1881|florida:1865 1865 1917|georgia:1823 1823 1919|hawaii:1841 1841 1896|
idaho:1890 1890 1911|illinois:1838 1838 1916|indiana:1882 1882 1907|iowa:1880 1880 1880|kansas:1885 1885 1911|
kentucky:1852 1852 1911|louisiana:1790 1803 1914|maryland:1865 1865 1898|michigan:1867 1867 1867|
minnesota:1870 1870 1908|mississippi:1879 1879 1912|missouri:1862 1862 1910|montana:1864 1864 1907|
nebraska:1869 1869 1904|nevada:1867 1867 1911|new jersey:1848 1848 1848|new mexico:1867 1867 1920|
new york:1847 1795 1880|north carolina:1877 1877 1913|north dakota:1870 1870 1907|ohio:1856 1856 1908|
oklahoma:1891 1891 1908|oregon:1860 1860 1903|pennsylvania:1852 1803 1906|south carolina:1877 1821 1915|
south dakota:1870 1870 1905|tennessee:1874 1848 1914|texas:1863 1863 1903|utah:1888 1847 1905|
virginia:1853 1853 1912|washington:1870 1870 1907|west virginia:1853 1853 1917|wisconsin:1852 1852 1907|
wyoming:1868 1868 1909""".replace("\n", "").split("|"))}
# Countries where the state took over from the churches in one year.
_COUNTRIES = {"england": 1837, "wales": 1837, "scotland": 1855, "ireland": 1864}
# What to look for in the years before.
_BEFORE = {"birth": "baptism", "death": "burial"}


def _homes(places: Iterable[str]) -> list[tuple[str, int, int, int]]:
    """Each state or country named: its name, its first births and deaths, and when all of it kept them."""
    given = list(places)
    found = [(s.title(), *_STATES[s]) for s in states(given) if s in _STATES]
    for name, year in _COUNTRIES.items():
        if any(name in fold(p).split() for p in given) and not states(given):
            found.append((name.title(), year, year, year))
    return found  # type: ignore[return-value]


def first_year(record: str, place: str, usual: Iterable[str]) -> int | None:
    """The first year such a record can be from, or None when it is not known. ``usual`` is used without a place."""
    if record not in _BEFORE:
        return None
    named = [place] if place else list(usual)
    homes = _homes(named)
    # Every place must be known, or the record may be from the one that is not.
    if not homes or len(homes) < len(states(named)):
        return None
    return min(x[1] if record == "birth" else x[2] for x in homes)


def possible(wanted: Iterable[Wanted], places: Iterable[str]) -> list[Wanted]:
    """The same records, with those that never existed replaced by what the church or the graveyard may have."""
    result: list[Wanted] = []
    places = list(places)
    for w in wanted:
        if w.record == "census" and w.low == w.high == 1890:
            continue  # it burned
        first = first_year(w.record, w.place, places)
        if first and w.high and w.high < first:
            instead = _BEFORE[w.record]
            w = replace(w, record=instead, why=f"No official {w.record} records were kept there before {first}, so a "
                                               f"{instead} is looked for. {w.why}".strip())
        if not any(same_record(w.key, x.key) for x in result):
            result.append(w)
    return result


def told(places: Iterable[str]) -> list[str]:
    """What the case review should know about the records of these places."""
    lines = []
    for name, births, deaths, whole in _homes(places):
        begun = f"births and deaths from {births}"
        if births != deaths:
            begun = f"births from {births} and deaths from {deaths}"
        lines.append(f"{name}: official {begun} at the earliest"
                     + (f", in every county only from about {whole}. " if whole > births else ". ")
                     + "Before that, look for baptisms, burials and probate.")
    if any(name.lower() in _STATES for name, *_ in _homes(places)) or states(list(places)):
        lines.append("United States: censuses before 1850 name only the head of the household, those from 1880 give "
                     "each person's relationship to the head, and nearly all of 1890 is lost.")
    return lines


def in_united_states(places: Iterable[str]) -> bool:
    return bool(states(places))


def regular_from(record: str, places: Iterable[str]) -> int | None:
    """The year from which such records were kept throughout these places, or None when it is not known."""
    given = list(places)
    homes = _homes(given)
    if record not in _BEFORE or not homes or len(homes) < len(states(given)):
        return None
    return max(whole for _, _, _, whole in homes)

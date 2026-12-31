"""Places as they were called at the time: states made from others, towns renamed and borders moved."""

from __future__ import annotations

import re
from collections.abc import Iterable

from .names import fold

_WORDS = """alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho
illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi missouri
montana nebraska nevada new_hampshire new_jersey new_mexico new_york north_carolina north_dakota ohio oklahoma oregon
pennsylvania rhode_island south_carolina south_dakota tennessee texas utah vermont virginia washington west_virginia
wisconsin wyoming"""
STATES = sorted((x.replace("_", " ") for x in _WORDS.split()), key=len, reverse=True)
_LONG = [x for x in STATES if " " in x]
# Names no longer in use, and the states there now.
_TERRITORIES = {"dakota territory": ("north dakota", "south dakota"), "indian territory": ("oklahoma",)}

# What is there now: what it was part of or called, and the last year of that.
_BEFORE: dict[str, list[tuple[str, int]]] = {}
for _line in """
west virginia:virginia 1863|kentucky:virginia 1792|tennessee:north carolina 1796|maine:massachusetts 1820|
vermont:new york 1791|alabama:mississippi 1819|mississippi:georgia 1804|illinois:indiana 1818|wisconsin:michigan 1848|
minnesota:wisconsin 1858,michigan 1837|iowa:wisconsin 1846,michigan 1837|washington:oregon 1853|
idaho:washington 1863,oregon 1859|montana:idaho 1864,dakota territory 1864|colorado:kansas 1861,nebraska 1861|
wyoming:dakota territory 1868,nebraska 1863|arizona:new mexico 1863|nevada:utah 1864|
north dakota:dakota territory 1889,dakota 1889|south dakota:dakota territory 1889,dakota 1889|
oklahoma:indian territory 1907|new brunswick:nova scotia 1784|ontario:upper canada 1841,canada west 1867|
quebec:lower canada 1841,canada east 1867|manitoba:rupert s land 1870|saskatchewan:northwest territories 1905|
alberta:northwest territories 1905|poland:prussia 1920,germany 1920,russia 1918,austria 1918,galicia 1918|
czech republic:bohemia 1918,moravia 1918,austria 1918,czechoslovakia 1992|czechia:bohemia 1918,moravia 1918,
austria 1918,czechoslovakia 1992|slovakia:hungary 1918,czechoslovakia 1992|ukraine:galicia 1918,austria 1918,
russia 1991,poland 1939|croatia:austria 1918,hungary 1918,yugoslavia 1991|slovenia:austria 1918,yugoslavia 1991|
romania:hungary 1918,austria 1918|lithuania:russia 1918|latvia:russia 1918|estonia:russia 1918|finland:russia 1917|
belarus:russia 1991|norway:denmark 1814,sweden 1905|iceland:denmark 1944|france:germany 1918|
germany:prussia 1945,bavaria 1918,hanover 1866,saxony 1918|ireland:united kingdom 1922|
oslo:christiania 1924,kristiania 1924|gdansk:danzig 1945|wroclaw:breslau 1945|szczecin:stettin 1945|
poznan:posen 1920|kaliningrad:konigsberg 1946|lviv:lemberg 1918,lwow 1945|bratislava:pressburg 1919,pozsony 1919|
istanbul:constantinople 1930|cobh:queenstown 1920|dun laoghaire:kingstown 1920|toronto:york 1834|ottawa:bytown 1855|
kitchener:berlin 1916""".replace("\n", "").split("|"):
    _now, _, _then = _line.partition(":")
    _BEFORE[_now] = [(x.rpartition(" ")[0].strip(), int(x.rpartition(" ")[2])) for x in _then.split(",")]


def _has(text: str, name: str) -> bool:
    found = re.search(rf"\b{name}\b", text)
    # "West Virginia" does not say Virginia.
    return bool(found) and not (name == "virginia" and not re.search(r"(?<!west )\bvirginia\b", text))


def states(places: Iterable[str]) -> list[str]:
    """US states named in some places, in order. Never guessed from a town alone."""
    found: list[str] = []
    for place in places:
        text = fold(place)
        there = next((now for old, now in _TERRITORIES.items() if old in text), None) or next(
            ((s,) for s in STATES if re.search(rf"\b{s}\b", text)), ())
        found += [s for s in there if s not in found]
    return found


# What a place names by itself when it is wider than a town, besides the states.
_WIDE = frozenset("""usa us united states of america united kingdom great britain england wales scotland ireland
northern ireland canada ontario quebec nova scotia new brunswick manitoba saskatchewan alberta british columbia
newfoundland australia new south wales queensland tasmania victoria netherlands holland belgium france germany prussia
bavaria saxony hanover austria hungary bohemia moravia galicia poland russia norway sweden denmark finland iceland
italy sicily switzerland spain portugal""".split())


def town(place: str) -> str:
    """The part of a place that is narrower than a county, or nothing when it gives no such part.

    Places are written narrow to wide, such as "Harlow, Penfold County, Ohio". Of three parts or more the last two are
    taken for the county and the state, also where the word county is left out.
    """
    parts = [x for x in (fold(p) for p in place.split(",")) if x]
    if len(parts) > 1:
        parts = parts[:-2] if len(parts) > 2 else parts[:1]
    return " ".join(p for p in parts if not re.search(r"\b(county|co|province|parish of)\b", p)
                    and p not in STATES and not set(p.split()) <= _WIDE)


def joined(text: str) -> str:
    """Some folded text with each state's name as one word, so that New York and New Jersey have nothing in common."""
    for name in _LONG:
        text = re.sub(rf"\b{name}\b", name.replace(" ", "_"), text)
    return text


def explain(ours: Iterable[str], theirs: str, year: int | None) -> str:
    """How two places that share no name can be the same, or an empty string. ``year`` is when the record is from."""
    other = fold(theirs)
    for place in ours:
        text = fold(place)
        for present, earlier in _BEFORE.items():
            for name, until in earlier:
                if year is not None and year > until + 1:
                    continue
                if (_has(text, present) and _has(other, name)) or (_has(other, present) and _has(text, name)):
                    return f"{present.title()} was {name.title()}, or part of it, until {until}"
    return ""

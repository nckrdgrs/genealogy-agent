"""The 1950 and 1940 censuses, whose page images the National Archives gives away freely."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode

import httpx

from ..names import fold, same_given, same_surname, words
from ..places import states
from ..tree import Known
from .assisted import Assisted
from .base import USER_AGENT, Connector, Found, Lead, Query, SourceError

ABBREVIATIONS = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY",
    "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY"}


HOUSEHOLD = 12  # the most entries that are taken for one family
OLDEST = 100  # no older than this in a census that is searched for someone


def _counted_in(person: Known, year: int) -> bool:
    """Whether they were probably alive in a census year, going by when they were born and died."""
    if person.death[1] and person.death[1] < year:
        return False
    born = person.birth_year or person.birth_guess
    return bool(born and year - OLDEST <= born <= year)


def _listed_as(person: Known, year: int) -> list[str]:
    """The surnames to look under. A grown woman was usually counted under her husband's."""
    return [person.surname] if _child_in(person, year) else list(dict.fromkeys([*person.married, person.surname]))


def _child_in(person: Known, year: int) -> bool:
    """Whether they were probably a child at home in a census year."""
    if person.death[1] and person.death[1] < year:
        return False
    if person.birth_year:
        return year - 20 <= person.birth_year <= year
    guess = person.birth_guess
    return bool(guess and guess - 15 <= year and guess + 15 >= year - 20)


def household_score(names: list[str], given: str, surname: str, kin: Sequence[str] = ()) -> int:
    """How well a page's rough name list fits: 2 for the full name, 1 for the first name listed under the surname.

    The census writes a surname once for the head of a household and leaves it off for the others. ``kin`` has the first
    names of a husband, wife or children. One of them listed close by counts for 2 more, because it tells the right
    household from others of the name.
    """
    score = _score(names, given, surname)
    if not score or not kin:
        return score
    for i, entry in enumerate(names):
        if any(len(w) > 2 and same_surname(w, surname) for w in words(entry)):
            near = names[max(0, i - HOUSEHOLD):i + HOUSEHOLD]
            if _score(near, given, surname) and any(_score(near, k, surname) for k in kin):
                return score + 2
    return score


def _score(names: Sequence[str], given: str, surname: str) -> int:
    first = (words(given) or [""])[0]
    best, family_ends = 0, -1
    for i, entry in enumerate(names):
        parts = words(entry)
        family = [w for w in parts if len(w) > 2 and same_surname(w, surname)]
        named = any(len(w) > 2 and w not in family[:1] and same_given(first, w) for w in parts)
        if family:
            family_ends = i + HOUSEHOLD
            best = max(best, 2 if named else 0)
        elif named and i <= family_ends and len([w for w in parts if len(w) > 2]) == 1:
            best = max(best, 1)
    return best


class Census1950(Connector):
    id = "census-1950"
    name = "1950 census"
    records = ("census",)
    years = (1950, 1950)
    about = "National Archives census pages. The agent searches the names and downloads the pages that fit."
    limits = "The names were read by a computer, so some families cannot be found by name"
    website = "https://1950census.archives.gov/search/"
    order = 30
    birth_name = True
    american = True
    interval = 5.0
    same_for_everyone = True
    complete = "It covers everyone counted, but a computer read the names, so some families are missed"
    API = "https://1950census.archives.gov/api/search"
    MOST = 3  # pages kept from one search, because each has to be read

    def plan(self, person: Known) -> list[Query]:
        if not person.given or not person.surname or not _counted_in(person, 1950):
            return []
        kin = [] if _child_in(person, 1950) else [given.split()[0] for given, _ in (*person.spouses, *person.children)
                                                  if given.split()]
        found = []
        for surname in _listed_as(person, 1950):
            name = f"{surname} {person.given.split()[0]}"
            found += [Query(f"{fold(name)}|{state}", f"“{name}”{', ' + state.title() if state else ''}",
                            {"name": name, "given": person.given, "surname": surname,
                             "state": ABBREVIATIONS.get(state, ""), **({"kin": kin} if kin else {})})
                      for state in states(person.places)[:3] or [""]]
        return found

    def _pages(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = self.http.json(self.API, params)
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise SourceError(f"{self.name} did not send usable data. It may be down.")
        return results

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        fits = []
        for page in self._pages({"name": p["name"], "size": 100, **({"state": p["state"]} if p["state"] else {})}):
            image, number = str(page.get("image") or ""), str(page.get("scheduleId") or "")
            if not number or not re.fullmatch(r"[\w./-]+\.jpg", image):
                continue
            # The computer's reading and any names volunteers typed in.
            score = max(household_score([str(x.get("name") or "") for x in page.get(key) or []],
                                        p["given"], p["surname"], p.get("kin", ())) for key in ("names", "transcribe"))
            if score:
                fits.append((score, page, image, number))
        fits.sort(key=lambda x: -x[0])  # keeps the site's own order among equals
        return [Lead(number, f"1950 census, {page.get('county')}, {page.get('state')}, district {page.get('ed')}, "
                             f"page {int(m[1]) if (m := re.search(r'(\d+)\.jpg$', image)) else number}",
                     f"{self.website}?{urlencode({'scheduleId': number, 'page': 1})}", data={"image": image})
                for _, page, image, number in fits[:self.MOST]]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        image = lead.data["image"].replace("/", "%2F")
        return Found(lead.title, lead.url, file=self.http.get(
            f"https://1950census.archives.gov/iiif/2/{image}/full/3000,/0/default.jpg"))

    def test(self) -> str:
        return f"Connected. Pages found by a sample search: {len(self._pages({'name': 'Smith', 'size': 5}))}."


class Census1940(Assisted):
    id = "census-1940"
    name = "1940 census"
    records = ("census",)
    years = (1940, 1940)
    about = "National Archives census pages. You look up where the family is listed and the agent downloads the page."
    limits = ("The National Archives has no name index for 1940, so the search opens on FamilySearch, which is free. "
              "Note the enumeration district and the sheet number")
    website = "https://www.archives.gov/research/census/1940"
    order = 32
    birth_name = True
    american = True

    def link(self, person: Known) -> str:
        surname = next(iter(_listed_as(person, 1940)), person.surname)
        q: dict[str, object] = {"q.givenName": person.given, "q.surname": surname}
        year = person.birth_year
        if year:
            q |= {"q.birthLikeDate.from": year - 3, "q.birthLikeDate.to": year + 3}
        return "https://www.familysearch.org/en/search/record/results?" + urlencode(
            {**q, "f.collectionId": 2000219})

    def applies(self, person: Known) -> str:
        if not person.given or not person.surname or not _counted_in(person, 1940):
            return ""
        return "They were probably a child living with their parents in 1940." if _child_in(person, 1940) else \
            "They were probably alive in 1940, so it would show where they lived, and with whom."


ARCHIVE_1940 = "https://nara-1940-census.s3.us-east-2.amazonaws.com/"


def page_1940(state: str, district: str, sheet: str, transport: httpx.BaseTransport | None = None) -> tuple[str, str]:
    """The title and image address of one 1940 page.

    ``sheet`` is written as on the page, such as 5B. A plain number means the nth image of the district.
    """
    code = ABBREVIATIONS.get(fold(state)) or state.strip().upper()
    if code not in ABBREVIATIONS.values():
        raise SourceError("Give the state, such as Ohio.")
    ed = re.sub(r"\s", "", district).upper()
    if not re.fullmatch(r"\d+-\d+[A-Z]?", ed):
        raise SourceError("An enumeration district looks like 11-87.")
    want = re.fullmatch(r"(\d{1,3})([AB]?)", re.sub(r"\s", "", sheet).upper())
    if not want or want[1].strip("0") == "":
        raise SourceError("A sheet looks like 5B.")
    # The state's index can be 50 MB, so pick out this district's images while it streams past.
    pattern = re.compile(rf"population-schedules/{code.lower()}/([^/\"]+)/ed/{ed}/([^/\"]+\.jpg)", re.IGNORECASE)
    found: dict[str, str] = {}
    rest = ""
    try:
        with (httpx.Client(timeout=60, transport=transport, headers={"User-Agent": USER_AGENT}) as client,
              client.stream("GET", f"{ARCHIVE_1940}metadata/json/{code.lower()}.json") as r):
            if r.status_code != 200:
                raise SourceError(f"The 1940 census answered with error {r.status_code}.")
            for chunk in r.iter_text(1 << 20):
                rest += chunk
                for m in pattern.finditer(rest):
                    found[m[2]] = m[0]
                rest = rest[-300:]
    except httpx.HTTPError as exc:
        raise SourceError("The 1940 census could not be reached. Try again later.") from exc
    if not found:
        raise SourceError(f"There is no district {ed} in {code} in the 1940 census.")
    images = [found[k] for k in sorted(found)]
    number = int(want[1])
    position = 2 * (number - 1) + (want[2] == "B") if want[2] else number - 1
    if position >= len(images):
        raise SourceError(f"District {ed} has {len(images)} pages, so sheet {want[0]} is out of order. Sheets from 61 "
                          f"up are usually the last pages. Enter a plain number up to {len(images)} to get that page.")
    county = images[position].split("/")[2].replace("-", " ").title()
    label = f"sheet {want[0]}" if want[2] else f"page {number} of {len(images)}"
    return f"1940 census, {county}, {code}, district {ed}, {label}", ARCHIVE_1940 + images[position]

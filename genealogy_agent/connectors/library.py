"""Printed books of the Library of Congress: town directories, and histories of families and places.

The site finds a book by its title, subject and place, not by the names inside it. So the agent picks the books for a
person's town or surname, and then looks for the person in the text of each.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlsplit

from ..artifacts import passages
from ..names import fold, full
from ..places import states
from ..tree import Known
from .base import Connector, Found, Lead, Query, SourceError

LAST = 2030  # no book is newer
GROWN = 16  # directories list working people and householders
NAMED_PAGES = 4  # the most pages of one book that are kept
WIDTH = 700  # characters kept on each side of a name


def _town(place: str) -> tuple[str, str]:
    """The town or county a place begins with, and its state. Empty unless both are given."""
    parts = [x.strip() for x in place.split(",")]
    found = states([place])
    if len(parts) < 2 or not found or states(parts[:1]) and fold(parts[0]) == found[0]:
        return "", ""
    return parts[0].replace('"', ""), found[0]


class Books(Connector):
    """What the two sources below share."""

    website = "https://www.loc.gov/"
    limits = "20 searches a minute, shared with the Library's newspapers"
    american = True
    interval = 30.0  # the newspapers use most of what the site allows

    def _search(self, query: Query, address: str, **terms: Any) -> list[dict[str, Any]]:
        data = self.http.json(address, {"fo": "json", "c": 10, "at": "results,pagination", **terms,
                                        **({"sp": query.page} if query.page > 1 else {})})
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise SourceError(f"{self.name} did not send usable data. It may be down.")
        return [x for x in results if isinstance(x, dict)]

    def _lead(self, item: dict[str, Any], query: Query) -> Lead | None:
        """A book whose text is open, with where that text is."""
        text = next((str(x["fulltext_derivative"]) for x in item.get("resources") or [] if isinstance(x, dict)
                     and _ours(x.get("fulltext_derivative"))), "")
        address = re.search(r"/item/([\w.-]+)", str(item.get("url") or item.get("id") or ""))
        if not text or not address:
            return None
        title, year = str(item.get("title") or "Untitled book").strip()[:180], str(item.get("date") or "")[:4]
        return Lead(address[1], f"{title}{f' ({year})' if year and year not in title else ''}",
                    f"{self.website}item/{address[1]}/", year,
                    {"text": text, **({"names": query.params["names"]} if query.params.get("names") else {})})

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        pages = self.http.json(lead.data["text"], None)
        if not isinstance(pages, dict):
            raise SourceError(f"{self.name} did not send the text of this book.", permanent=True)
        names = person.names + [(given, surname) for given, surname in lead.data.get("names", [])]
        found: list[tuple[str, str]] = []
        for number, page in pages.items():
            words = str(page.get("fulltext") or "") if isinstance(page, dict) else ""
            if near := passages(words, names, around=WIDTH, limit=3 * WIDTH):
                found.append((str(number), near))
        if not found:
            raise SourceError("The person is not named in this book.", permanent=True)
        kept = "\n\n".join(f"Image {n} of the scan\n{near}" for n, near in found[:NAMED_PAGES])
        more = len(found) - NAMED_PAGES
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{kept}",
                     note=f"The name is on {more} more page{'s' * (more != 1)} of this book." if more > 0 else "")

    def test(self) -> str:
        found = self._search(Query("", "", {}), f"{self.website}books/", q="Ohio", fa=self.shelf)
        return f"Connected. Books found by a sample search: {len(found)}."

    shelf = "online-format:online text"


class Directories(Books):
    id = "loc-directories"
    name = "US town directories"
    about = ("City, county and telephone directories at the Library of Congress. They give a home and often a job for "
             "the years between censuses.")
    holds = ("directory",)
    order = 43
    kind = "record"
    years = (1785, 1960)
    shelf = "online-format:online text|subject:directories"
    PHONES = "https://www.loc.gov/collections/united-states-telephone-directory-collection/"
    PHONES_FROM = 1900
    TOWNS = 2

    def _span(self, person: Known) -> tuple[int, int] | None:
        born = person.birth_year or person.birth_guess
        if not born:
            return None
        low = max(born + GROWN, self.years[0])
        high = min(person.death_year or born + 85, self.years[1])
        return (low, high) if low <= high else None

    def plan(self, person: Known) -> list[Query]:
        span = self._span(person)
        if not span or not person.given or not person.surname:
            return []
        found: list[Query] = []
        seen: set[tuple[str, str]] = set()
        for place in person.places:
            town, state = _town(place)
            if not town or (fold(town), state) in seen or len(seen) == self.TOWNS:
                continue
            seen.add((fold(town), state))
            for shelf, low, what in (("books", span[0], "Directories"),
                                     ("phones", max(span[0], self.PHONES_FROM), "Telephone books")):
                if low <= span[1]:
                    found.append(Query(f"{shelf}|{fold(town)}|{state}|{low}-{span[1]}|{fold(person.surname)}",
                                       f"{what} of {town}, {state.title()}, {low}–{span[1]}",
                                       {"shelf": shelf, "town": town, "state": state, "from": low, "to": span[1],
                                        "names": [[person.given, person.surname]]}))
        return found

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        years = {"dates": f"{p['from']}/{p['to']}"}
        rows = self._search(query, self.PHONES, q=p["town"], fa=f"location:{p['state']}", **years) \
            if p["shelf"] == "phones" else self._search(query, f"{self.website}books/", q=f"{p['town']} {p['state']}",
                                                        fa=self.shelf, **years)
        query.more = False  # the best fits come first
        town = re.sub(r"\s+(county|co\.?|township)$", "", fold(p["town"]))
        # The site also offers books that only mention the town, such as a directory of poultry breeders.
        fits = [x for x in rows if town in fold(f"{x.get('title')} {' '.join(map(str, x.get('location') or []))}")
                and p["state"] in {fold(str(y)) for y in x.get("location") or []}]
        return [lead for x in fits if (lead := self._lead(x, query))][:4]


class FamilyHistories(Books):
    id = "loc-histories"
    name = "Library of Congress histories"
    about = ("Published histories of American families, towns and counties. Treated as clues, because authors make "
             "mistakes.")
    holds = ("book", "birth", "marriage", "death")
    order = 58
    kind = "clue"
    shelf = "online-format:online text|subject:genealogy"

    def plan(self, person: Known) -> list[Query]:
        if len(fold(person.surname)) < 3 or not person.given:
            return []
        surname, born = person.surname.replace('"', ""), person.birth_year or person.birth_guess
        since = {"from": born} if born else {}  # an older book cannot name them
        found = [Query(f"family|{fold(surname)}", f"Published histories of the {surname} family",
                       {"q": surname, **since})]
        for place in person.places:
            town, state = _town(place)
            if town:
                found.append(Query(f"place|{fold(town)}|{state}|{fold(full(person.given, person.surname))}",
                                   f"Published histories of {town}, {state.title()}",
                                   {"q": f"{town} {state}", **since}))
                break
        return found

    def search(self, query: Query) -> list[Lead]:
        rows = self._search(query, f"{self.website}books/", q=query.params["q"], fa=self.shelf,
                            **({"dates": f"{query.params['from']}/{LAST}"} if query.params.get("from") else {}))
        query.more = len(rows) >= 10
        return [lead for x in rows if (lead := self._lead(x, query))][:6]


def _ours(address: Any) -> bool:
    """Whether an address the site gave is one of its own files."""
    parts = urlsplit(str(address or ""))
    return parts.scheme == "https" and parts.hostname == "tile.loc.gov" and quote(parts.path, safe="/%:") == parts.path


__all__ = ["Directories", "FamilyHistories"]

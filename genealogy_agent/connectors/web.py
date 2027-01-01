"""Searching the open web, through the user's own SearXNG or the Brave Search API."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urldefrag, urlsplit

from ..artifacts import WHOLE_PAGE, passages
from ..court import Wanted
from ..names import fold, full, search_forms
from ..tree import Known
from .base import Connector, Credential, Found, Lead, Query, SourceError
from .pages import Robots, open_page, public

# People-finder sites sell current addresses and phone numbers and name no records, so they are never opened.
PEOPLE_FINDERS = {
    "whitepages", "spokeo", "beenverified", "truepeoplesearch", "fastpeoplesearch", "radaris", "mylife", "intelius",
    "peoplefinders", "instantcheckmate", "truthfinder", "peekyou", "zabasearch", "usphonebook", "thatsthem",
    "clustrmaps", "nuwber", "searchpeoplefree", "familytreenow", "ussearch", "pipl", "addresses", "anywho", "411"}
SOCIAL = {"facebook", "instagram", "linkedin", "twitter", "x", "tiktok", "pinterest", "youtube"}
SEARCHED_ELSEWHERE = {"wikitree", "wikidata"}  # they have connectors of their own, and one copy is enough


def labels(url: str) -> set[str]:
    """The parts of a host name before its ending, so ancestry.co.uk and search.ancestry.com both give ancestry."""
    try:
        return set((urlsplit(url).hostname or "").lower().split(".")[:-1])
    except ValueError:
        return set()


class NotNamed(SourceError):
    """The page is there, but not the person. ``unrun`` tells whether running its scripts might still change that."""

    def __init__(self, unrun: bool) -> None:
        super().__init__("The person is not named on this page.", permanent=True)
        self.unrun = unrun


class WebSearch(Connector):
    id = "web-search"
    name = "Web search"
    about = ("Searches the open web for family pages, county histories, transcribed records and obituaries. "
             "What it finds shows where to look, and is never proof.")
    limits = "Off until you turn it on in Settings. Sends names, years and places to the search engine"
    kind = "clue"
    holds = ("obituary", "family tree", "book")
    order = 66
    interval = 6.0
    enabled_by_default = False
    credentials = (Credential("brave_key", "Brave Search API key", "https://brave.com/search/api/"),
                   Credential("searxng_key", "SearXNG API key"))  # only for one behind a proxy that asks for it
    BRAVE = "https://api.search.brave.com/res/v1/web/search"
    SAMPLE = "family history genealogy"
    MOST = 5  # pages opened from one search

    def __init__(self, transport: Any = None) -> None:
        super().__init__(transport)
        self.provider, self.address = "searxng", ""
        self.robots = Robots(self.http)
        # Set by the registry: whether a page belongs to a source whose own rules keep the agent out.
        self.barred: Callable[[str], bool] = lambda url: False

    def configure(self, settings: Any) -> None:
        self.provider, self.address = settings.web_provider, settings.web_address

    def missing(self, has: Callable[[str], bool]) -> list[str]:
        if self.provider == "brave":
            return [] if has("brave_key") else ["Brave Search API key"]
        return [] if self.address else ["SearXNG address"]

    # Searching --------------------------------------------------------------------------

    def plan(self, person: Known) -> list[Query]:
        forms = search_forms(person.given, person.surname)
        if not forms:
            return []
        name, short = f'"{forms[0]}"', f'"{forms[1] if len(forms) > 1 else forms[0]}"'
        born, place = person.birth_year, person.places[0] if person.places else ""
        married = next((full(*s) for s in person.spouses if all(s)), "")
        if not (born or person.death_year or place or married):
            return []  # a bare name finds only strangers
        texts = [f"{name} {born or ''} {place} genealogy{' parents' if person.seeking else ''}"]
        if person.death_year and "obituary" not in person.ruled_out:
            texts.append(f"{short} obituary {person.death_year} {place}")
        if married:
            texts.append(f'{short} "{married}" family history')
        if person.seeking:
            texts.append(f"{short} {born or ''} {place} son OR daughter of")
        result: dict[str, Query] = {}
        for text in texts:
            text = " ".join(text.split())
            result.setdefault(fold(text), Query(fold(text), text, {"q": text, "names": list(map(list, person.names))}))
        return list(result.values())

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        forms = search_forms(wanted.given, wanted.surname)
        if not forms:
            return []
        year = str(wanted.low) if wanted.low and wanted.low == wanted.high else ""
        place = wanted.place or (person.places[0] if person.places else "")
        text = " ".join(f'"{forms[0]}" {wanted.record} record {year} {place}'.split())
        return [Query(fold(text), f"{text} (to settle a question)",
                      {"q": text, "names": [[wanted.given, wanted.surname], *map(list, person.names)]})]

    def _results(self, q: str) -> list[dict[str, Any]]:
        if self.provider == "brave":
            data = self.http.json(self.BRAVE, {"q": q[:400], "count": 20},
                                  {"X-Subscription-Token": self.secrets.get("brave_key", ""),
                                   "Accept": "application/json"})
            web = data.get("web") if isinstance(data, dict) else None
            found = web.get("results", []) if isinstance(web, dict) else []
            return [{"url": x.get("url"), "title": x.get("title"), "content": x.get("description")} for x in found]
        key = self.secrets.get("searxng_key", "")
        try:
            data = self.http.json(f"{self.address}/search", {"q": q, "format": "json"},
                                  {"X-API-Key": key} if key else None)
        except SourceError as exc:
            if exc.status == 401:
                raise SourceError("SearXNG refused the API key. Check it in Settings, Web search." if key else
                                  "SearXNG asks for an API key. Enter it in Settings, Web search.") from exc
            if exc.status == 403:
                about = "Check the API key. If it is right," if key else "If it needs an API key, enter it. Otherwise,"
                raise SourceError(f"SearXNG refused the search. {about} add json to the list under search, formats in "
                                  "its settings.yml, and restart it.") from exc
            raise
        found = data.get("results") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError("The SearXNG address answered, but not with search results. Check the address.")
        broken = data.get("unresponsive_engines") or []
        # One engine is often down, so only a search that always finds something tells an outage from a dead end.
        if not found and broken and (q == self.SAMPLE or not self._results(self.SAMPLE)):
            names = ", ".join(str(x[0] if isinstance(x, list) and x else x) for x in broken[:4])
            raise SourceError(f"SearXNG's search engines are not answering ({names}).")
        return found

    def search(self, query: Query) -> list[Lead]:
        surnames = {fold(s) for _, s in query.params["names"] if s}
        leads: dict[str, Lead] = {}
        for x in self._results(query.params["q"]):
            url = urldefrag(str(x.get("url") or "")).url
            title, words = str(x.get("title") or ""), str(x.get("content") or "")
            if not url.startswith(("http://", "https://")) or labels(url) & (
                    PEOPLE_FINDERS | SOCIAL | SEARCHED_ELSEWHERE):
                continue
            if not any(s in fold(f"{title} {words} {url}") for s in surnames):
                continue
            leads.setdefault(url, Lead(url, (title or url)[:200], url, words[:300],
                                       {"names": query.params["names"]}))
        return list(leads.values())[:self.MOST]

    def _allowed(self, url: str) -> None:
        public(url)
        self.robots.check(url)

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        if self.barred(lead.url):
            return None  # shown as a link for the user to open
        names = person.names + [(g, s) for g, s in lead.data.get("names", [])]
        page = open_page(self.http, lead.url, self._allowed,
                         lambda p: not passages(p.text, names, whole=WHOLE_PAGE))
        if self.barred(page.url):
            return None
        near = passages(page.text, names, whole=WHOLE_PAGE)
        if not near:
            raise NotNamed(page.unrun)
        return Found(lead.title, page.url, text=f"{lead.title}\n{page.url}\n\n{near}")

    def test(self) -> str:
        return f"Connected. A sample search returned {len(self._results(self.SAMPLE))} results."

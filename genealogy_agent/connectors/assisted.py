"""Sources whose terms do not permit programs. The agent prepares a search and you run it yourself.

For a source with ``rules``, the user can override them. The agent then opens the prepared search itself, without
signing in, and gives up at the first sign-in page, puzzle or refusal. The search is then prepared for the
user as usual.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus, urlencode

from ..artifacts import WHOLE_PAGE, passages
from ..atlas import abroad
from ..names import fold, same_name, split_full
from ..tree import Known
from .base import Connector, Found, Lead, Query, SourceError, on_site
from .pages import Page, Robots, open_page, public

VITAL = ("birth", "baptism", "marriage", "divorce", "death", "burial", "census", "probate", "military", "immigration",
         "naturalization")


def _span(person: Known, width: int = 3) -> tuple[int, int] | None:
    if person.birth_year:
        return person.birth_year - width, person.birth_year + width
    if person.birth_guess:
        return person.birth_guess - 15, person.birth_guess + 15
    return None


class Assisted(Connector):
    mode = "assisted"

    def applies(self, person: Known) -> str:
        return "It may hold a record that names the parents." if person.given and person.surname else ""

    # Only used once the user has overridden the source's rules ----------------------------

    def _own(self, url: str) -> None:
        public(url)
        if not on_site(url, self.sites):
            raise SourceError(f"That address is not part of {self.name}.", permanent=True)

    def plan(self, person: Known) -> list[Query]:
        if not self.overridden or not self.applies(person):
            return []
        url = self.link(person)
        if url == self.website:
            return []  # only a page to type the name into
        names: dict[str, Any] = {"given": person.given, "surname": person.surname}
        return [Query(fold(url), f"“{person.name}”, opened by the agent", {"url": url, **names})]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        page = open_page(self.http, p["url"], self._own, lambda x: not self._leads(x, p["given"], p["surname"]))
        leads = self._leads(page, p["given"], p["surname"])
        if not leads and len(page.text) < 1500 and fold(p["surname"]) not in fold(page.text):
            needs = "a sign-in" if self.http.browser and self.http.browser.on else "a browser or a sign-in"
            raise SourceError(f"{self.name} shows nothing without {needs}, so this is left for you.", permanent=True)
        return list(leads.values())[:5]

    def _leads(self, page: Page, given: str, surname: str) -> dict[str, Lead]:
        """The links on a page of results that have the person's name."""
        leads: dict[str, Lead] = {}
        for url, label in page.links:
            if not url.startswith("https://") or not on_site(url, self.sites):
                continue
            words = " ".join(label.split()[:6])
            if any(same_name(split_full(" ".join(words.split()[:n])), (given, surname))
                   for n in range(2, 1 + len(words.split()))):
                leads.setdefault(url, Lead(url, f"{words}, {self.name}", url))
        return leads

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        if not self.overridden:
            return None
        page = open_page(self.http, lead.url, self._own,
                         lambda p: not passages(p.text, person.names, whole=WHOLE_PAGE))
        near = passages(page.text, person.names, whole=WHOLE_PAGE)
        # A web page about a record is not the record, so it can only be a clue.
        return Found(lead.title, page.url, text=f"{lead.title}\n\n{near}", kind="clue") if near else None


BLANKS = ("given", "surname", "name", "birth_year", "death_year", "place")


def filled(search: str, person: Known) -> str:
    """A search address with what is known of someone in its blanks."""
    given = {"given": person.given, "surname": person.surname, "name": person.name,
             "birth_year": person.birth_year or "", "death_year": person.death_year or "",
             "place": person.places[0] if person.places else ""}
    for blank in BLANKS:
        search = search.replace(f"{{{blank}}}", quote_plus(str(given[blank])))
    return search


class RobotsKept(Assisted):
    """A site whose ``robots.txt`` is followed even when the user set its own rules aside."""

    def __init__(self, transport: Any = None) -> None:
        super().__init__(transport)
        self.robots = Robots(self.http)

    def _own(self, url: str) -> None:
        super()._own(url)
        self.robots.check(url)


UNLOCKS = ("The agent opens its searches itself. It does not sign in, and it stops at any sign-in page, puzzle or "
           "refusal")


class OwnPapers(Assisted):
    id = "own-papers"
    name = "Your own papers and photos"
    about = "Certificates, Bibles, letters, funeral cards and photos. The best starting proof there is."
    order = 10
    birth_name = True
    records = ("birth", "marriage", "divorce", "death", "obituary", "probate", "military", "naturalization", "bible")

    def applies(self, person: Known) -> str:
        born = person.birth_year or person.birth_guess
        if born and born < 1860:
            return ""
        found = ["birth", *([] if "marriage" in person.ruled_out else ["marriage"]),
                 *([] if person.living == "yes" else ["death"])]
        kinds = f"{', '.join(found[:-1])} or {found[-1]}" if len(found) > 1 else found[0]
        if person.living == "yes":
            return f"A {kinds} certificate or a family Bible page would name the parents."
        obituary = " or" if "obituary" in person.ruled_out else ", obituary or"
        return f"A {kinds} certificate{obituary} family Bible page would name the parents."


class FamilySearch(Assisted):
    id = "familysearch"
    name = "FamilySearch"
    about = "The most useful free source: census, birth, marriage and death records."
    limits = "Free account"
    cost = "free"
    sites = ("familysearch",)
    rules = "Its terms bar bulk copying, and its developer rules bar AI use of its content"
    unlocks = UNLOCKS
    website = "https://www.familysearch.org/en/search/"
    order = 20
    records: tuple[str, ...] = VITAL
    ai_allowed = False

    def link(self, person: Known) -> str:
        q: dict[str, object] = {"q.givenName": person.given, "q.surname": person.surname}
        span = _span(person)
        if span:
            q |= {"q.birthLikeDate.from": span[0], "q.birthLikeDate.to": span[1]}
        if person.places:
            q["q.anyPlace"] = person.places[0]
        return "https://www.familysearch.org/en/search/record/results?" + urlencode(q)

    def applies(self, person: Known) -> str:
        if not (person.given and person.surname):
            return ""
        first = "birth" if person.living == "yes" else "death"
        first += "" if "marriage" in person.ruled_out else " or marriage"
        born = person.birth_year or person.birth_guess
        then = ", then a census as a child" if born is None or born <= 1950 else ""
        return f"Look first for a {first} record, which usually names both parents{then}."


class FindAGrave(Assisted):
    id = "find-a-grave"
    name = "Find a Grave"
    about = "Gravestone photos and family links. A photo of a stone is a record; the family links are clues."
    sites = ("findagrave",)
    rules = ("It is under Ancestry's terms, which bar programs from using it more than a person would, and bar using "
             "its content to train AI")
    unlocks = UNLOCKS
    website = "https://www.findagrave.com/memorial/search"
    order = 35
    records = ("burial",)
    stones = True

    def link(self, person: Known) -> str:
        q: dict[str, object] = {"firstname": (person.given.split() or [""])[0], "lastname": person.surname}
        if person.birth_year:
            q |= {"birthyear": person.birth_year, "birthyearfilter": 3}
        return self.website + "?" + urlencode(q)


class Paid(Assisted):
    enabled_by_default = False
    cost = "paid"
    unlocks = UNLOCKS


class Ancestry(Paid):
    id = "ancestry"
    name = "Ancestry"
    about = "Large record collections. Many public libraries offer it free on their computers."
    sites = ("ancestry", "fold3")
    rules = ("Its terms bar programs from using it more than a person would, and bar using its content to train AI")
    website = "https://www.ancestry.com/search/"
    order = 70
    records = (*VITAL, "obituary")

    def link(self, person: Known) -> str:
        q: dict[str, object] = {"name": f"{person.given}_{person.surname}"}
        if person.birth_year:
            q["birth"] = person.birth_year
        return self.website + "?" + urlencode(q)


class NewspapersCom(Paid):
    id = "newspapers-com"
    name = "Newspapers.com"
    about = "Newspaper pages, including the years after 1963 that free sources lack."
    sites = ("newspapers",)
    rules = ("It is under Ancestry's terms, which bar programs from using it more than a person would, and its "
             "copyright page bars using AI on it")
    website = "https://www.newspapers.com/search/"
    order = 80
    records = ("marriage", "divorce", "death", "burial", "obituary")
    holds = (*records, "newspaper")
    ai_allowed = False

    def link(self, person: Known) -> str:
        q: dict[str, object] = {"keyword": f'"{person.name}"'}
        if person.death_year:
            q |= {"date-start": person.death_year, "date-end": person.death_year + 1}
        return self.website + "?" + urlencode(q)


class MyHeritage(Paid):
    id = "myheritage"
    name = "MyHeritage"
    about = "Records and trees, strongest for families with European roots."
    sites = ("myheritage",)
    rules = ("Its terms bar AI agents and bots, and say a breach means immediate closing of your account and possible "
             "legal action")
    website = "https://www.myheritage.com/research"
    order = 90
    ai_allowed = False
    records = VITAL

    def link(self, person: Known) -> str:
        # The site joins the words of one name with "/3".
        name = " ".join(f"{part}.{'/3'.join(text.split())}" for part, text in
                        (("fn", person.given), ("ln", person.surname)) if text)
        return self.website + "?" + urlencode({"action": "query", "formId": "master", "formMode": 1,
                                               "qname": f"Name {name}", "qevents": "List"})


class Abroad(Assisted):
    """A free site for one country, prepared only for people with a place there."""

    years = (1500, 2100)
    born: tuple[int, int] | None = None  # when those it helps with were born, if not in ``years``
    why = "Birth, marriage and church records there usually name both parents."

    def applies(self, person: Known) -> str:
        born, (first, last) = person.birth_year or person.birth_guess, self.born or self.years
        return self.why if self.covers(person) and (born is None or first <= born <= last) else ""

    def covers(self, person: Known) -> bool:
        return bool(person.given and person.surname and set(self.places) & set(abroad(person.places)))


class IrishGenealogy(Abroad):
    id = "irish-genealogy"
    name = "Irish Genealogy"
    about = "Irish civil and church records with free page images, run by the Irish government."
    website = "https://www.irishgenealogy.ie/"
    places = ("ireland",)
    order = 21
    records = ("birth", "baptism", "marriage", "death", "burial")


class IrishCensus(Abroad):
    id = "irish-census"
    name = "Irish census 1901 to 1926"
    about = "Free household forms from the National Archives of Ireland, which list children with their parents."
    website = "https://nationalarchives.ie/collections/search-the-census/"
    places = ("ireland",)
    years = (1901, 1926)
    born = (1882, 1926)
    why = "They were probably a child at home in 1901, 1911 or 1926."
    order = 22
    birth_name = True
    records = ("census",)


class FreeReg(Abroad):
    id = "freereg"
    name = "FreeREG"
    about = "Baptisms, marriages and burials from UK parish registers, typed in by volunteers."
    limits = "Its terms allow searches only by hand, so type the names in yourself"
    sites = ("freereg",)
    website = "https://www.freereg.org.uk/"
    places = ("england", "wales", "scotland")
    years = (1530, 1900)
    order = 23
    records = ("baptism", "marriage", "burial")


class FreeBmd(Abroad):
    id = "freebmd"
    name = "FreeBMD"
    about = "The index of births, marriages and deaths in England and Wales from 1837."
    limits = "Its terms allow searches only by hand, so type the names in yourself"
    sites = ("freebmd",)
    website = "https://www.freebmd.org.uk/search"
    places = ("england", "wales")
    years = (1837, 1995)
    why = "From 1911 its birth index gives the mother's maiden name, and it leads to the certificate."
    order = 24
    records = ("birth", "marriage", "death")


class LibraryCanada(Abroad):
    id = "library-canada"
    name = "Library and Archives Canada"
    about = "Free Canadian censuses, immigration, land and military records."
    website = "https://library-archives.canada.ca/eng/collection/research-help/genealogy-family-history"
    places = ("canada",)
    why = "Its censuses list children with their parents."
    order = 25
    records = ("census", "military", "immigration", "naturalization")


class Antenati(Abroad):
    id = "antenati"
    name = "Antenati"
    about = "Free images of Italian birth, marriage and death registers from the state archives."
    website = "https://antenati.cultura.gov.it/"
    places = ("italy",)
    years = (1800, 1945)
    order = 26
    birth_name = True
    records = ("birth", "marriage", "death")


class Matricula(Abroad):
    id = "matricula"
    name = "Matricula"
    about = "Free images of church books from Germany, Austria and neighboring countries."
    limits = "Has no name index, so you need the parish"
    sites = ("matricula-online",)
    rules = "Its terms bar scripts and AI agents, bulk downloads, and text and data mining"
    ai_allowed = False
    website = "https://data.matricula-online.eu/en/"
    places = ("germany", "austria")
    years = (1550, 1940)
    order = 27
    records = ("baptism", "marriage", "burial")


class Geneteka(Abroad):
    id = "geneteka"
    name = "Geneteka"
    about = "A free index of Polish parish and civil registers, made by volunteers."
    website = "https://geneteka.genealodzy.pl/"
    places = ("poland",)
    years = (1600, 1940)
    order = 28
    records = ("birth", "baptism", "marriage", "death")


class Digitalarkivet(Abroad):
    id = "digitalarkivet"
    name = "Digitalarkivet"
    about = "Free Norwegian church books and censuses from the national archives."
    website = "https://www.digitalarkivet.no/en/"
    places = ("norway",)
    order = 29
    records = ("birth", "baptism", "marriage", "burial", "census")


class PassengerLists(Abroad):
    id = "ellis-island"
    name = "Statue of Liberty passenger lists"
    about = "Arrivals in New York from 1820 to 1957. Later lists name a relative left behind, often a parent."
    limits = "Free account"
    cost = "free"
    website = "https://heritage.statueofliberty.org/passenger"
    places = ("ireland", "england", "wales", "scotland", "italy", "germany", "austria", "poland", "norway",
              "netherlands", "belgium")
    years = (1820, 1957)
    born = (1840, 1945)
    why = "If they came through New York from 1907 on, the list may name a parent left behind."
    order = 36
    records = ("immigration",)

    def applies(self, person: Known) -> str:
        from ..fitting import stayed_abroad

        # The lists name a parent only from 1907, and nobody arrived who lived and died at home.
        early = person.death_year and person.death_year < 1907
        return "" if early or stayed_abroad(person) else super().applies(person)


class OldFulton(Assisted):
    id = "old-fulton"
    name = "Old Fulton New York Postcards"
    about = "Millions of free newspaper pages, mostly from New York, including years after 1963."
    website = "https://www.fultonhistory.com/Fulton.html"
    order = 41
    places = ("new york",)
    records = ("marriage", "divorce", "death", "burial", "obituary")
    holds = (*records, "newspaper")

    def applies(self, person: Known) -> str:
        died = person.death_year
        near = any("new york" in fold(p) for p in person.places)
        return "An obituary often names the parents, or brothers and sisters who lead to them." \
            if near and died and 1830 <= died <= 2010 and person.surname and "obituary" not in person.ruled_out else ""

    def covers(self, person: Known) -> bool:
        return any("new york" in fold(p) for p in person.places)


FREE = (IrishGenealogy, IrishCensus, FreeReg, FreeBmd, LibraryCanada, Antenati, Matricula, Geneteka, Digitalarkivet,
        PassengerLists, OldFulton)

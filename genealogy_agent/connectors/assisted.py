"""Sources whose terms do not permit programs. The agent prepares a search and you run it yourself."""

from __future__ import annotations

from urllib.parse import urlencode

from ..tree import Known
from .base import Connector

VITAL = ("birth", "baptism", "marriage", "death", "burial", "census", "probate", "military", "immigration")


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


class OwnPapers(Assisted):
    id = "own-papers"
    name = "Your own papers and photos"
    about = "Certificates, Bibles, letters, funeral cards and photos. The best starting proof there is."
    order = 10
    records = ("birth", "marriage", "death", "obituary", "bible")

    def applies(self, person: Known) -> str:
        born = person.birth_year or person.birth_guess
        if born and born < 1860:
            return ""
        return "A birth, marriage or death certificate, obituary or family Bible page would name the parents."


class FamilySearch(Assisted):
    id = "familysearch"
    name = "FamilySearch"
    about = "The most useful free source: census, birth, marriage and death records."
    limits = "Free account. Its developer rules bar AI use of its content, so you type in what a record says"
    website = "https://www.familysearch.org/en/search/"
    order = 20
    records = VITAL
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
        return "Look first for a death or marriage record, which usually names both parents, then a census as a child."


class FindAGrave(Assisted):
    id = "find-a-grave"
    name = "Find a Grave"
    about = "Gravestone photos and family links. A photo of a stone is a record; the family links are clues."
    limits = "Its terms bar automated copying"
    website = "https://www.findagrave.com/memorial/search"
    order = 35
    records = ("burial",)

    def link(self, person: Known) -> str:
        q: dict[str, object] = {"firstname": (person.given.split() or [""])[0], "lastname": person.surname}
        if person.birth_year:
            q |= {"birthyear": person.birth_year, "birthyearfilter": 3}
        return self.website + "?" + urlencode(q)


class Paid(Assisted):
    enabled_by_default = False


class Ancestry(Paid):
    id = "ancestry"
    name = "Ancestry"
    about = "Large record collections. Many public libraries offer it free on their computers."
    limits = "Paid. Its terms bar automated use, so you search in your own browser"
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
    limits = "Paid. Its terms bar automated and AI access, so its clippings are kept from the model"
    website = "https://www.newspapers.com/search/"
    order = 80
    records = ("marriage", "death", "burial", "obituary")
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
    limits = "Paid. No public connection for programs"
    website = "https://www.myheritage.com/research"
    order = 90
    records = VITAL

    def link(self, person: Known) -> str:
        # The site joins the words of one name with "/3".
        name = " ".join(f"{part}.{'/3'.join(text.split())}" for part, text in
                        (("fn", person.given), ("ln", person.surname)) if text)
        return self.website + "?" + urlencode({"action": "query", "formId": "master", "formMode": 1,
                                               "qname": f"Name {name}", "qevents": "List"})

"""National collections that are open to programs: Sweden, New Zealand, London's criminal court, and Europeana."""

from __future__ import annotations

import html
import re
from typing import Any

from ..artifacts import passages
from ..atlas import abroad
from ..court import Wanted
from ..names import fold, full, same_given, same_surname, search_forms
from ..tree import Known
from .base import Connector, Credential, Found, Lead, Query, SourceError
from .policies import LISTED, Policy
from .world import _lived, _many, _plain

MOST = 8  # entries kept from one search of births, those of the right parish first


class SwedishBirths(Connector):
    id = "swedish-births"
    name = "Swedish birth registers"
    about = ("Births typed in from Swedish church books by the National Archives. Most name both parents. Many "
             "parishes are still missing.")
    limits = "Used for people with a place in Sweden and a known year of birth"
    website = "https://sok.riksarkivet.se/"
    places = ("sweden",)
    policy = Policy("allowed", "allowed", "unchecked", (), "It offers its data to programs without a key" + LISTED)
    order = 26
    birth_name = True
    interval = 2.0
    same_for_everyone = True
    records = ("birth", "baptism")
    years = (1600, 1920)
    API = "https://data.riksarkivet.se/api/records"
    SIZE = 100
    # Most Swedes were named after their father's first name until the late 1800s: Andersson, or Andersdotter.
    PATRONYMIC = re.compile(r"^(\w{2,}?)s?(?:son|dotter|dtr)$")

    @classmethod
    def _father(cls, surname: str) -> str:
        """The father's first name that a surname is made from, or nothing."""
        m = cls.PATRONYMIC.match(fold(surname))
        return m[1] if m else ""

    def _searches(self, given: str, surname: str, low: int, high: int, place: list[str]) -> list[Query]:
        first = given.split()[0]
        others = dict.fromkeys(x for x in (self._father(surname), fold(surname)) if x)
        return [Query(f"{fold(first)} {other}|{low}-{high}",
                      f"Births of {first}, child of {other.title()}, {low}–{high}",
                      {"text": f"{first} {other}", "given": first, "surname": surname, "from": low, "to": high,
                       "places": place}) for other in others]

    def plan(self, person: Known) -> list[Query]:
        born = person.birth_year
        if not born or not person.given or not person.surname or "sweden" not in abroad(person.places):
            return []
        return self._searches(person.given, person.surname, born - 1, born + 1, person.places)

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        if wanted.record not in self.records or not wanted.low or not wanted.high or wanted.high - wanted.low > 10 \
                or not wanted.given or not wanted.surname or "sweden" not in abroad([wanted.place, *person.places]):
            return []
        return self._searches(wanted.given, wanted.surname, wanted.low, wanted.high, [wanted.place, *person.places])

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        data = self.http.json(self.API, {"text": p["text"], "facet": "ObjectType:Register;Type:BirthRecord",
                                         "year_min": p["from"], "year_max": p["to"], "max": self.SIZE,
                                         **({"offset": self.SIZE * (query.page - 1)} if query.page > 1 else {})})
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise SourceError(f"{self.name} did not send usable data.")
        query.more = len(items) >= self.SIZE
        near = {fold(x) for place in p["places"] for x in place.split(",")}
        named_after = self._father(p["surname"])
        found = []
        for x in items:
            m = x.get("metadata") if isinstance(x, dict) else None
            if not isinstance(m, dict) or not x.get("id") or not same_given(fold(p["given"]), fold(
                    str(m.get("childsName") or "")).split(" ")[0]):
                continue
            surname, first = _turned(m.get("fathersName"))
            if not (surname and same_surname(fold(surname), fold(p["surname"]))) and not (
                    named_after and first and same_given(named_after, fold(first).split(" ")[0])):
                continue
            kept = {k: str(m[k]) for k in ("date", "childsName", "fathersName", "mothersName", "parish") if m.get(k)}
            found.append((fold(kept.get("parish", "")) in near, Lead(
                str(x["id"]), f"Birth of {kept['childsName']}, {kept.get('parish', 'parish not given')}, "
                              f"{kept.get('date', 'undated')}", f"https://data.riksarkivet.se/register/{x['id']}",
                f"Father: {full(first, surname)}", kept)))
        return [lead for _, lead in sorted(found, key=lambda x: not x[0])][:MOST]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        m = lead.data
        date = re.sub(r"(-(00|\?\?))+$", "", m.get("date", ""))
        place = ", ".join(x for x in (m.get("parish", ""), "Sweden") if x)
        father, mother = _turned(m.get("fathersName")), _turned(m.get("mothersName"))
        people = [("child", m["childsName"], "", "", f"Child: {m['childsName']}"),
                  *((role, first, last, sex, f"{role.title()}: {full(first, last)}") for role, (last, first), sex in (
                      ("father", father, "M"), ("mother", mother, "F")) if first or last)]
        lines = [f"Birth record, {date}, {place}", *(x[4] for x in people)]
        text = "\n".join(lines)
        return Found(lead.title, lead.url, text=text, reading={
            "transcription": text, "record_type": "birth", "record_date": date, "record_place": place,
            "people": [{"id": role, "given": first, "surname": last, "sex": sex, "quote": line,
                        **({"birth_date": date, "birth_place": place} if role == "child" else {})}
                       for role, first, last, sex, line in people],
            "relations": [{"a": role, "type": "parent_of", "b": "child", "quote": line}
                          for role, _, _, _, line in people if role != "child"]})

    def test(self) -> str:
        data = self.http.json(self.API, {"text": "Andersson", "max": 1,
                                         "facet": "ObjectType:Register;Type:BirthRecord"})
        if not isinstance(data, dict) or not data.get("totalHits"):
            raise SourceError(f"{self.name} did not send usable data.")
        return f"Connected. It has {data['totalHits']:,} births that name an Andersson."


def _turned(name: Any) -> tuple[str, str]:
    """The surname and first names of someone written as "Andersson, Anders"."""
    last, comma, first = str(name or "").partition(",")
    return (last.strip(), first.strip()) if comma else ("", last.strip())


class PapersPast(Connector):
    id = "papers-past"
    name = "Papers Past"
    about = "New Zealand newspapers from 1839, with family notices and obituaries."
    limits = "Used for people with a place in New Zealand"
    website = "https://paperspast.natlib.govt.nz/"
    places = ("new zealand",)
    policy = Policy("unchecked", "allowed", "unchecked", (), "Programs may search it through DigitalNZ" + LISTED)
    kind = "newspaper"
    order = 42
    interval = 4.0
    years = (1839, 1989)
    records = ("birth", "marriage", "death", "burial", "obituary")
    API = "https://api.digitalnz.org/records"

    def _query(self, form: str, low: int, high: int, names: list[Any], note: str) -> Query:
        return Query(f"{fold(form)}|{low}-{high}", f"“{form}”, {low}–{high} ({note})",
                     {"q": f'"{form}"', "from": low, "to": high, "names": names})

    def plan(self, person: Known) -> list[Query]:
        if "new zealand" not in abroad(person.places):
            return []
        spans = []
        if person.death_year and "obituary" not in person.ruled_out:
            spans.append((person.death_year, person.death_year + 1, "death"))
        if born := person.birth_year or person.birth_guess:
            wed = min(born + 40, person.death_year or born + 40)
            if wed >= born + 14 and "marriage" not in person.ruled_out:  # nor of someone who died a child
                spans.append((min(born + 18, wed), wed, "marriage years"))
        return [self._query(form, low, high, [], note) for low, high, note in spans
                if low <= self.years[1] and high >= self.years[0]
                for form in search_forms(person.given, person.surname)[:2]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        if wanted.record not in self.records or not wanted.low or not wanted.high or "new zealand" not in abroad(
                [wanted.place, *person.places]):
            return []
        return [self._query(form, wanted.low, wanted.high + 1, [[wanted.given, wanted.surname]],
                            "to settle a question") for form in search_forms(wanted.given, wanted.surname)[:2]]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        data = self.http.json(f"{self.API}.json", {
            "text": p["q"], "and[primary_collection]": "Papers Past", "and[year]": f"[{p['from']} TO {p['to']}]",
            "per_page": 10, "page": query.page, "fields": "id,title,landing_url"})
        found = (data.get("search") or {}).get("results") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError(f"{self.name} did not send usable data.")
        query.more = len(found) >= 10
        return [Lead(str(x["id"]), str(x.get("title") or "Notice")[:200], str(x["landing_url"]),
                     data={"names": p["names"]}) for x in found
                if str(x.get("id") or "").isdigit() and str(x.get("landing_url") or "").startswith(self.website)]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        data = self.http.json(f"{self.API}/{lead.external_id}.json", {"fields": "id,fulltext"})
        text = str((data.get("record") or {}).get("fulltext") or "") if isinstance(data, dict) else ""
        near = passages(text, person.names + [(g, s) for g, s in lead.data.get("names", [])])
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}") if near else None

    def test(self) -> str:
        found = self.search(Query("", "", {"q": '"family notices"', "from": 1900, "to": 1900, "names": []}))
        return f"Connected. Articles found by a sample search: {len(found)}."


class OldBailey(Connector):
    id = "old-bailey"
    name = "Old Bailey Proceedings"
    about = "Trials at London's criminal court from 1674 to 1913, which name the accused, victims and witnesses."
    limits = "Used for people with a place in London"
    website = "https://www.oldbaileyonline.org/"
    places = ("england",)
    policy = Policy("unchecked", "allowed", "allowed", (), "It offers a connection for programs, for non-commercial "
                    "use" + LISTED)
    holds = ("court",)
    kind = "newspaper"  # a printed account of what was said
    order = 64
    interval = 4.0
    years = (1674, 1913)
    API = "https://www.dhi.ac.uk/api/data/oldbailey_record"

    def plan(self, person: Known) -> list[Query]:
        span = _lived(person)
        london = any("london" in fold(x).split() for x in person.places if "england" in abroad([x]))
        if not span or not london:
            return []
        low, high = max(span[0] + 10, self.years[0]), min(span[1], self.years[1])
        return [Query(f"{fold(f)}|{low}-{high}", f"“{f}”, {low}–{high}", {"q": f'"{f}"', "from": low, "to": high})
                for f in search_forms(person.given, person.surname)[:1]] if low <= high else []

    def _hits(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = self.http.json(f"{self.API}{path}", params)
        hits = (data.get("hits") or {}).get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            raise SourceError(f"{self.name} did not send usable data.")
        return [x["_source"] for x in hits if isinstance(x, dict) and isinstance(x.get("_source"), dict)]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        found = self._hits("", {"text": p["q"], "year_gte": p["from"], "year_lte": p["to"],
                                **({"from": 10 * (query.page - 1)} if query.page > 1 else {})})
        query.more = len(found) >= 10
        return [Lead(x["idkey"], _plain(x.get("title"))[:200] or "Trial", f"{self.website}record/{x['idkey']}")
                for x in found if re.fullmatch(r"[a-z0-9-]+", str(x.get("idkey") or ""))]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        found = self._hits("_single", {"idkey": lead.external_id})
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</p>", "\n", str(found[0].get("text") or "")))) \
            if found else ""
        near = passages(text, person.names)
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}") if near else None

    def test(self) -> str:
        found = self._hits("", {"text": "burglary", "year_gte": 1800, "year_lte": 1800})
        return f"Connected. Trials found by a sample search: {len(found)}."


class Europeana(Connector):
    id = "europeana"
    name = "Europeana"
    about = "Items of thousands of European libraries, archives and museums. The agent finds them and you open them."
    limits = "Used for people with a place in Europe. The key is free"
    website = "https://www.europeana.eu/"
    places = ("ireland", "england", "wales", "scotland", "italy", "germany", "austria", "poland", "norway", "sweden",
              "denmark", "finland", "netherlands", "belgium", "france", "spain", "portugal")
    holds = ("catalog",)
    kind = "clue"
    order = 65
    interval = 3.0
    cost = "free"
    policy = Policy("allowed", "allowed", "unchecked", (), "Its descriptions are free of copyright" + LISTED)
    credentials = (Credential("api_key", "API key (free)", "https://apis.europeana.eu/"),)
    API = "https://api.europeana.eu/record/v2/search.json"

    def plan(self, person: Known) -> list[Query]:
        if not set(self.places) & set(abroad(person.places)):
            return []
        return [Query(fold(f), f"“{f}”", {"q": f'"{f}"', "surname": person.surname})
                for f in search_forms(person.given, person.surname)[:1]]

    def search(self, query: Query) -> list[Lead]:
        data = self.http.json(self.API, {"query": query.params["q"], "rows": 20, "start": 20 * (query.page - 1) + 1},
                              {"X-Api-Key": self.secrets.get("api_key", "")})
        found = data.get("items") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError(f"{self.name} did not send usable data.")
        query.more = len(found) >= 20
        leads = []
        for x in found:
            title = _plain("; ".join(str(t) for t in _many(x.get("title"))[:2]))
            said = _plain(" ".join(str(t) for t in _many(x.get("dcDescription"))))
            if re.fullmatch(r"/[\w/.-]+", str(x.get("id") or "")) and fold(query.params["surname"]) in fold(
                    f"{title} {said}"):
                leads.append(Lead(x["id"], title[:200] or "Untitled item", f"{self.website}item{x['id']}", said[:300]))
        return leads[:8]

    def test(self) -> str:
        self.search(Query("", "", {"q": "letter", "surname": "letter"}))
        return "Connected. The key works."


NATIONS = (SwedishBirths, PapersPast, OldBailey, Europeana)
__all__ = ["NATIONS", "Europeana", "OldBailey", "PapersPast", "SwedishBirths"]

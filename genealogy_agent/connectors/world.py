"""More open sources for programs: Dutch and Belgian records, Australian newspapers, and catalogs of many archives."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from ..artifacts import WHOLE_PAGE, passages
from ..court import Wanted
from ..names import fold, full, same_name, search_forms, split_full
from ..places import states
from ..tree import Known
from .base import Attached, Connector, Credential, Found, Lead, Query, SourceError
from .files import address, gather, manifest_images
from .pages import Robots, open_page, public

_COUNTRIES = {
    "netherlands": ("netherlands", "the netherlands", "holland", "nederland"),
    "belgium": ("belgium", "belgie", "belgique", "flanders"),
    "australia": ("australia", "new south wales", "queensland", "tasmania", "south australia", "western australia"),
    "england": ("england", "united kingdom", "uk", "great britain"),
    "wales": ("wales",), "scotland": ("scotland",),
    "ireland": ("ireland", "northern ireland", "eire"),
    "canada": ("canada", "ontario", "quebec", "nova scotia", "new brunswick", "manitoba", "saskatchewan", "alberta",
               "british columbia", "prince edward island", "newfoundland"),
    "italy": ("italy", "italia", "sicily"),
    "germany": ("germany", "deutschland", "prussia", "bavaria"), "austria": ("austria", "osterreich"),
    "poland": ("poland", "polska"), "norway": ("norway", "norge")}


def countries(places: list[str]) -> list[str]:
    """Countries named at the end of some places, in order. "New Holland, Pennsylvania" is not in Holland."""
    found = []
    for place in places:
        last = fold(place.split(",")[-1])
        for country, forms in _COUNTRIES.items():
            if last in forms and country not in found:
                found.append(country)
    return found


def _lived(person: Known) -> tuple[int, int] | None:
    born = person.birth_year or person.birth_guess
    if not born:
        return (person.death_year - 1, person.death_year + 1) if person.death_year else None
    slack = 2 if person.birth_year else 15
    return born - slack, (person.death_year or born + 90) + 1


def _many(value: Any) -> list[Any]:
    """The API gives one item as itself and several as a list."""
    return value if isinstance(value, list) else [] if value is None else [value]


def _public(person: Known) -> bool:
    """Whether any Dutch record of theirs is open: births after 100 years, marriages after 75 and deaths after 50."""
    now, born = datetime.now(UTC).year, person.birth_year or person.birth_guess
    if born is None or born <= now - 75 - 18:
        return True
    return person.living != "yes" and (person.death_year is None or person.death_year <= now - 50)


class OpenArchives(Connector):
    id = "open-archives"
    name = "Open Archives"
    about = "Birth, marriage and death records of Dutch and Belgian archives, which name both parents."
    limits = "Used for people with a place in the Netherlands or Belgium"
    website = "https://www.openarchieven.nl/"
    places = ("netherlands", "belgium")
    order = 25
    birth_name = True
    interval = 2.0
    same_for_everyone = True
    records = ("birth", "baptism", "marriage", "death", "burial")
    API = "https://api.openarch.nl/1.1/records/"
    # Roles that have parents in a record, by the roles their parents carry. In Dutch and in English.
    CHILD = {"kind", "dopeling", "overledene", "begravene", "child", "baptized", "baptised", "deceased", "buried"}
    GROOM, BRIDE = {"bruidegom", "groom"}, {"bruid", "bride"}
    PARENTS = {
        "child": ({"vader", "father", "vader van de overledene", "father of the deceased"},
                  {"moeder", "mother", "moeder van de overledene", "mother of the deceased"}),
        "groom": ({"vader van de bruidegom", "father of the groom"},
                  {"moeder van de bruidegom", "mother of the groom"}),
        "bride": ({"vader van de bruid", "father of the bride"}, {"moeder van de bruid", "mother of the bride"})}
    EVENTS = {"geboorte": "birth", "birth": "birth", "doop": "baptism", "baptism": "baptism", "huwelijk": "marriage",
              "marriage": "marriage", "trouwen": "marriage", "overlijden": "death", "death": "death",
              "begraven": "burial", "begrafenis": "burial", "burial": "burial"}

    def plan(self, person: Known) -> list[Query]:
        span = _lived(person)
        if not (person.given and person.surname and span and _public(person)) or not {"netherlands", "belgium"} & set(
                countries(person.places)):
            return []
        name = f"{person.given.split()[0]} {person.surname}"
        return [Query(f"{fold(name)}|{span[0]}-{span[1]}", f"“{name}”, {span[0]}–{span[1]}",
                      {"name": f"{name} {span[0]}-{span[1]}", "given": person.given, "surname": person.surname,
                       "born": person.birth_year, "died": person.death_year})]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        if wanted.record not in self.records or not wanted.low or not wanted.high or not {
                "netherlands", "belgium"} & set(countries([wanted.place, *person.places])):
            return []
        name = f"{wanted.given.split()[0]} {wanted.surname}"
        return [Query(f"{fold(name)}|{wanted.low}-{wanted.high}|{wanted.record}",
                      f"{wanted.record.capitalize()} of “{name}”, {wanted.low}–{wanted.high}",
                      {"name": f"{name} {wanted.low}-{wanted.high}", "given": wanted.given, "surname": wanted.surname,
                       "record": wanted.record})]

    def search(self, query: Query) -> list[Lead]:
        data = self.http.json(f"{self.API}search.json", {"name": query.params["name"], "lang": "en",
                                                         "number_show": 50, "start": 50 * (query.page - 1)})
        answer = data.get("response") if isinstance(data, dict) else None
        if not isinstance(answer, dict) or not isinstance(answer.get("docs", []), list):
            raise SourceError(f"{self.name} did not send usable data.")
        query.more = len(answer.get("docs", [])) >= 50
        born, died = query.params.get("born"), query.params.get("died")
        leads: dict[str, tuple[int, Lead]] = {}
        for d in answer.get("docs", []):
            role, archive, number = _role(d.get("relationtype")), d.get("archive_code"), d.get("identifier")
            if not archive or not number or role not in self.CHILD | self.GROOM | self.BRIDE or not same_name(
                    split_full(str(d.get("personname") or "")), (query.params["given"], query.params["surname"])):
                continue
            year = (d.get("eventdate") or {}).get("year") if isinstance(d.get("eventdate"), dict) else ""
            place = ", ".join(str(p) for p in _many(d.get("eventplace")))
            what = self.EVENTS.get(fold(str(d.get("eventtype") or "")), "record")
            if query.params.get("record") not in (None, what):
                continue
            known = {"birth": born, "baptism": born, "death": died, "burial": died}.get(what)
            made = str(year or "")
            apart = abs(int(made) - known) if known and made.isdigit() else None
            if apart is not None and apart > 5:  # a namesake: born or died in another year
                continue
            leads.setdefault(f"{archive}:{number}", (3 if apart is None else min(apart, 4), Lead(
                f"{archive}:{number}", f"{what.capitalize()} of {d['personname']}, {place} {year or ''}".strip(" ,"),
                f"{self.website}{archive}:{number}", data={"archive": archive, "number": number})))
        return [lead for _, lead in sorted(leads.values(), key=lambda x: x[0])][:10]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        data = self.http.json(f"{self.API}show.json", {
            "archive": lead.data["archive"], "identifier": lead.data["number"], "lang": "en"})
        persons = [p for p in _many(data.get("Person") if isinstance(data, dict) else None) if isinstance(p, dict)]
        if not persons:
            raise SourceError("The record could not be read.", permanent=True)
        event = next((e for e in _many(data.get("Event")) if isinstance(e, dict)), {})
        kind = self.EVENTS.get(_role(event.get("EventType")), "other")
        date = _date(event.get("EventDate"))
        place = _place(event.get("EventPlace")) or _place((data.get("Source") or {}).get("SourcePlace"))
        roles = {r.get("PersonKeyRef"): _role(r.get("RelationType"))
                 for r in _many(data.get("RelationEP")) if isinstance(r, dict)}
        lines = [f"{kind.capitalize()} record, {date}, {place}"]
        people = []
        by_role: dict[str, Any] = {}
        for p in persons:
            n = next((x for x in _many(p.get("PersonName")) if isinstance(x, dict)), {})
            given = " ".join(str(n.get(k) or "") for k in ("PersonNameFirstName", "PersonNamePatronym")).strip()
            surname = " ".join(str(n.get(k) or "") for k in ("PersonNamePrefixLastName", "PersonNameLastName")).strip()
            if not (given or surname):
                continue
            pid, role = str(p.get("@pid")), roles.get(p.get("@pid"), "")
            age = p.get("Age")
            age = str((age.get("PersonAgeLiteral") if isinstance(age, dict) else age) or "")
            subject = role in self.CHILD | self.GROOM | self.BRIDE
            born = _date(p.get("BirthDate")) or (date if kind == "birth" and role in self.CHILD else "")
            born_at = _place(p.get("BirthPlace")) or (place if kind == "birth" and role in self.CHILD else "")
            died = kind == "death" and role in self.CHILD
            line = f"{role.capitalize() or 'Named'}: {full(given, surname)}" + "".join(
                f", {label} {value}" for label, value in (("age", age), ("born", born), ("at", born_at)) if value)
            sex = {"man": "M", "male": "M", "m": "M", "vrouw": "F", "female": "F", "v": "F", "f": "F"}.get(
                fold(str(p.get("Gender") or "")), "")
            if any(role in fathers for fathers, _ in self.PARENTS.values()) or role in self.GROOM:
                sex = "M"
            elif any(role in mothers for _, mothers in self.PARENTS.values()) or role in self.BRIDE:
                sex = "F"
            lines.append(line)
            by_role.setdefault(role, []).append((pid, line))
            people.append({"id": pid, "given": given, "surname": surname, "sex": sex, "age": age, "birth_date": born,
                           "birth_place": born_at, "death_date": date if died else "",
                           "death_place": place if died else "", "residence": place if subject else "", "quote": line})
        relations = []
        for own, group in ((self.CHILD, "child"), (self.GROOM, "groom"), (self.BRIDE, "bride")):
            children = [x for r in own for x in by_role.get(r, [])]
            if len(children) != 1:  # with two children on one page the roles do not say whose parents these are
                continue
            for parents in self.PARENTS[group]:
                for pid, line in [x for r in parents for x in by_role.get(r, [])]:
                    relations.append({"a": pid, "type": "parent_of", "b": children[0][0], "quote": line})
        text = "\n".join(lines)
        return Found(lead.title, lead.url, text=text, reading={
            "transcription": text, "record_type": kind, "record_date": date, "record_place": place,
            "people": people, "relations": relations})

    def test(self) -> str:
        found = self.http.json(f"{self.API}search.json", {"name": "Jansen", "number_show": 1})
        if not isinstance(found, dict) or not (found.get("response") or {}).get("number_found"):
            raise SourceError(f"{self.name} did not send usable data.")
        return f"Connected. It has {found['response']['number_found']:,} records of the name Jansen."


def _role(value: Any) -> str:
    return fold(re.sub(r"^other:", "", str(value or ""), flags=re.I))


def _date(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    year, month, day = (str(value.get(k) or "").strip() for k in ("Year", "Month", "Day"))
    if not re.fullmatch(r"\d{4}", year):
        return ""
    if not month.isdigit() or not int(month):
        return year
    return f"{year}-{int(month):02d}" + (f"-{int(day):02d}" if day.isdigit() and int(day) else "")


def _place(value: Any) -> str:
    name = str((value.get("Place") if isinstance(value, dict) else value) or "").strip()
    return "" if name in ("-", "None") else name


class Trove(Connector):
    id = "trove"
    name = "Trove newspapers"
    about = "Australian newspapers from 1803, with family notices and obituaries."
    limits = "Used for people with a place in Australia. The key is free for private use"
    website = "https://trove.nla.gov.au/"
    places = ("australia",)
    kind = "newspaper"
    order = 42
    interval = 2.0
    cost = "free"
    records = ("birth", "marriage", "death", "burial", "obituary")
    credentials = (Credential("api_key", "API key (free)",
                              "https://trove.nla.gov.au/about/create-something/using-api"),)
    API = "https://api.trove.nla.gov.au/v3/"

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        return self.http.json(self.API + path, {**params, "encoding": "json"},
                              {"X-API-KEY": self.secrets.get("api_key", "")})

    def _query(self, form: str, low: int, high: int, names: list[Any], note: str) -> Query:
        return Query(f"{fold(form)}|{low}-{high}", f"“{form}”, {low}–{high} ({note})",
                     {"q": f'"{form}"', "from": low, "to": high, "names": names})

    def plan(self, person: Known) -> list[Query]:
        if "australia" not in countries(person.places):
            return []
        spans = []
        if person.death_year and "obituary" not in person.ruled_out:
            spans.append((person.death_year, person.death_year + 1, "death"))
        if born := person.birth_year or person.birth_guess:
            wed = min(born + 40, person.death_year or born + 40)
            if wed >= born + 14 and "marriage" not in person.ruled_out:  # nor of someone who died a child
                spans.append((min(born + 18, wed), wed, "marriage years"))
        return [self._query(form, low, high, [], note) for low, high, note in spans
                for form in search_forms(person.given, person.surname)[:2]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        if wanted.record not in self.records or not wanted.low or not wanted.high or "australia" not in countries(
                [wanted.place, *person.places]):
            return []
        return [self._query(form, wanted.low, wanted.high + 1, [[wanted.given, wanted.surname]],
                            "to settle a question") for form in search_forms(wanted.given, wanted.surname)[:2]]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        data = self._get("result", {"category": "newspaper", "n": 10, "sortby": "relevance", "q":
                                    f"({p['q']}) date:[{p['from']}-01-01T00:00:00Z TO {p['to']}-12-31T23:59:59Z]"})
        try:
            found = next(c for c in data["category"] if c.get("code") == "newspaper")["records"].get("article", [])
        except (KeyError, TypeError, StopIteration) as exc:
            raise SourceError(f"{self.name} did not send usable data.") from exc
        leads = []
        for x in found:
            if str(x.get("id") or "").isdigit():
                paper = (x.get("title") or {}).get("title", "") if isinstance(x.get("title"), dict) else ""
                leads.append(Lead(str(x["id"]), f"{x.get('heading') or 'Notice'}, {paper}, {x.get('date', '')}"[:200],
                                  f"https://nla.gov.au/nla.news-article{x['id']}", data={"names": p["names"]}))
        return leads

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        data = self._get(f"newspaper/{lead.external_id}", {"include": "articletext"})
        raw = str(data.get("articleText") or "") if isinstance(data, dict) else ""
        text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"</(p|span)>", "\n", raw)))
        near = passages(text, person.names + [(g, s) for g, s in lead.data.get("names", [])])
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}") if near else None

    def test(self) -> str:
        self.search(Query("", "", {"q": '"family notices"', "from": 1900, "to": 1900, "names": []}))
        return "Connected. The key works."


class UkArchives(Connector):
    id = "uk-archives"
    name = "UK National Archives"
    about = "The Discovery catalog: wills, military service and records of 2,500 archives. The agent finds items."
    limits = "Used for people with a place in the UK or Ireland. Most items are paid downloads or a visit"
    website = "https://discovery.nationalarchives.gov.uk/"
    places = ("england", "wales", "scotland", "ireland")
    holds = ("probate", "military", "immigration", "naturalization", "divorce", "court")
    order = 46
    interval = 3.0

    def plan(self, person: Known) -> list[Query]:
        span = _lived(person)
        if not span or not {"england", "wales", "scotland", "ireland"} & set(countries(person.places)):
            return []
        return [Query(f"{fold(f)}|{span[0]}-{span[1]}", f"“{f}”, {span[0]}–{span[1]}",
                      {"q": f'"{f}"', "from": span[0], "to": span[1], "surname": person.surname})
                for f in search_forms(person.given, person.surname)[:1]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        words = {"probate": "(will OR probate OR administration)", "military": "(service OR regiment OR pension)",
                 "immigration": "(naturalisation OR passenger)", "naturalization": "naturalisation",
                 "divorce": "divorce"}.get(wanted.record)
        if not words or not wanted.low or not wanted.high or not {"england", "wales", "scotland", "ireland"} & set(
                countries([wanted.place, *person.places])):
            return []
        return [Query(f"{fold(f)}|{wanted.low}-{wanted.high}|{wanted.record}",
                      f"“{f}”, {wanted.record} {wanted.low}–{wanted.high} (to settle a question)",
                      {"q": f'"{f}" AND {words}', "from": wanted.low, "to": wanted.high, "surname": wanted.surname})
                for f in search_forms(wanted.given, wanted.surname)[:1]]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        data = self.http.json(f"{self.website}API/search/records", {
            "sps.searchQuery": p["q"], "sps.dateFrom": f"{p['from']}-01-01", "sps.dateTo": f"{p['to']}-12-31",
            "sps.resultsPageSize": 15})
        found = data.get("records") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError(f"{self.name} did not send usable data.")
        leads = []
        for x in found:
            text = _plain(f"{x.get('title') or ''} {x.get('description') or ''}")
            if x.get("id") and fold(p["surname"]) in fold(text):
                where = ", ".join(str(h) for h in _many(x.get("heldBy"))[:1])
                leads.append(Lead(str(x["id"]), f"{text[:150]} ({x.get('coveringDates') or 'undated'})",
                                  f"{self.website}details/r/{x['id']}", where))
        return leads[:8]

    def test(self) -> str:
        found = self.http.json(f"{self.website}API/search/records", {"sps.searchQuery": "will",
                                                                     "sps.resultsPageSize": 1})
        if not isinstance(found, dict) or "records" not in found:
            raise SourceError(f"{self.name} did not send usable data.")
        return "Connected."


def _said(value: Any) -> str:
    """What a field of the catalog says, whether it is words, a list, or an object with a name."""
    if isinstance(value, dict):
        value = next((value[k] for k in ("displayDate", "name", "title", "@id") if value.get(k)), "")
    if isinstance(value, list):
        return "; ".join(dict.fromkeys(x for x in map(_said, value) if x))
    return _plain(value)


def _plain(value: Any) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())


class PublicLibrary(Connector):
    id = "dpla"
    name = "Digital Public Library of America"
    about = ("Family Bibles, funeral programs and yearbooks from US libraries. The agent copies what the library says "
             "of an item and downloads its scans where the library lets programs do so.")
    limits = "The key is free and arrives by email"
    website = "https://dp.la/"
    places = ("united states",)
    holds = ("bible", "obituary", "yearbook")
    kind = "clue"
    order = 55
    interval = 3.0
    cost = "free"
    same_for_everyone = True
    credentials = (Credential("api_key", "API key (free)", "https://pro.dp.la/developers/policies"),)
    API = "https://api.dp.la/v2/items"
    # Books and histories are what an author says. A scan of anything else is the thing itself.
    WRITTEN_LATER = re.compile(r"\b(books?|genealog\w*|histor(y|ies)|biograph\w*|yearbooks?)\b", re.I)

    def __init__(self, transport: Any = None) -> None:
        super().__init__(transport)
        self.robots = Robots(self.http)
        self.barred: Callable[[str], bool] = lambda url: False  # set by the registry, as for web search

    def plan(self, person: Known) -> list[Query]:
        abroad = countries(person.places) and not states(person.places)
        return [] if abroad else [Query(fold(f), f"“{f}”", {"q": f'"{f}"', "surname": person.surname})
                                  for f in search_forms(person.given, person.surname)[:2]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        words = {"obituary": "(obituary OR funeral)", "bible": "bible", "burial": "(cemetery OR funeral)",
                 "military": "(military OR pension)", "probate": "(will OR estate)"}.get(wanted.record)
        places = [wanted.place, *person.places]
        if not words or (countries(places) and not states(places)):
            return []
        return [Query(f"{fold(f)}|{wanted.record}", f"“{f}”, {wanted.record} (to settle a question)",
                      {"q": f'"{f}" AND {words}', "surname": wanted.surname})
                for f in search_forms(wanted.given, wanted.surname)[:1]]

    def search(self, query: Query) -> list[Lead]:
        data = self.http.json(self.API, {
            "q": query.params["q"], "page_size": 20, "api_key": self.secrets.get("api_key", ""),
            **({"page": query.page} if query.page > 1 else {})})
        found = data.get("docs") if isinstance(data, dict) else None
        if not isinstance(found, list):
            raise SourceError(f"{self.name} did not send usable data.")
        query.more = len(found) >= 20
        leads = []
        for x in found:
            about = x.get("sourceResource") or {}
            title = "; ".join(str(t) for t in _many(about.get("title")))
            text = f"{title} {' '.join(str(t) for t in _many(about.get('description')))}"
            url = str(x.get("isShownAt") or "")
            if x.get("id") and url.startswith("http") and fold(query.params["surname"]) in fold(text):
                leads.append(Lead(str(x["id"]), title[:200] or "Untitled item", url, _plain(text)[:300]))
        return leads[:8]

    def item(self, url: str) -> Lead | None:
        parts = urlsplit(url)
        m = re.match(r"/item/([0-9a-f]{32})/?$", parts.path)
        return Lead(m[1], "", url) if m and (parts.hostname or "").removeprefix("www.") == "dp.la" else None

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        found = self._copy(lead, person)
        return found if found.file or found.kind != "bare" else None

    def save(self, lead: Lead, person: Known | None) -> Found:
        found = self._copy(lead, person)
        found.kind = "" if found.kind == "bare" else found.kind
        return found

    def _copy(self, lead: Lead, person: Known | None) -> Found:
        """An item's scans with the library's description beside them, or the description alone.

        The kind is "bare" when all there is is a title, which is no more than the link says.
        """
        data = self.http.json(f"{self.API}/{lead.external_id}", {"api_key": self.secrets.get("api_key", "")})
        docs = data.get("docs") if isinstance(data, dict) else None
        if not isinstance(docs, list):
            raise SourceError(f"{self.name} did not send usable data.")
        if not docs or not isinstance(docs[0], dict):
            raise SourceError(f"{self.name} no longer has this item.", permanent=True)
        x = docs[0]
        about = x.get("sourceResource")
        about = about if isinstance(about, dict) else {}
        title = lead.title or _said(about.get("title"))[:200] or "Untitled item"
        url = address(x.get("isShownAt")) or lead.url
        rows = [(label, _said(value)) for label, value in (
            ("Title", about.get("title")), ("Description", about.get("description")), ("Date", about.get("date")),
            ("Made by", about.get("creator")), ("Subjects", about.get("subject")), ("Places", about.get("spatial")),
            ("Kind", about.get("format") or about.get("type")), ("Collection", about.get("collection")),
            ("Held by", x.get("dataProvider")), ("Rights", about.get("rights") or x.get("rights")))]
        words = "\n".join([*(f"{label}: {value[:8000]}" for label, value in rows if value), f"Address: {url}",
                           f"Found in the {self.name}: {self.website}item/{lead.external_id}"])
        file, note, near = b"", "", ""
        try:
            file = self._scans(x)
        except SourceError as exc:
            note = f"The scan was not saved. {exc}"
            file, near = self._shown(url, person)
        if file:
            kind = "clue" if any(self.WRITTEN_LATER.search(v) for k, v in rows if k in ("Title", "Kind")) else "record"
            return Found(title, url, file=file, kind=kind, attached=[
                Attached("The library's description", words.encode(), url)])
        bare = not near and not any(v for k, v in rows if k == "Description")
        return Found(title, url, text=words + (f"\n\nFrom the library's page:\n{near}" if near else ""), note=note,
                     kind="bare" if bare else "")

    def _scans(self, x: dict[str, Any]) -> bytes:
        urls = [address(m) for m in _many(x.get("mediaMaster"))]
        manifest = address(x.get("iiifManifest"))
        if not any(urls) and manifest:
            try:
                urls = manifest_images(json.loads(self._get(manifest)))
            except ValueError as exc:
                raise SourceError("The library's list of its scans could not be read.", permanent=True) from exc
            self.rest()
        return gather([u for u in urls if u], self._get, self.rest)

    def _shown(self, url: str, person: Known | None) -> tuple[bytes, str]:
        """The item's own page at the library: the file itself if it is one, or the part that names the person."""
        try:
            page = open_page(self.http, url, self._allowed)
        except SourceError:
            return b"", ""
        if page.mime == "application/pdf" or page.mime.startswith("image/"):
            return page.body, ""
        return b"", passages(page.text, person.names, whole=WHOLE_PAGE) if person else ""

    def _get(self, url: str) -> bytes:
        return open_page(self.http, url, self._allowed).body

    def _allowed(self, url: str) -> None:
        """The libraries' own sites have rules of their own, so the same limits hold as for any web page."""
        if self.barred(url):
            raise SourceError(f"{urlsplit(url).hostname} does not let programs open its pages.", permanent=True)
        public(url)
        self.robots.check(url)

    def test(self) -> str:
        self.search(Query("", "", {"q": "bible", "surname": "bible"}))
        return "Connected. The key works."


class Wikidata(Connector):
    id = "wikidata"
    name = "Wikidata"
    about = "Open facts on people who are written about somewhere, with links to their parents. Clues, never proof."
    website = "https://www.wikidata.org/"
    holds = ("family tree",)
    kind = "clue"
    order = 52
    interval = 3.0
    same_for_everyone = True
    API = "https://www.wikidata.org/w/api.php"
    FATHER, MOTHER, BORN, DIED, SEX = "P22", "P25", "P569", "P570", "P21"

    def _items(self, ids: list[str]) -> dict[str, Any]:
        data = self.http.json(self.API, {"action": "wbgetentities", "ids": "|".join(ids), "format": "json",
                                         "props": "labels|claims", "languages": "en|mul"})
        found = data.get("entities") if isinstance(data, dict) else None
        if not isinstance(found, dict):
            raise SourceError(f"{self.name} did not send usable data.")
        return found

    def plan(self, person: Known) -> list[Query]:
        year = person.birth_year
        if not year or not person.given or not person.surname:
            return []
        name = f"{person.given.split()[0]} {person.surname}"
        return [Query(f"{fold(name)}|{year}", f"{name}, born about {year}", {"name": name, "year": year})]

    def search(self, query: Query) -> list[Lead]:
        name, year = query.params["name"], query.params["year"]
        data = self.http.json(self.API, {"action": "query", "list": "search", "format": "json", "srlimit": 20,
                                         "srsearch": f"{name} haswbstatement:P31=Q5"})
        try:
            ids = [x["title"] for x in data["query"]["search"] if re.fullmatch(r"Q\d+", x["title"])]
        except (KeyError, TypeError) as exc:
            raise SourceError(f"{self.name} did not send usable data.") from exc
        leads = []
        for number, item in (self._items(ids) if ids else {}).items():
            born = _claim_date(item, self.BORN)
            if not born or abs(int(born[:4]) - year) > 3 or not (
                    _claim_item(item, self.FATHER) or _claim_item(item, self.MOTHER)) or not same_name(
                    split_full(_label(item)), split_full(name)):
                continue
            leads.append(Lead(number, f"{_label(item)} ({number})", f"{self.website}wiki/{number}", f"born {born}"))
        return leads[:3]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        item = self._items([lead.external_id]).get(lead.external_id) or {}
        wanted = {role: _claim_item(item, p) for role, p in (("Father", self.FATHER), ("Mother", self.MOTHER))}
        ids = [x for x in wanted.values() if x]
        named = self._items(ids) if ids else {}
        people, relations, lines = [], [], []
        for label, key, found in (("Person", "child", item), *((r, r.lower(), named.get(i, {}))
                                                              for r, i in wanted.items())):
            if not _label(found):
                continue
            given, surname = split_full(_label(found))
            born, died = _claim_date(found, self.BORN), _claim_date(found, self.DIED)
            line = f"{label}: {_label(found)}" + (f", born {born}" if born else "") + (f", died {died}" if died else "")
            lines.append(line)
            sex = {"Q6581097": "M", "Q6581072": "F"}.get(_claim_item(found, self.SEX), "")
            people.append({"id": key, "given": given, "surname": surname, "birth_date": born, "death_date": died,
                           "sex": {"father": "M", "mother": "F"}.get(key, sex), "quote": line})
            if key != "child":
                relations.append({"a": key, "type": "parent_of", "b": "child", "quote": line})
        if not relations or people[0]["id"] != "child":
            return None
        text = f"Wikidata item {lead.external_id}\n" + "\n".join(lines)
        return Found(f"Wikidata: {lead.title}", lead.url, text=text, reading={
            "transcription": text, "record_type": "family tree", "people": people, "relations": relations})

    def test(self) -> str:
        if not _label(self._items(["Q9696"]).get("Q9696", {})):
            raise SourceError(f"{self.name} did not send usable data.")
        return "Connected. A sample item was found."


def _label(item: dict[str, Any]) -> str:
    names = item.get("labels") or {}
    return str(next((names[k]["value"] for k in ("en", "mul") if k in names), "")) if isinstance(names, dict) else ""


def _claim(item: dict[str, Any], prop: str) -> Any:
    claims = (item.get("claims") or {}).get(prop, []) if isinstance(item.get("claims"), dict) else []
    ranked = sorted((c for c in claims if c.get("rank") != "deprecated"), key=lambda c: c.get("rank") != "preferred")
    for c in ranked:
        value = (c.get("mainsnak", {}).get("datavalue") or {}).get("value")
        if isinstance(value, dict):
            return value
    return {}


def _claim_item(item: dict[str, Any], prop: str) -> str:
    return str(_claim(item, prop).get("id") or "")


def _claim_date(item: dict[str, Any], prop: str) -> str:
    value = _claim(item, prop)
    m = re.match(r"\+(\d{4})-(\d\d)-(\d\d)", str(value.get("time") or ""))
    precision = value.get("precision", 0)
    if not m or precision < 9:  # a decade or a century is no year
        return ""
    return m[1] + (f"-{m[2]}" if precision >= 10 else "") + (f"-{m[3]}" if precision >= 11 else "")

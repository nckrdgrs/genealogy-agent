"""Sources that welcome programs, so the agent searches them by itself."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from ..artifacts import MAX_TEXT, ArtifactError, passages, sniff
from ..court import Wanted
from ..names import fold, full, search_forms
from ..places import states
from ..tree import Known
from .base import Attached, Connector, Credential, Found, Lead, Query, SourceError

_PAGE = re.compile(r"/(?:resource|item)/(\w+)/(\d{4}-\d\d-\d\d)/ed-(\d+)/?$")
_OLD_PAGE = re.compile(r"/lccn/(\w+)/(\d{4}-\d\d-\d\d)/ed-(\d+)(?:/seq-(\d+))?(?:[/.]|$)")  # before the site moved
SCAN_BYTES = 40 * 1024 * 1024


def _first(value: Any) -> str:
    while isinstance(value, list):
        value = value[0] if value else ""
    return str(value or "").strip()


class Newspapers(Connector):
    id = "loc-newspapers"
    name = "Library of Congress newspapers"
    about = ("US newspaper pages through 1963. Obituaries and wedding notices often name parents. The agent copies the "
             "text and downloads the scan of the page.")
    limits = "20 searches a minute"
    website = "https://www.loc.gov/collections/chronicling-america/"
    kind = "newspaper"
    order = 40
    interval = 4.0
    pause = 3.0
    records = ("marriage", "divorce", "death", "burial", "obituary")
    american = True
    LAST_YEAR = 1963
    years = (1756, LAST_YEAR)

    def plan(self, person: Known) -> list[Query]:
        forms = search_forms(person.given, person.surname)
        if not forms:
            return []
        birth = person.birth_year or person.birth_guess
        spans: list[tuple[str, int, int]] = []
        if person.death_year and "obituary" not in person.ruled_out:
            spans.append(("death", person.death_year, person.death_year + 1))
        if birth:
            wed = min(birth + 40, person.death_year or birth + 40)
            if wed >= birth + 14 and "marriage" not in person.ruled_out:  # nor of someone who died a child
                spans.append(("marriage years", min(birth + 18, wed), wed))
            spans.append(("lifetime", birth, person.death_year or birth + 90))
        where: list[str] = states(person.places)[:2] or [""]
        result = []
        for label, low, high in spans:
            high = min(high, self.LAST_YEAR)
            if low > high:
                continue
            for form in forms[:2]:
                for state in where:
                    result.append(Query(
                        f"{fold(form)}|{low}-{high}|{state}",
                        f"“{form}”, {low}–{high}{', ' + state.title() if state else ''} ({label})",
                        {"q": form, "from": low, "to": high, "state": state}))
        # A parent's obituary often lists the children, so follow up clues about who the parents were.
        for given, surname, died in person.hints:
            if died and died <= self.LAST_YEAR:
                for form in search_forms(given, surname)[:2]:
                    result.append(Query(f"{fold(form)}|{died}-{died + 1}|", f"“{form}”, {died}–{died + 1} "
                                        "(obituary of a possible parent)",
                                        {"q": form, "from": died, "to": min(died + 1, self.LAST_YEAR), "state": "",
                                         "names": [[given, surname]]}))
        return result

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        if wanted.record not in self.records or not wanted.low or not wanted.high or wanted.low > self.LAST_YEAR:
            return []
        low, high = wanted.low, min(wanted.high + 1, self.LAST_YEAR)  # notices can appear the year after
        state = (states([wanted.place]) or states(person.places) or [""])[0]
        return [Query(f"{fold(form)}|{low}-{high}|{state}",
                      f"“{form}”, {low}–{high}{', ' + state.title() if state else ''} (to settle a question)",
                      {"q": form, "from": low, "to": high, "state": state, "names": [[wanted.given, wanted.surname]]})
                for form in search_forms(wanted.given, wanted.surname)[:2]]

    def search(self, query: Query) -> list[Lead]:
        p = query.params
        params = {"fo": "json", "dl": "page", "searchType": "advanced", "qs": p["q"], "ops": "PHRASE", "c": 10,
                  "start_date": f"{p['from']}-01-01", "end_date": f"{p['to']}-12-31", "at": "results,pagination"}
        if p["state"]:
            params["location_state"] = p["state"]
        if query.page > 1:
            params["sp"] = query.page
        data = self.http.json(self.website, params)
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise SourceError(f"{self.name} did not send usable data. It may be down.")
        query.more = len(results) >= 10
        leads = []
        for item in results:
            url = _first(item.get("id")) or _first(item.get("url"))
            if not url.startswith(("http://www.loc.gov/", "https://www.loc.gov/")):
                continue
            paper = _first(item.get("partof_title")) or _first(item.get("title")) or "Newspaper"
            date = _first(item.get("date"))
            leads.append(Lead(url.split("&q=")[0].split("?q=")[0], f"{paper}, {date}".strip(", "),
                              url.replace("http://", "https://"), date,
                              {"names": p["names"]} if p.get("names") else {}))
        return leads

    def item(self, url: str) -> Lead | None:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.")
        if host == "loc.gov" and (m := _PAGE.search(parts.path)):
            sheet = (parse_qs(parts.query).get("sp") or ["1"])[0]
        elif host == "chroniclingamerica.loc.gov" and (m := _OLD_PAGE.match(parts.path)):
            sheet = m[4] or "1"
        else:
            return None
        sheet = str(int(sheet)) if re.fullmatch(r"[0-9]{1,4}", sheet) else "1"
        address = f"https://www.loc.gov/resource/{m[1]}/{m[2]}/ed-{m[3]}/?sp={sheet}"
        return Lead(address, "", address)

    def _open(self, url: str) -> tuple[dict[str, Any], str]:
        """A page's description and its whole text."""
        data = self.http.json(url, {"fo": "json"})
        text = _find(data, "full_text")
        if not text:
            address = _find(data, "fulltext_file")
            if address.startswith(("https://tile.loc.gov/", "https://www.loc.gov/")):
                text = self._text(address)
        return data if isinstance(data, dict) else {}, text

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        data, text = self._open(lead.url)
        return self._near(lead, person, data, text)

    def _near(self, lead: Lead, person: Known, data: dict[str, Any], text: str) -> Found | None:
        # A notice about a parent may call the children by first name only, so look near whoever was searched for.
        names = person.names + [(given, surname) for given, surname in lead.data.get("names", [])]
        near = passages(text, names) if text else ""
        if not near:
            return None
        scan, note = self._scan(data, lead.url)
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}", note=note, attached=[
            *([scan] if scan else []), _whole(lead.title, text, lead.url)])

    def save(self, lead: Lead, person: Known | None) -> Found:
        data, text = self._open(lead.url)
        if not lead.title:
            about = data.get("item")
            paper = _first(about.get("title")) if isinstance(about, dict) else ""
            m = _PAGE.search(urlsplit(lead.url).path)
            sheet = (parse_qs(urlsplit(lead.url).query).get("sp") or ["1"])[0]
            lead.title = f"{paper or 'Newspaper, ' + (m[2] if m else 'undated')}, page {sheet}"
        if person and (found := self._near(lead, person, data, text)):
            return found
        scan, note = self._scan(data, lead.url)
        if scan:
            return Found(lead.title, lead.url, file=scan.data, attached=[
                _whole(lead.title, text, lead.url)] if text else [])
        if not text:
            raise SourceError(note or f"{self.name} has neither the text nor a scan of this page.", permanent=True)
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{text}".encode()[:MAX_TEXT].decode("utf-8", "ignore"),
                     note=note)

    def files(self, url: str) -> list[Attached]:
        page = self.item(url)
        if page is None:
            return []
        data, text = self._open(page.url)
        scan, note = self._scan(data, page.url)
        if scan is None:
            raise SourceError(note, permanent=True)
        return [scan, *([_whole("", text, page.url)] if text else [])]

    def _scan(self, data: dict[str, Any], url: str) -> tuple[Attached | None, str]:
        """The page as an image, or else as a PDF. A scan that cannot be had never costs the text."""
        note = "This page has no scan to download."
        for address in _scans(data, url):
            self.rest()
            try:
                body = self.http.get(address, most=SCAN_BYTES)
                if sniff(body) != "text/plain":
                    return Attached("Scan of the page", body, address), ""
                note = "The scan could not be downloaded."
            except (SourceError, ArtifactError) as exc:
                note = f"The scan could not be downloaded: {exc}"
        return None, note

    def _text(self, address: str) -> str:
        raw = self.http.get(address).decode("utf-8", "replace")
        if raw.lstrip().startswith("{"):
            try:
                return _find(json.loads(raw), "full_text")
            except ValueError:
                return ""
        return re.sub(r"<[^>]+>", " ", raw)

    def test(self) -> str:
        found = self.search(Query("", "", {"q": "town council", "from": 1910, "to": 1910, "state": "ohio"}))
        return f"Connected. Pages found by a sample search: {len(found)}."


def _whole(title: str, text: str, url: str) -> Attached:
    return Attached("Text of the whole page", f"{title}\n{url}\n\n{text}".strip().encode(), url)


def _scans(data: dict[str, Any], url: str) -> list[str]:
    """Where the image and the PDF of this one page are.

    The image comes first because the site puts its PDFs behind a check for people, which the app does not try to pass.
    """
    sheet = int((parse_qs(urlsplit(url).query).get("sp") or ["1"])[0] or 1)
    page = data.get("page")
    if not page:  # the whole issue is described, one list of files to a page
        resources = data.get("resources")
        first = resources[0] if isinstance(resources, list) and resources else {}
        files = first.get("files") if isinstance(first, dict) else None
        page = files[sheet - 1] if isinstance(files, list) and 0 < sheet <= len(files) else None
    found: list[str] = []

    def look(item: Any) -> None:
        for x in item.values() if isinstance(item, dict) else item if isinstance(item, list) else [item]:
            if isinstance(x, dict | list):
                look(x)
            elif isinstance(x, str) and re.match(r"(https?:)?//(tile|www)\.loc\.gov/", x):
                found.append("https://" + x.split("//", 1)[1])

    look([page, data.get("resource")])
    pdfs = [x for x in found if urlsplit(x).path.lower().endswith(".pdf")]
    images = [re.sub(r"/full/[^/]+/0/", "/full/pct:50/0/", x) for x in found
              if "/image-services/iiif/" in x and x.lower().split("#")[0].endswith(".jpg")]
    return [*dict.fromkeys(images)][:1] + [*dict.fromkeys(pdfs)][:1]


def _find(data: Any, key: str) -> str:
    """The first non-empty text stored under ``key`` anywhere in a response."""
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            value = _first(item.get(key)) if key in item else ""
            if value:
                return value
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return ""


def wikitree_date(raw: Any) -> str:
    """WikiTree writes unknown parts of a date as zeros."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(raw or ""))
    if not m or m[1] == "0000":
        return ""
    return m[1] + ("" if m[2] == "00" else "-" + m[2] + ("" if m[3] == "00" else "-" + m[3]))


class WikiTree(Connector):
    id = "wikitree"
    name = "WikiTree"
    about = "A shared family tree written by volunteers. Good for clues, never proof."
    limits = "Public profiles only"
    website = "https://www.wikitree.com/"
    holds = ("family tree",)
    kind = "clue"
    shows_living = False
    order = 50
    interval = 3.0
    same_for_everyone = True
    API = "https://api.wikitree.com/api.php"
    FIELDS = ("Id,Name,FirstName,MiddleName,LastNameAtBirth,LastNameCurrent,Gender,BirthDate,BirthLocation,"
              "DeathDate,DeathLocation,Father,Mother,IsLiving")

    def _call(self, **params: Any) -> dict[str, Any]:
        data = self.http.json(self.API, {**params, "appId": "genealogy-agent"})
        data = data[0] if isinstance(data, list) and data else data
        if not isinstance(data, dict) or data.get("status") not in (0, "0", None, ""):
            raise SourceError(f"{self.name} could not answer this search.", permanent=True)
        return data

    def plan(self, person: Known) -> list[Query]:
        year = person.birth_year or person.birth_guess
        if not person.given or not person.surname or not year:
            return []
        spread = 3 if person.birth_year else 15
        given = person.given.split()[0]
        return [Query(f"{fold(given)} {fold(person.surname)}|{year}|{spread}",
                      f"{given} {person.surname}, born about {year}",
                      {"FirstName": given, "LastName": person.surname, "BirthDate": f"{year}-01-01",
                       "dateSpread": spread})]

    def search(self, query: Query) -> list[Lead]:
        later = {"start": 10 * (query.page - 1)} if query.page > 1 else {}
        data = self._call(action="searchPerson", fields=self.FIELDS, limit=10, **query.params, **later)
        query.more = len(data.get("matches") or []) >= 10
        leads = []
        for m in data.get("matches") or []:
            if not m.get("Name") or not m.get("FirstName") or str(m.get("IsLiving")) == "1":
                continue
            if not (m.get("Father") or m.get("Mother")):
                continue
            title = full(m["FirstName"], m.get("LastNameAtBirth") or "")
            detail = ", ".join(x for x in (wikitree_date(m.get("BirthDate")), m.get("BirthLocation") or "") if x)
            leads.append(Lead(m["Name"], f"{title} ({m['Name']})", f"{self.website}wiki/{m['Name']}", detail))
        return leads

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        data = self._call(action="getRelatives", keys=lead.external_id, getParents=1, getSpouses=1,
                          fields=self.FIELDS)
        items = data.get("items") or []
        child = items[0].get("person") if items and isinstance(items[0], dict) else None
        if not child or not child.get("Parents"):
            return None
        people: list[dict[str, Any]] = []
        lines: list[str] = []

        def add(pid: str, p: dict[str, Any], label: str) -> bool:
            if not p.get("FirstName") or str(p.get("IsLiving")) == "1":
                return False
            given = " ".join(x for x in (p["FirstName"], p.get("MiddleName") or "") if x)
            row = {"id": pid, "given": given, "surname": p.get("LastNameAtBirth") or "",
                   "sex": (p.get("Gender") or "")[:1], "birth_date": wikitree_date(p.get("BirthDate")),
                   "birth_place": p.get("BirthLocation") or "", "death_date": wikitree_date(p.get("DeathDate")),
                   "death_place": p.get("DeathLocation") or ""}
            line = f"{label}: {full(given, row['surname'])}"
            for word, what in (("born", "birth"), ("died", "death")):
                bits = [x for x in (row[f"{what}_date"], row[f"{what}_place"]) if x]
                if bits:
                    line += f", {word} {', '.join(bits)}"
            lines.append(line)
            people.append({**row, "quote": line})
            return True

        if not add("child", child, "Person"):
            return None
        relations = []
        for i, p in enumerate(child["Parents"].values() if isinstance(child["Parents"], dict) else []):
            role = "Mother" if p.get("Gender") == "Female" else "Father"
            if add(f"parent{i}", p, role):
                relations.append({"a": f"parent{i}", "type": "parent_of", "b": "child", "quote": lines[-1]})
        for i, p in enumerate((child.get("Spouses") or {}).values() if isinstance(child.get("Spouses"), dict) else []):
            if add(f"spouse{i}", p, "Spouse"):
                relations.append({"a": f"spouse{i}", "type": "spouse_of", "b": "child", "quote": lines[-1]})
        text = f"WikiTree profile {lead.external_id}\n" + "\n".join(lines)
        return Found(f"WikiTree: {lead.title}", lead.url, text=text, reading={
            "transcription": text, "record_type": "family tree", "people": people, "relations": relations})

    def test(self) -> str:
        data = self._call(action="getProfile", key="Clemens-1", fields="Name")
        if not data.get("profile"):
            raise SourceError(f"{self.name} did not send usable data.")
        return "Connected. A sample profile was found."


class InternetArchive(Connector):
    id = "internet-archive"
    name = "Internet Archive books"
    about = "Published family histories and town histories. Treated as clues, because authors make mistakes."
    limits = "Finds books by title and description, then looks inside them"
    website = "https://archive.org/"
    holds = ("book", "birth", "marriage", "death")
    kind = "clue"
    order = 60
    interval = 5.0

    def plan(self, person: Known) -> list[Query]:
        if len(fold(person.surname)) < 3 or not person.given:
            return []
        name = person.surname.replace('"', "")
        result = [Query(f"family|{fold(name)}", f"Published histories of the {name} family", {
            "q": f'title:("{name}") AND subject:(genealogy) AND mediatype:(texts)'})]
        return result

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        """Printed registers of the town, such as the vital records of a New England town."""
        what = {"birth": "vital records", "baptism": "church records", "marriage": "vital records",
                "death": "vital records", "burial": "cemetery"}.get(wanted.record, "")
        if not what:
            return []
        for place in [wanted.place, *person.places]:
            parts = [x.strip().replace('"', "") for x in place.split(",")]
            state = states([place])
            if len(parts) > 1 and state and not states(parts[:1]):
                town = re.sub(r"\s+(county|co\.?)$", "", parts[0], flags=re.I)
                return [Query(f"{fold(town)}|{state[0]}|{what}|{fold(full(wanted.given, wanted.surname))}",
                              f"Printed {what} of {town}, {state[0].title()} (to settle a question)", {
                                  "q": f'title:("{what}") AND title:("{town}") AND mediatype:(texts)',
                                  "names": [[wanted.given, wanted.surname]]})]
        return []

    def search(self, query: Query) -> list[Lead]:
        data = self.http.json(f"{self.website}advancedsearch.php", {
            "q": query.params["q"], "fl[]": ["identifier", "title", "date"], "rows": 8, "page": query.page,
            "output": "json"})
        docs = (data.get("response") or {}).get("docs") if isinstance(data, dict) else None
        if docs is None:
            raise SourceError(f"{self.name} did not send usable data. It may be down.")
        query.more = len(docs) >= 8
        return [Lead(d["identifier"], _first(d.get("title")) or d["identifier"],
                     f"{self.website}details/{d['identifier']}", _first(d.get("date"))[:4],
                     {"names": query.params.get("names", [])})
                for d in docs if re.fullmatch(r"[\w.-]+", d.get("identifier", ""))]

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        name = lead.external_id
        # The text file is often named after the original scan rather than the item.
        item = self.http.json(f"{self.website}metadata/{name}")
        files = item.get("files") if isinstance(item, dict) else None
        text_file = next((f["name"] for f in files or [] if str(f.get("name", "")).endswith("_djvu.txt")
                          and f.get("private") != "true"), "")
        if not text_file:
            raise SourceError("The text of this book is not open.", permanent=True)
        text = self.http.get(f"{self.website}download/{name}/{quote(text_file)}").decode("utf-8", "replace")
        near = passages(text, person.names + [(g, s) for g, s in lead.data.get("names", [])])
        if not near:
            raise SourceError("The person is not named in this book.", permanent=True)
        return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}")

    def test(self) -> str:
        found = self.search(Query("", "", {"q": "subject:(genealogy) AND mediatype:(texts)"}))
        return f"Connected. A sample search returned {len(found)} books."


class NationalArchives(Connector):
    id = "nara-catalog"
    name = "National Archives Catalog"
    about = "Military, land, court and immigration files. The agent finds items; you open them."
    limits = "10,000 searches a month"
    cost = "free"
    rules = "Its terms ask programs not to store its content, so only links are kept"
    unlocks = "The agent downloads the scans of the files it finds and reads them"
    website = "https://catalog.archives.gov/"
    sites = ("catalog.archives.gov",)
    holds = ("military", "immigration", "naturalization", "land", "court")
    american = True
    order = 45
    interval = 5.0
    credentials = (Credential("api_key", "API key (free)",
                              "https://www.archives.gov/research/catalog/help/api"),)

    def plan(self, person: Known) -> list[Query]:
        return [Query(f"name|{fold(f)}", f"“{f}”", {"q": f'"{f}"', "names": [person.given, person.surname]})
                for f in search_forms(person.given, person.surname)[:2]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        words = {"military": "(pension OR military OR draft)", "immigration": "(naturalization OR passenger)",
                 "naturalization": "(naturalization OR citizenship)",
                 "probate": "(probate OR estate)", "bible": "(pension AND bible)"}.get(wanted.record)
        return [Query(f"name|{fold(f)}|{wanted.record}", f"“{f}”, {wanted.record} files (to settle a question)",
                      {"q": f'"{f}" AND {words}', "names": [wanted.given, wanted.surname]})
                for f in search_forms(wanted.given, wanted.surname)[:2]] if words else []

    def search(self, query: Query) -> list[Lead]:
        later = {"page": query.page} if query.page > 1 else {}
        body = self.http.get(f"{self.website}api/v2/records/search", {"q": query.params["q"], "limit": 10, **later},
                             {"x-api-key": self.secrets.get("api_key", ""), "Content-Type": "application/json"})
        if body.lstrip()[:1] == b"<":  # without a valid key the catalog answers with its web page
            raise SourceError(f"{self.name} did not accept the key, or is down.")
        try:
            hits = json.loads(body)["body"]["hits"]["hits"]
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"{self.name} did not send usable data.") from exc
        query.more = len(hits) >= 10
        leads = []
        want = tuple(query.params.get("names") or ("", ""))
        for h in hits:
            record = (h.get("_source") or {}).get("record") or {}
            number, title = str(record.get("naId") or h.get("_id") or ""), _first(record.get("title"))
            # Catalog titles are often "Surname, Given"; keep only items whose title names the person.
            if number.isdigit() and title and fold(want[1]) in fold(title) and any(
                    w in fold(title).split() for w in fold(want[0]).split()[:1]):
                leads.append(Lead(number, title[:200], f"{self.website}id/{number}"))
        return leads

    def can_open(self) -> bool:
        return self.overridden

    def fetch(self, lead: Lead, person: Known) -> Found | None:
        if not self.overridden:
            return None
        data = self.http.json(f"{self.website}api/v2/records/search", {"naId": lead.external_id, "limit": 1},
                              {"x-api-key": self.secrets.get("api_key", ""), "Content-Type": "application/json"})
        try:
            objects = data["body"]["hits"]["hits"][0]["_source"]["record"].get("digitalObjects") or []
        except (KeyError, IndexError, TypeError) as exc:
            raise SourceError(f"{self.name} did not send this item.", permanent=True) from exc
        files = [str(x.get("objectUrl") or "") for x in objects if isinstance(x, dict)]
        for ending in (r"\.pdf", r"\.(jpe?g|png|tiff?)"):
            for url in files:
                parts = urlsplit(url)
                if parts.scheme == "https" and re.search(ending + "$", parts.path, re.I) and (
                        parts.hostname or "").endswith((".archives.gov", ".amazonaws.com")):
                    return Found(lead.title, lead.url, file=self.http.get(url))
        return None  # not digitized, so there is only the catalog entry

    def test(self) -> str:
        self.search(Query("", "", {"q": "census"}))
        return "Connected. The key works."


__all__ = ["InternetArchive", "NationalArchives", "Newspapers", "WikiTree", "states"]

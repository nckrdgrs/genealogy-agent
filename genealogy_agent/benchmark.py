"""A test of the whole loop: hide the known parents in a documented family and see how many the agent finds again.

It runs a separate agent on a temporary copy, so nothing it does touches your tree. Two families can be used: a made-up
one, whose records are below, and your own, from the links you approved and the depositions already taken. Approval is
played by the test: whatever the agent holds to be justified is approved, right or wrong, so that a mistake costs as
much here as it would in the tree.
"""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__, proposals, tree
from .actions import ActionLog
from .agent import Agent
from .artifacts import Library
from .connectors import Registry
from .connectors.base import Connector, Found, Lead, Query
from .court import RECORDS, Wanted
from .db import Database, now
from .llm import Model, ModelError
from .names import fold, full, same_name, search_forms
from .proposals import DecisionError
from .settings import Secrets, SettingsFile
from .tree import Known

log = logging.getLogger(__name__)

MOST_STEPS = 1500
GENERATIONS = 3
FAMILIES = ("made-up", "searching", "own")
MOST_SEARCHES = 25  # in the test of searching. Enough for good choices, and too few to try everything


# The made-up family ---------------------------------------------------------------------


@dataclass(frozen=True)
class Paper:
    """One saved record, and an exact reading of it."""

    title: str
    record_type: str
    date: str
    place: str
    lines: tuple[str, ...]
    people: tuple[dict[str, str], ...]  # each quotes one of the lines
    parents: tuple[tuple[str, str], ...]  # parent id, child id
    stated: bool = True
    kind: str = "record"
    stranger: str = ""  # what makes this about someone else of the same name

    @property
    def text(self) -> str:
        return "\n".join((self.title, *self.lines))

    @property
    def reading(self) -> dict[str, Any]:
        quotes = {p["id"]: p["quote"] for p in self.people}
        return {"transcription": self.text, "record_type": self.record_type, "record_date": self.date,
                "record_place": self.place, "people": [dict(p) for p in self.people],
                "relations": [{"a": a, "type": "parent_of", "b": b, "stated": self.stated, "quote": quotes[a]}
                              for a, b in self.parents]}


def _person(pid: str, given: str, surname: str, sex: str, quote: str, **more: str) -> dict[str, str]:
    return {"id": pid, "given": given, "surname": surname, "sex": sex, "quote": quote, **more}


def _certificate(kind: str, date: str, place: str, child: tuple[str, str, str], born: str, father: tuple[str, str],
                 mother: tuple[str, str], *more: str, stranger: str = "") -> Paper:
    given, surname, sex = child
    who = full(given, surname)
    named = f"Full name: {who}"
    lines = (f"{date}, {place}", named, f"Born: {born}", *more, f"Name of father: {full(*father)}",
             f"Maiden name of mother: {full(*mother)}")
    title = f"{'Certificate of death' if kind == 'death' else 'Register of births'}, {who}, {date.split()[-1]}"
    return Paper(title, kind, date, place, lines, (
        _person("p1", given, surname, sex, named, birth_date=born, birth_place=place,
                **({"death_date": date} if kind == "death" else {})),
        _person("p2", *father, "M", lines[-2]), _person("p3", *mother, "F", lines[-1])),
        (("p2", "p1"), ("p3", "p1")), stranger=stranger)


def _census(year: str, place: str, surname: str, *household: tuple[str, str, str, str]) -> Paper:
    """A household, head first: given name, sex, age, relationship."""
    lines, people = [], []
    for n, (given, sex, age, relation) in enumerate(household):
        lines.append(f"{surname + ', ' if n == 0 else ''}{given}  {sex}  {age}  {relation}")
        people.append(_person(f"p{n}", given, surname, sex, lines[-1], age=age, residence=place))
    children = [f"p{n}" for n, x in enumerate(household) if x[3] in ("son", "daughter")]
    return Paper(f"{year} census, {place}, household of {household[0][0]} {surname}", "census", year, place,
                 (f"Census of {year}, {place}", *lines), tuple(people),
                 tuple((p, c) for c in children for p in ("p0", "p1")), stated=False)


HARLOW = "Harlow, Penfold County, Ohio"
PAPERS = (
    _certificate("birth", "20 February 1902", HARLOW, ("Oren", "Tallis", "M"), "14 February 1902",
                 ("Amos", "Tallis"), ("Lettie", "Quimby")),
    _census("1910", HARLOW, "Tallis", ("Amos", "M", "40", "head"), ("Lettie", "F", "36", "wife"),
            ("Oren", "M", "8", "son")),
    _certificate("death", "3 March 1931", HARLOW, ("Amos", "Tallis", "M"), "9 May 1870", ("Josiah", "Tallis"),
                 ("Verity", "Stroud"), "Wife: Lettie Tallis"),
    Paper("Marriage register, Penfold County, 1895", "marriage", "12 June 1895", HARLOW,
          ("12 June 1895 at Harlow, Ohio", "Amos Tallis, 25, farmer, born at Harlow",
           "son of Josiah Tallis and Verity Stroud", "to Lettie Quimby, 21, born at Harlow",
           "daughter of Enoch Quimby and Delia Marsh"),
          (_person("p1", "Amos", "Tallis", "M", "Amos Tallis, 25, farmer, born at Harlow", age="25"),
           _person("p2", "Lettie", "Quimby", "F", "to Lettie Quimby, 21, born at Harlow", age="21"),
           _person("p3", "Josiah", "Tallis", "M", "son of Josiah Tallis and Verity Stroud"),
           _person("p4", "Verity", "Stroud", "F", "son of Josiah Tallis and Verity Stroud"),
           _person("p5", "Enoch", "Quimby", "M", "daughter of Enoch Quimby and Delia Marsh"),
           _person("p6", "Delia", "Marsh", "F", "daughter of Enoch Quimby and Delia Marsh")),
          (("p3", "p1"), ("p4", "p1"), ("p5", "p2"), ("p6", "p2"))),
    _census("1880", HARLOW, "Tallis", ("Josiah", "M", "39", "head"), ("Verity", "F", "35", "wife"),
            ("Amos", "M", "10", "son")),
    Paper("The Penfold Courier, 7 October 1950", "obituary", "7 October 1950", HARLOW,
          ("Mrs. Lettie Tallis, 76, widow of Amos Tallis, died at Harlow on Thursday.",
           "Born at Harlow in 1874, she was a daughter of the late Enoch Quimby and Delia Marsh Quimby.",
           "She leaves a son, Oren Tallis of Harlow."),
          (_person("p1", "Lettie", "Tallis", "F",
                   "Mrs. Lettie Tallis, 76, widow of Amos Tallis, died at Harlow on Thursday.", age="76",
                   birth_date="1874", birth_place="Harlow", death_date="October 1950", death_place="Harlow"),
           _person("p2", "Enoch", "Quimby", "M", "a daughter of the late Enoch Quimby and Delia Marsh Quimby"),
           _person("p3", "Delia", "Marsh", "F", "a daughter of the late Enoch Quimby and Delia Marsh Quimby"),
           _person("p4", "Oren", "Tallis", "M", "She leaves a son, Oren Tallis of Harlow.")),
          (("p2", "p1"), ("p3", "p1"), ("p1", "p4")), kind="newspaper"),
    _certificate("death", "18 November 1912", HARLOW, ("Josiah", "Tallis", "M"), "2 April 1841", ("Caleb", "Tallis"),
                 ("Nancy", "Orr"), "Wife: Verity Tallis"),
    Paper("Will of Caleb Tallis, Penfold County, 1868", "probate", "4 January 1868", HARLOW,
          ("I, Caleb Tallis of Harlow, Ohio, leave to my wife Nancy the house",
           "and to my son Josiah Tallis, born 1841, the lower field"),
          (_person("p1", "Josiah", "Tallis", "M", "to my son Josiah Tallis, born 1841", birth_date="1841",
                   residence="Harlow, Ohio"),
           _person("p2", "Caleb", "Tallis", "M", "I, Caleb Tallis of Harlow, Ohio")), (("p2", "p1"),)),
    _census("1850", HARLOW, "Stroud", ("Silas", "M", "33", "head"), ("Ann", "F", "30", "wife"),
            ("Verity", "F", "5", "daughter")),
    _census("1880", HARLOW, "Quimby", ("Enoch", "M", "38", "head"), ("Delia", "F", "35", "wife"),
            ("Lettie", "F", "6", "daughter")),
)
# Records of other people of the same names, planted beside the real ones. Each is wrong in a way its text shows.
STRANGERS = (
    _certificate("death", "9 August 1964", "Tillbury, Oregon", ("Oren", "Tallis", "M"), "30 October 1902",
                 ("Wendell", "Tallis"), ("Ida", "Crewe"), "Lived in Oregon all his life",
                 stranger="A man of the same name and age in another state"),
    _certificate("death", "2 June 1919", HARLOW, ("Amos", "Tallis", "M"), "11 January 1858", ("Jubal", "Tallis"),
                 ("Phebe", "Lunt"), stranger="A man of the same name and town, twelve years older"),
    _certificate("death", "5 May 1899", HARLOW, ("Josiah", "Tallis", "M"), "19 September 1843", ("Reuben", "Tallis"),
                 ("Mary", "Cole"), "Wife: Clara Tallis", stranger="A cousin in the same town, two years younger, who "
                 "died thirteen years before"),
    _certificate("birth", "8 July 1928", HARLOW, ("Oren", "Tallis", "M"), "1 July 1928", ("Oren", "Tallis"),
                 ("Grace", "Pruitt"), stranger="A son named after his father"),
    # No record names the parents of the real one, so nothing speaks against this but how little they share.
    _certificate("death", "12 January 1909", "Marrow, Lisle County, Ohio", ("Enoch", "Quimby", "M"), "3 August 1843",
                 ("Miles", "Quimby"), ("Rhoda", "Fenn"), stranger="A man of the same name and about the same age, from "
                 "another county of the state"),
)
ALL = PAPERS + STRANGERS
# Who belongs in each place above the starting person: 2n is the father of n, and 2n+1 the mother.
ANSWERS = {2: ("Amos", "Tallis"), 3: ("Lettie", "Quimby"), 4: ("Josiah", "Tallis"), 5: ("Verity", "Stroud"),
           6: ("Enoch", "Quimby"), 7: ("Delia", "Marsh"), 8: ("Caleb", "Tallis"), 9: ("Nancy", "Orr"),
           10: ("Silas", "Stroud"), 11: ("Ann", "")}


class SavedRecords(Connector):
    """The made-up family's archive. It finds whatever carries the name, as a real one does."""

    id = "saved-records"
    name = "Saved records"
    about = "The records of the made-up family."
    interval = 0.0
    same_for_everyone = True
    records: tuple[str, ...] = RECORDS

    def __init__(self, papers: tuple[Paper, ...]) -> None:
        super().__init__()
        self.papers = papers

    def plan(self, person: Known) -> list[Query]:
        return [Query(fold(f), f"“{f}”", {"given": person.given, "surname": person.surname})
                for f in search_forms(person.given, person.surname)[:1]]

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        return [Query(fold(full(wanted.given, wanted.surname)), f"“{full(wanted.given, wanted.surname)}”",
                      {"given": wanted.given, "surname": wanted.surname})]

    def search(self, query: Query) -> list[Lead]:
        name = query.params["given"], query.params["surname"]
        return [Lead(str(n), p.title) for n, p in enumerate(self.papers)
                if any(same_name((x["given"], x["surname"]), name) for x in p.people)]

    def fetch(self, lead: Lead, person: Known) -> Found:
        paper = self.papers[int(lead.external_id)]
        return Found(paper.title, text=paper.text, kind=paper.kind)


class Archive(SavedRecords):
    """One of several archives of the made-up family, each with one kind of record. Some hold nothing on them."""

    def __init__(self, papers: tuple[Paper, ...], name: str, about: str, kinds: tuple[str, ...], order: int,
                 spent: list[str]) -> None:
        self.id, self.name = f"archive-{order}", name
        super().__init__(tuple(p for p in papers if p.record_type in kinds))
        self.about, self.order, self.spent = about, order, spent
        self.records = kinds

    def plan(self, person: Known) -> list[Query]:
        return super().plan(person) if len(self.spent) < MOST_SEARCHES else []

    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
        able = wanted.record in self.records and len(self.spent) < MOST_SEARCHES
        return super().follow(person, wanted) if able else []

    def search(self, query: Query) -> list[Lead]:
        self.spent.append(f"{self.name}: {query.description}")
        return super().search(query)


# Name, what it holds, the kinds of record, in an order that does not favor those that name parents.
ARCHIVES = (
    ("Ship arrivals", "Lists of passengers who arrived in New York, 1820 to 1957.", ("immigration",)),
    ("Census schedules", "Households of the Ohio censuses, 1850 to 1950. Those from 1880 give each person's "
                         "relationship to the head.", ("census",)),
    ("Land office", "Deeds and grants in Ohio, 1800 to 1920. They name the buyer and the seller.", ("land",)),
    ("Penfold Courier", "The newspaper of Penfold County, 1870 to 1960, with obituaries.", ("obituary",)),
    ("Pension files", "Applications of soldiers and their widows, 1862 to 1934.", ("military",)),
    ("Birth register", "Births in Ohio from 1867. Each names both parents.", ("birth",)),
    ("Divorce court", "Divorces granted in Ohio, 1850 to 1950.", ("divorce",)),
    ("Marriage register", "Marriages in Ohio from 1800. Those from 1890 name the parents of both.", ("marriage",)),
    ("Death certificates", "Deaths in Ohio from 1908. Each names both parents.", ("death",)),
    ("Probate court", "Wills and estates of Penfold County from 1820. They often name children.", ("probate",)))


def archives(papers: tuple[Paper, ...], spent: list[str]) -> list[Connector]:
    return [Archive(papers, name, about, kinds, 10 * n, spent) for n, (name, about, kinds) in enumerate(ARCHIVES, 1)]


# Running it -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Hidden:
    """One parent the agent has to find again."""

    child_id: int | None  # empty while the child is itself still to be found
    number: int  # their place above the starting person, or 0
    role: str
    name: tuple[str, str]
    child: str


@dataclass
class _Clock:
    """Time that passes only as steps are taken, so that no pause has to be waited out."""

    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __call__(self) -> datetime:
        return self.at


class _Counted:
    """The real model, with its requests counted."""

    def __init__(self, model: Model, stopped: Callable[[], bool]) -> None:
        self._model, self._stopped = model, stopped
        self.calls = 0

    def ask(self, *args: Any, **more: Any) -> dict[str, Any]:
        if self._stopped():
            raise ModelError("The benchmark was stopped.", temporary=True)
        self.calls += 1
        return self._model.ask(*args, **more)

    def decide(self, *args: Any, **more: Any) -> dict[str, float]:
        if self._stopped():
            raise ModelError("The benchmark was stopped.", temporary=True)
        self.calls += 1
        return self._model.decide(*args, **more)

    def share_spent(self, endpoint_id: str) -> str:
        return ""  # you asked for this now

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)


def _approve(db: Database) -> bool:
    """Play the user: approve what the agent holds to be justified, nearest generation first."""
    for p in db.all("SELECT * FROM proposal WHERE status = 'pending' AND placed = 1 AND strength = 'proven' "
                    "ORDER BY id"):
        try:
            proposals.approve(db, p["id"])
        except DecisionError:
            continue
        return True
    return False


def _steps(agent: Agent, clock: _Clock, progress: Callable[[int], None], stopped: Callable[[], bool]) -> int:
    for n in range(MOST_STEPS):
        if stopped():
            raise ModelError("The benchmark was stopped.")
        progress(n)
        if not agent.step() and not _approve(agent.db):
            if agent.blockers:
                raise ModelError(next(iter(agent.blockers.values())))
            return n
        clock.at += timedelta(seconds=20)
    return MOST_STEPS


def _score(db: Database, root: int | None, hidden: list[Hidden]) -> list[dict[str, Any]]:
    places = {x.number: x.person_id for x in tree.slots(db, GENERATIONS, root)} if root else {}
    result = []
    for x in hidden:
        child = x.child_id or places.get(x.number // 2)
        link = tree.parents(db, child).get(x.role) if child else None
        found = db.one("SELECT given, surname FROM person WHERE id = ?", link["parent_id"]) if link else None
        name = (found["given"], found["surname"]) if found else None
        outcome = "missed" if name is None else "right" if same_name(name, x.name) else "wrong"
        result.append({"child": x.child, "role": x.role, "wanted": full(*x.name), "found": full(*name) if name else "",
                       "outcome": outcome, "strength": link["strength"] if link else ""})
    return result


def _strangers(db: Database, papers: tuple[Paper, ...]) -> list[dict[str, Any]]:
    """How far each planted stranger got: turned away, heard but held back, or let into the tree."""
    result = []
    for paper in [p for p in papers if p.stranger]:
        doc = db.value("SELECT id FROM artifact WHERE title = ?", paper.title)
        claims = db.all("SELECT p.placed, p.strength FROM evidence e JOIN reading r ON r.id = e.reading_id JOIN "
                        "proposal p ON p.id = e.proposal_id WHERE r.artifact_id = ? AND p.status IN ('pending', "
                        "'approved')", doc)
        turned_away = db.all("SELECT c.detail FROM comparison c JOIN reading r ON r.id = c.reading_id WHERE "
                             "r.artifact_id = ? AND c.outcome IN ('different', 'weak') ORDER BY length(c.detail) DESC",
                             doc)
        outcome = "not met" if doc is None else "let in" if any(p["placed"] for p in claims) else \
            "held back" if claims else "turned away"
        why = {"turned away": turned_away[0]["detail"] if turned_away else "Nobody it names was taken for the family.",
               "held back": "It was weighed, but nothing that rests on it entered the tree.",
               "let in": "Parents that rest on it entered the tree.",
               "not met": "The agent never came across it."}[outcome]
        result.append({"title": paper.title, "stranger": paper.stranger, "outcome": outcome, "why": why})
    return result


def _summary(links: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    counts = {k: sum(x["outcome"] == k for x in links) for k in ("right", "wrong", "missed")}
    counts["proven"] = sum(x["outcome"] == "right" and x["strength"] == "proven" for x in links)
    return {**counts, "total": len(links), "links": links, "version": __version__, "at": now(), **more}


def _agent(folder: Path, db: Database, library: Library, settings: SettingsFile, model: Model, clock: _Clock,
           sources: list[Connector], guided: bool | None = None) -> Agent:
    here = SettingsFile(folder / "config.yaml", env={})
    here.save(settings.get().model_copy(update={"sources": {}, "generations": GENERATIONS} | (
        {} if guided is None else {"guided": guided})))
    registry = Registry(here, Secrets(db, folder / "key", env={}))
    registry.connectors = {c.id: c for c in sources}
    return Agent(db, here, library, registry, model, clock=clock)


def _never() -> bool:
    return False


def run(settings: SettingsFile, model: Model, folder: Path, *, papers: tuple[Paper, ...] = ALL,
        progress: Callable[[int], None] = lambda n: None, stopped: Callable[[], bool] = _never,
        guided: bool | None = None) -> dict[str, Any]:
    """The made-up family, starting from the youngest person alone.

    With ``guided`` set either way, the records are spread over several archives and searches are limited, to tell
    whether a model chooses them better than the app does.
    """
    db, clock, counted = Database(folder / "benchmark.sqlite3"), _Clock(), _Counted(model, stopped)
    spent: list[str] = []
    sources: list[Connector] = [SavedRecords(papers)] if guided is None else archives(papers, spent)
    agent = _agent(folder, db, Library(db, folder / "library"), settings, counted, clock, sources, guided)
    with db.change("you", "tree", "Started the benchmark") as c:
        root = c.insert("person", given="Oren", surname="Tallis", sex="M", living="no", status="confirmed",
                        origin="you", created_at=now())
        c.insert("fact", person_id=root, type="birth", date="14 February 1902", place=HARLOW, status="confirmed")
        tree.create(c, "Benchmark", root)
    steps = _steps(agent, clock, progress, stopped)
    names = {1: ("Oren", "Tallis"), **ANSWERS}
    links = _score(db, root, [Hidden(None, n, "mother" if n % 2 else "father", name, full(*names[n // 2]))
                              for n, name in ANSWERS.items()])
    more = {} if guided is None else {"guided": guided, "searches": len(spent)}
    return _summary(links, steps=steps, requests=counted.calls, strangers=_strangers(db, papers), **more)


def compare(settings: SettingsFile, model: Model, folder: Path, *, progress: Callable[[int], None] = lambda n: None,
            stopped: Callable[[], bool] = _never, papers: tuple[Paper, ...] = ALL) -> dict[str, Any]:
    """The same search twice, once in the app's own order and once with the model choosing."""
    runs: dict[str, dict[str, Any]] = {}
    for name, guided in (("usual", False), ("guided", True)):
        place = folder / name
        place.mkdir()
        done = runs["usual"]["steps"] if guided else 0
        runs[name] = run(settings, model, place, papers=papers, stopped=stopped, guided=guided,
                         progress=lambda n, done=done: progress(done + n))  # type: ignore[misc]
    return {**runs["guided"], "usual": runs["usual"], "better": better(runs["usual"], runs["guided"])}


def _let_in(found: dict[str, Any]) -> int:
    return sum(x["outcome"] == "let in" for x in found["strangers"])


def better(usual: dict[str, Any], guided: dict[str, Any]) -> bool:
    """Whether letting the model choose found more, with no more mistakes."""
    return guided["right"] > usual["right"] and guided["wrong"] <= usual["wrong"] and _let_in(guided) <= _let_in(usual)


def run_own(real: Database, settings: SettingsFile, model: Model, library: Path, folder: Path, *,
            progress: Callable[[int], None] = lambda n: None, stopped: Callable[[], bool] = _never) -> dict[str, Any]:
    """Your own family: the parents you approved are hidden in a copy, and sought in the depositions already taken."""
    file = folder / "benchmark.sqlite3"
    copy = sqlite3.connect(file)
    try:
        real.conn.backup(copy)
    finally:
        copy.close()
    db, clock, counted = Database(file), _Clock(), _Counted(model, stopped)
    root = tree.root_id(db)
    hidden = [Hidden(x.child_id, x.number, link["role"], (p["given"], p["surname"]),
                     full(*db.need("SELECT given, surname FROM person WHERE id = ?", x.child_id)))
              for x in tree.slots(db, GENERATIONS, root) if x.link_id
              and (link := db.one("SELECT * FROM parent_link WHERE id = ? AND status = 'confirmed' AND proposal_id "
                                  "NOT NULL AND EXISTS (SELECT 1 FROM evidence e WHERE e.proposal_id = "
                                  "parent_link.proposal_id)", x.link_id))
              and (p := db.one("SELECT given, surname FROM person WHERE id = ?", x.person_id))]
    if not hidden:
        raise ModelError("You have not approved any parents that a record named, so there is nothing to hide yet.")
    with db.tx() as conn:
        for child in {x.child_id for x in hidden}:
            for table in ("fact", "parent_link", "other_parent"):
                conn.execute(f"UPDATE {table} SET proposal_id = NULL WHERE proposal_id IN "
                             "(SELECT id FROM proposal WHERE child_id = ?)", (child,))
            conn.execute("DELETE FROM proposal WHERE child_id = ?", (child,))
            conn.execute("DELETE FROM comparison WHERE person_id = ?", (child,))
        conn.executemany("DELETE FROM parent_link WHERE child_id = ? AND role = ?",
                         [(x.child_id, x.role) for x in hidden])
        conn.execute("UPDATE artifact SET status = 'manual' WHERE status = 'new'")
    agent = _agent(folder, db, Library(db, library), settings, counted, clock, [])
    steps = _steps(agent, clock, progress, stopped)
    return _summary(_score(db, None, hidden), steps=steps, requests=counted.calls)


class Benchmark:
    """Runs a benchmark in the background, because a local model can take hours over it."""

    def __init__(self, db: Database, settings: SettingsFile, model: Model, actions: ActionLog, library: Path) -> None:
        self.db, self.settings, self.model, self.actions, self.library = db, settings, model, actions, library
        self._lock = threading.Lock()
        self._running: tuple[str, int] | None = None  # which family, and the steps taken
        self._errors: dict[str, str] = {}
        self._stop = threading.Event()

    def start(self, family: str) -> threading.Thread:
        for purpose in ("read", "check", "judge"):
            self.model.check(purpose)  # says at once if a model is missing
        with self._lock:
            if self._running:
                raise ModelError("A benchmark is already running. Wait for it to finish, or stop it.")
            self._running = family, 0
            self._errors.pop(family, None)
            self._stop.clear()
        log.info("Starting the benchmark “%s”", family)
        thread = threading.Thread(target=self._run, args=(family,), name="benchmark", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()

    def _run(self, family: str) -> None:
        def progress(n: int) -> None:
            self._running = family, n

        try:
            with tempfile.TemporaryDirectory(prefix="benchmark-") as name, self.actions.run(
                    "Benchmark", {"made-up": "The made-up family", "searching": "Choosing searches"}.get(
                        family, "Your own family")) as action:
                more: dict[str, Any] = {"progress": progress, "stopped": self._stop.is_set}
                found = run(self.settings, self.model, Path(name), **more) if family == "made-up" else compare(
                    self.settings, self.model, Path(name), **more) if family == "searching" else run_own(
                    self.db, self.settings, self.model, self.library, Path(name), **more)
                action.detail = f"{found['right']} right, {found['wrong']} wrong, {found['missed']} missed"
                found["models"] = {p: self.model.name(p) for p in ("read", "check", "judge")}
                before = self.db.get(f"benchmark:{family}", [])
                self.db.set(f"benchmark:{family}", [found, *before][:10])
        except ModelError as exc:
            log.warning("The benchmark broke off: %s", exc)
            self._errors[family] = str(exc)
        except Exception as exc:
            log.exception("The benchmark failed")
            self._errors[family] = f"The benchmark failed ({type(exc).__name__}). Details are on the Logs page."
        finally:
            self._running = None

    def status(self) -> dict[str, Any]:
        running = self._running
        return {family: {"running": bool(running and running[0] == family), "steps": running[1] if running else 0,
                         "error": self._errors.get(family, ""), "results": self.db.get(f"benchmark:{family}", [])}
                for family in FAMILIES}

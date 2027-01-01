from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

from genealogy_agent import advice, extraction, leads, questions, strategy
from genealogy_agent.agent import Agent
from genealogy_agent.artifacts import Library
from genealogy_agent.connectors import Registry
from genealogy_agent.db import Database, now
from genealogy_agent.inbox import Inbox
from genealogy_agent.llm import NoPictures
from genealogy_agent.settings import EnabledModel, Endpoint, Secrets, SettingsFile
from genealogy_agent.tree import create, link_parent


def addresses(app: FastAPI) -> list[tuple[str, str]]:
    """Every path the app answers, with its method. ``app.routes`` alone leaves out those of included routers."""
    return sorted((r.path or "", m) for r in iter_route_contexts(app.routes) for m in r.methods or ())


class FakeModel:
    """Answers from a script. Records what it was sent, so tests can check nothing leaks."""

    def __init__(self) -> None:
        self.readings: list[dict[str, Any]] = []
        self.more: dict[str, Any] = {}  # what a second question about a record brings up
        self.verdict: dict[str, Any] = {"same_person": "yes", "relationship_shown": True, "against": [],
                                        "argument": "The dates and place agree."}
        self.ruling: dict[str, Any] = {"ruling": "justified", "relies_on": ["T1"], "missing": "",
                                       "justification": "The record states the parents and fits what was known."}
        self.advice: dict[str, Any] = {"choice": "unsure", "justification": "Nothing favors either.", "leads": []}
        self.answers: dict[str, Any] = {"answers": [], "justification": "It is not clear.", "leads": []}
        self.review: dict[str, Any] = {"assessment": "Nothing stands out.", "searches": []}
        self.screen: dict[str, Any] = {"unlikely": []}
        self.chances: dict[str, float] | Exception = {}  # what a decision model says of each search result
        self.prompts: list[tuple[str, str, bool]] = []
        self.error: Exception | None = None
        self.blind: set[str] = set()  # models that read only text

    def check(self, purpose: str, *, private: bool = False, endpoint_id: str = "", pictures: bool = False) -> None:
        if pictures and endpoint_id in self.blind:
            raise NoPictures(Endpoint(id="e", name="Home", base_url="http://x/v1").choose(EnabledModel(name="words")))

    def forget(self) -> None:
        self.blind.clear()

    def name(self, purpose: str, endpoint_id: str = "") -> str:
        return "fake-judge"

    def share_spent(self, endpoint_id: str) -> str:
        return ""

    def ask(self, purpose: str, system: str, prompt: str, images: list[bytes] | None = None, *,
            private: bool = False, endpoint_id: str = "") -> dict[str, Any]:
        self.prompts.append((purpose, prompt, private))
        if self.error:
            raise self.error
        if system == extraction.MORE_SYSTEM:
            return self.more
        if system == advice.SYSTEM:
            return self.advice
        if system == questions.SYSTEM:
            return self.answers
        if system == leads.SYSTEM:
            return self.screen
        if system == strategy.SYSTEM:
            return self.review
        return self.readings.pop(0) if purpose == "read" else self.ruling if purpose == "judge" else self.verdict

    def decide(self, purpose: str, state: dict[str, Any], questions: dict[str, str], means: dict[str, str], *,
               private: bool = False, endpoint_id: str = "") -> dict[str, float]:
        self.prompts.append((purpose, f"{state} {questions}", private))
        if isinstance(self.chances, Exception):
            raise self.chances
        return self.chances


class World:
    """A complete agent on a temporary folder, with a clock the test controls and no network."""

    def __init__(self, folder: Path) -> None:
        self.time = datetime(2026, 1, 1, tzinfo=UTC)
        self.db = Database(folder / "genealogy.sqlite3")
        self.settings = SettingsFile(folder / "config.yaml", env={})
        self.secrets = Secrets(self.db, folder / "secrets" / "key", env={})
        self.library = Library(self.db, folder / "library")
        self.registry = Registry(self.settings, self.secrets)
        for connector in self.registry.connectors.values():
            connector.enabled_by_default = False
        self.model = FakeModel()
        self.inbox = folder / "inbox"
        self.inbox.mkdir()
        self.agent = Agent(self.db, self.settings, self.library, self.registry, self.model,
                           clock=lambda: self.time)
        self.intake = Inbox(self.db, self.library, self.registry, self.agent.actions, self.inbox)

    def person(self, given: str, surname: str, sex: str = "", birth: str = "", place: str = "", death: str = "",
               root: bool = False) -> int:
        with self.db.change("you", "edit", f"Added {given}") as c:
            pid = c.insert("person", given=given, surname=surname, sex=sex, status="confirmed", origin="you",
                           created_at=now())
            if birth or place:
                c.insert("fact", person_id=pid, type="birth", date=birth, place=place, status="confirmed")
            if death:
                c.insert("fact", person_id=pid, type="death", date=death, status="confirmed")
        if root:
            with self.db.change("you", "tree", "Started") as c:
                create(c, f"{surname} family", pid)
        return pid

    def parent(self, child: int, parent: int, role: str, status: str = "imported") -> None:
        with self.db.change("you", "edit", "Linked") as c:
            link_parent(self.db, c, child, parent, role, status=status)

    def record(self, text: str, reading: dict[str, Any], *, title: str = "A record", kind: str = "record") -> int:
        self.model.readings.append({"transcription": text, **reading})
        with self.db.change("you", "artifact", f"Uploaded {title}") as c:
            doc, _ = self.library.add(c, text.encode(), title, kind=kind)
        return doc

    def run(self, limit: int = 200) -> int:
        for n in range(limit):
            if not self.agent.step():
                return n
            self.time += timedelta(seconds=10)
        raise AssertionError("the agent never ran out of work")

    def proposals(self, status: str = "pending") -> list[Any]:
        return self.db.all("SELECT * FROM proposal WHERE status = ?", status)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def certificate(name: str = "Thomas", surname: str = "Hawthorne", born: str = "12 March 1842",
                place: str = "Millbrook, Ohio", father: str = "Nathaniel Hawthorne", mother: str = "Hannah Pell",
                kind: str = "death", made: str = "4 May 1910") -> tuple[str, dict[str, Any]]:
    """A made-up certificate naming both parents, as text and as a good reading of it."""
    text = (f"{kind.upper()} RECORD\nName: {name} {surname}\nBorn: {born} at {place}\nDate: {made}\n"
            f"Father: {father}\nMother: {mother}")
    fg, fs = father.rsplit(" ", 1)
    mg, ms = mother.rsplit(" ", 1)
    return text, {
        "record_type": kind, "record_date": made, "record_place": place,
        "people": [
            {"id": "p1", "given": name, "surname": surname, "sex": "M", "birth_date": born, "birth_place": place,
             "death_date": made if kind == "death" else "", "quote": f"Name: {name} {surname}"},
            {"id": "p2", "given": fg, "surname": fs, "sex": "M", "quote": f"Father: {father}"},
            {"id": "p3", "given": mg, "surname": ms, "sex": "F", "quote": f"Mother: {mother}"}],
        "relations": [{"a": "p2", "type": "parent_of", "b": "p1", "stated": True, "quote": f"Father: {father}"},
                      {"a": "p3", "type": "parent_of", "b": "p1", "stated": True, "quote": f"Mother: {mother}"}]}

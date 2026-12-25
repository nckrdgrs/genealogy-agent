"""Following the evidence: what the judge says is missing becomes the next lead."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
from conftest import World, certificate

from genealogy_agent import court, proposals
from genealogy_agent.connectors.open_sources import Newspapers
from genealogy_agent.court import Wanted, same_record
from genealogy_agent.db import SCHEMA, Database, now
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.tree import known

OBITUARY = {"record": "obituary", "who": "father", "from": 1875, "to": "1880", "place": "Ohio",
            "why": "It would list his children."}


def thin_case(world: World, leads: list, born: str = "12 Mar 1842", died: str = "1910") -> int:
    """A claim the judge finds insufficient, with the records it asked for."""
    child = world.person("Thomas", "Hawthorne", "M", born, "Millbrook, Ohio", death=died, root=True)
    world.model.ruling = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin.", "leads": leads}
    world.record(*certificate(born=born, made=died, kind="obituary"), kind="newspaper")
    return child


def test_only_records_on_the_list_become_leads() -> None:
    answer = {"leads": [OBITUARY, {"record": "ufo", "who": "father"}, {"record": "death", "who": "uncle"}, "death",
                        {"record": "Death", "who": "Mother", "from": 1890, "to": 1880}, {"record": "census", "who":
                         "person", "from": 1700, "to": 1900}, {"record": "birth", "who": "person"}]}
    leads = court.parse(answer, 1)["leads"]
    assert [(x["record"], x["who"], x["from"], x["to"]) for x in leads] == [
        ("obituary", "father", 1875, 1880), ("death", "mother", 1880, 1890), ("census", "person", None, None)]
    assert court.parse({"leads": "death"}, 1)["leads"] == []


def test_a_ruling_with_slightly_other_years_asks_for_the_same_record() -> None:
    def key(record: str, given: str, low: int | None, high: int | None) -> str:
        return Wanted(record, "father", given, "Hawthorne", low, high, "", "").key

    first = key("obituary", "Nathaniel", 1875, 1880)
    assert same_record(first, key("obituary", "Nathaniel Lee", 1874, 1879))
    assert same_record(first, key("obituary", "Nathaniel", None, None))
    assert not same_record(first, key("death", "Nathaniel", 1875, 1880))
    assert not same_record(first, key("obituary", "Amos", 1875, 1880))
    assert not same_record(key("census", "Nathaniel", 1860, 1860), key("census", "Nathaniel", 1870, 1870))


def test_the_judge_is_told_which_records_it_may_ask_for(world: World) -> None:
    thin_case(world, [])
    world.run()
    [asked] = [p for purpose, p, _ in world.model.prompts if purpose == "judge"]
    assert ", ".join(court.RECORDS) in asked and "RECORD_KINDS" not in asked


def test_a_mother_is_looked_for_under_the_name_a_record_would_carry(world: World) -> None:
    child = thin_case(world, [{"record": "death", "who": "mother"}, {"record": "marriage", "who": "mother"}])
    world.run()
    found = proposals.wanted(world.db, known(world.db, child))
    assert [(w.given, w.surname) for w in found] == [("Hannah", "Hawthorne"), ("Hannah", "Pell")]


def test_parents_the_judge_turned_away_are_not_looked_for(world: World) -> None:
    child = thin_case(world, [OBITUARY, {**OBITUARY, "who": "person"}])
    world.model.ruling["ruling"] = "not justified"
    world.run()
    assert [w.who for w in proposals.wanted(world.db, known(world.db, child))] == ["person"]


def test_newspapers_look_in_the_years_the_judge_gave(world: World) -> None:
    child = known(world.db, world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", death="1910"))

    def follow(record: str, low: int | None, high: int | None, place: str = "") -> list:
        return Newspapers().follow(child, Wanted(record, "father", "Nathaniel", "Hawthorne", low, high, place, ""))

    [query] = follow("obituary", 1875, 1880, "Indiana")
    assert query.params == {"q": "Nathaniel Hawthorne", "from": 1875, "to": 1881, "state": "indiana",
                            "names": [["Nathaniel", "Hawthorne"]]}
    assert follow("death", 1960, 1990)[0].params["to"] == 1963
    assert follow("death", 1875, 1880)[0].params["state"] == "ohio"
    assert not follow("death", None, None) and not follow("census", 1880, 1880) and not follow("death", 1970, 1980)


def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    MIGRATIONS[0][1](old)
    old.execute("PRAGMA user_version = 2")
    old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (1, '', 'you', 'edit', 'Deleted Thomas')")
    ruling = {"id": 4, "proposal_id": 3, "docket": "d", "verdict": "justified", "justification": "j",
              "deductive": "[]", "inductive": "[]", "missing": "", "judge": "m", "created_at": ""}
    old.execute("INSERT INTO change (event_id, tbl, row_id, before) VALUES (1, 'ruling', 4, ?)", (json.dumps(ruling),))
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', ?)", (now(),))
    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (3, 1, 'possible', '')")
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    db.undo(1)
    assert db.one("SELECT * FROM ruling")["leads"] == "[]"

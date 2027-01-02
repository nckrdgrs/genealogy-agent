"""Single, married and widowed from record to record, with invented families."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import World
from numbers_client import TestClient
from test_app import client, inside, start  # noqa: F401

from genealogy_agent import marital, questions
from genealogy_agent.conflicts import Conflict, find, settle
from genealogy_agent.db import insert, now
from genealogy_agent.deductions import Family
from genealogy_agent.estimates import find as estimates


@pytest.mark.parametrize(("label", "value", "status"), [
    ("Marital status", "Widowed", "widowed"), ("Marital Status", "Wd", "widowed"),
    ("Marital condition", "M1", "married"),
    ("Other columns", "Can read: yes; Marital status: widowed; Owns home: no", "widowed"),
    ("Marital status", "Never married", "single"), ("Marital status", "D", "divorced"),
    ("marital status", "S.", "single"),
    ("Marital status", "Married, 12 years", "married"), ("Marital status", "illegible", ""), ("Race", "W", ""),
    ("Married more than once", "No", ""), ("Other columns", "Can read: yes", "")])
def test_how_a_record_writes_it(label: str, value: str, status: str) -> None:
    assert marital.read(label, value) == status


class Pair:
    """Nathaniel and Hannah, who married in 1865, and the records that name one of them."""

    def __init__(self, world: World, wed: str = "1865") -> None:
        self.db = world.db
        self.he = world.person("Nathaniel", "Hawthorne", "M", "1840", "Ohio", death="1905", root=True)
        self.she = world.person("Hannah", "Pell", "F", "1844", "Ohio")
        with self.db.change("you", "edit", "Wed") as c:
            self.couple = c.insert("couple", a_id=self.he, b_id=self.she, date=wed)

    def record(self, person: int, date: str, status: str, *, linked: bool = True, kind: str = "census",
               source: str = "record", beside: bool = False) -> int:
        title = f"{date} {kind}"
        with self.db.tx() as conn:
            n = self.db.value("SELECT count(*) FROM artifact")
            doc = insert(conn, "artifact", asset_id=f"a{n}", sha256=f"s{n}", file="f", mime="text/plain", title=title,
                         kind=source, status="read", created_at=now())
            reading = insert(conn, "reading", artifact_id=doc, reader="m", transcription="x", record_type=kind,
                             record_date=date, created_at=now())
            rp, other = (insert(conn, "record_person", reading_id=reading, given=x, surname="Y", quote=x)
                         for x in ("One", "Other"))
            insert(conn, "record_detail", reading_id=reading, record_person_id=rp, type="other",
                   label="Marital status", value=status, quote=f"Marital status: {status}", quote_ok=1)
            if beside:
                insert(conn, "record_relation", reading_id=reading, a_id=other, type="spouse_of", b_id=rp, quote="q",
                       quote_ok=1, stated=1)
        if linked:
            with self.db.change("you", "edit", "Linked") as c:
                c.insert("record_link", record_person_id=rp, person_id=person)
        return rp

    def conflicts(self) -> list[Conflict]:
        return [x for x in find(self.db, None) if x.kind == "status"]

    def died(self, person: int) -> list[str]:
        return [e.text for e in estimates(self.db, Family(self.db)).get(person, []) if e.type == "death"]

    def fact(self, person: int, kind: str, date: str = "") -> None:
        with self.db.change("you", "edit", "Fact") as c:
            c.insert("fact", person_id=person, type=kind, date=date, status="confirmed")


@pytest.fixture
def pair(world: World) -> Pair:
    return Pair(world)


def test_a_life_that_fits_raises_nothing(pair: Pair) -> None:
    for date, status in (("1860", "Single"), ("1870", "Married"), ("1880", "Widowed"), ("1900", "Married")):
        pair.record(pair.he, date, status)  # he married again
    assert [s.status for s in marital.found(pair.db)[pair.he]] == ["single", "married", "widowed", "married"]
    assert not pair.conflicts()


def test_single_after_being_married(pair: Pair) -> None:
    pair.record(pair.he, "1870", "Widowed")
    pair.record(pair.he, "1880", "Single")
    [x] = pair.conflicts()
    assert x.title == "Was Nathaniel Hawthorne ever married?" and "widowed, and a later one single" in x.detail
    assert [s["text"] for s in x.sides] == ["Widowed in 1870", "Single in 1880"]


def test_single_after_the_wedding(pair: Pair) -> None:
    pair.record(pair.he, "1865", "Single")  # the same year is no conflict
    assert not pair.conflicts()
    pair.record(pair.he, "1870", "Single")
    [x] = pair.conflicts()
    assert [s["kind"] for s in x.sides] == ["couple", "record"]


def test_what_says_nothing(pair: Pair) -> None:
    pair.record(pair.he, "1870", "Married")
    pair.record(pair.he, "1880", "Single", beside=True)  # single beside a wife, a slip of the index
    pair.record(pair.he, "1881", "Single", linked=False)  # not yet said to be him
    pair.record(pair.he, "1882", "Single", source="clue")
    pair.record(pair.he, "", "Single")
    assert [s.status for s in marital.found(pair.db)[pair.he]] == ["married"] and not pair.conflicts()


def test_never_married_against_a_record(pair: Pair) -> None:
    aunt = pair.db.value("SELECT max(id) FROM person") + 1
    with pair.db.change("you", "edit", "Aunt") as c:
        c.insert("person", given="Ruth", surname="Reed", sex="F", status="confirmed", origin="you", created_at=now())
    pair.fact(aunt, "never married")
    pair.record(aunt, "1900", "Widowed")
    [x] = pair.conflicts()
    assert x.detail == "The tree says never, but a record says otherwise."


def test_widowed_tells_when_the_other_had_died(pair: Pair) -> None:
    assert pair.died(pair.she) == ["1865 or later"]  # the wedding
    pair.record(pair.he, "1880", "Widowed")
    assert pair.died(pair.she) == ["1865–1880"]
    pair.fact(pair.she, "residence", "1870")
    assert pair.died(pair.she) == ["1870–1880"]
    assert not pair.db.one("SELECT 1 FROM fact WHERE person_id = ? AND type = 'death'", pair.she)  # never stored


def test_widowed_before_the_other_died(pair: Pair) -> None:
    pair.record(pair.he, "1880", "Widowed")
    pair.fact(pair.she, "death", "1880")
    assert not pair.conflicts()
    with pair.db.change("you", "edit", "Later") as c:
        c.update("fact", pair.db.value("SELECT max(id) FROM fact"), date="1899")
    [x] = pair.conflicts()
    assert x.title == "When was Nathaniel Hawthorne widowed?" and x.people == [pair.he, pair.she]


@pytest.mark.parametrize("case", ["two wives", "remarried", "wed later", "no date", "at the next wedding"])
def test_widowed_says_nothing_where_it_may_be_of_someone_else(world: World, case: str) -> None:
    pair = Pair(world, {"wed later": "1885", "no date": ""}.get(case, "1865"))
    pair.record(pair.he, "1880", "Widowed", kind="marriage" if case == "at the next wedding" else "census")
    if case == "two wives":
        third = world.person("Ruth", "Reed", "F")
        with pair.db.change("you", "edit", "Wed") as c:
            c.insert("couple", a_id=pair.he, b_id=third, date="1875")
    if case == "remarried":
        pair.fact(pair.he, "remarried")
    assert "1880" not in "".join(pair.died(pair.she))


def test_a_child_shows_that_they_were_a_couple_before(world: World) -> None:
    pair = Pair(world, "")
    child = world.person("Thomas", "Hawthorne", "M", "1868")
    world.parent(child, pair.he, "father")
    world.parent(child, pair.she, "mother")
    pair.record(pair.he, "1880", "Widowed")
    assert pair.died(pair.she) == ["1868–1880"]


def test_saying_that_a_record_is_wrong(pair: Pair) -> None:
    pair.record(pair.he, "1870", "Married")
    wrong = pair.record(pair.he, "1880", "Single")
    [x] = pair.conflicts()
    settle(pair.db, x.key, "wrong", kind="record", side_id=wrong)
    assert not pair.conflicts() and [s.status for s in marital.found(pair.db)[pair.he]] == ["married"]
    event = pair.db.one("SELECT * FROM event ORDER BY id DESC")
    assert event and event["message"].endswith("Noted that “Single in 1880” in 1880 census is wrong")
    pair.db.undo(event["id"])
    assert len(pair.conflicts()) == 1


def test_the_search_for_the_death_ends_when_they_were_widowed(pair: Pair) -> None:
    pair.fact(pair.he, "widowed")

    def years() -> tuple[Any, Any]:
        [q] = [q for q in questions.of(pair.db, pair.he) if q.kind == "widowed"]
        return q.looking[0].low, q.looking[0].high
    assert years() == (1865, 1905)
    pair.record(pair.he, "1880", "Widowed")
    assert years() == (1865, 1880)


def test_the_profile_shows_it(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    pair = Pair.__new__(Pair)
    pair.db = inside.app.state.services.db  # type: ignore[attr-defined]
    pair.record(1, "1870", "Married")
    pair.record(1, "1880", "Single")
    told = inside.get("/api/person/1").json()
    assert [(x["status"], x["year"]) for x in told["marital"]] == [("married", "1870"), ("single", "1880")]
    assert told["marital"][0]["assetId"] and [x["title"] for x in told["conflicts"]] == [
        "Was Thomas Hawthorne ever married?"]
    [item] = inside.get("/api/review?page=conflicts").json()["items"]
    assert item["why"] == "Marriages do not fit"

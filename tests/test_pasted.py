"""Bringing in a record by pasting its page or its link."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_app import client, inside, start, work  # noqa: F401
from test_reach import names, site  # noqa: F401

from genealogy_agent.pasted import PasteError, read_page
from genealogy_agent.printed import read_print

ARK = "https://www.familysearch.org/ark:/61903/1:1:ABCD-123"
DEATH = f"""Sign In
Thomas Hawthorne
Ohio Deaths, 1908-1953
Name\tThomas Hawthorne
Sex\tMale
Age\t68
Birth Date\t12 Mar 1842
Birthplace\tMillbrook, Ohio
Occupation\t
Father's Name\tNathaniel Hawthorne
Father's Birthplace\tVermont
Mother's Name\tHannah Pell
Spouse's Name\tMary Vane
Event Type\tDeath
Event Date\t4 May 1910
Event Place\tMillbrook, Wayne, Ohio, United States
Event Place (Original)\tMillbrook, Ohio
Citing this Record
"Ohio Deaths, 1908-1953," database with images, FamilySearch ({ARK} : 8 March 2021), Thomas Hawthorne, 04 May 1910.
Similar Records
Name\tSomebody Else"""

CENSUS = """Name: Thomas Hawthorne
Event Type: Census
Event Date: 1850
Event Place: Millbrook, Wayne, Ohio
Relationship to Head of Household: Son
Birth Year (Estimated): 1842
{table}
Digital Folder Number: 004"""
FAMILY = [["Household", "Role", "Sex", "Age", "Birthplace"], ["Nathaniel Hawthorne", "Head", "M", "40", "Vermont"],
          ["Hannah Hawthorne", "Wife", "F", "36", "Ohio"], ["Thomas Hawthorne", "Son", "M", "8", "Ohio"],
          ["Peter Boggs", "Boarder", "M", "22", "Ohio"]]


def ties(reading: Any) -> set[tuple[str, str, str, bool]]:
    who = {p.id: f"{p.given} {p.surname}".strip() for p in reading.people}
    return {(who[r.a], r.type, who[r.b], r.stated) for r in reading.relations}


@pytest.mark.parametrize("shape", ["tabs", "colons", "lines", "split cells"])
def test_a_death_record_however_it_was_copied(shape: str) -> None:
    text = {"tabs": DEATH, "colons": DEATH.replace("\t", ": "), "lines": DEATH.replace("\t", "\n"),
            "split cells": DEATH.replace("\t", "\n\t")}[shape]
    d = read_page(text)
    main, r = d.reading.people[0], d.reading
    assert (main.given, main.surname, main.sex, main.age) == ("Thomas", "Hawthorne", "M", "68")
    assert (main.birth_date, main.birth_place, main.occupation) == ("12 Mar 1842", "Millbrook, Ohio", "")
    assert (main.death_date, main.death_place) == ("4 May 1910", "Millbrook, Wayne, Ohio, United States")
    assert (r.record_type, r.record_date) == ("death", "4 May 1910")
    assert ties(r) == {("Nathaniel Hawthorne", "parent_of", "Thomas Hawthorne", True),
                       ("Hannah Pell", "parent_of", "Thomas Hawthorne", True),
                       ("Mary Vane", "spouse_of", "Thomas Hawthorne", True)}
    assert next(p for p in r.people if p.given == "Nathaniel").birth_place == "Vermont"
    assert (d.source, d.url) == ("FamilySearch", ARK)
    assert d.title == "Death record of Thomas Hawthorne, Ohio Deaths, 1908-1953"
    assert "Somebody Else" not in r.transcription and "Sign In" not in r.transcription


@pytest.mark.parametrize("shape", ["\t", "\n"])
def test_a_census_household_follows_the_head(shape: str) -> None:
    table = "\n".join(shape.join(row) for row in FAMILY)
    r = read_page(CENSUS.format(table=table), ARK).reading
    assert r.record_type == "census" and len(r.people) == 4
    thomas = r.people[0]
    assert (thomas.given, thomas.birth_date, thomas.age, thomas.residence) == (
        "Thomas", "abt 1842", "8", "Millbrook, Wayne, Ohio")
    assert ties(r) == {("Nathaniel Hawthorne", "parent_of", "Thomas Hawthorne", True),
                       ("Hannah Hawthorne", "spouse_of", "Nathaniel Hawthorne", True),
                       ("Hannah Hawthorne", "parent_of", "Thomas Hawthorne", False)}


def test_a_father_and_son_of_one_name_stay_two_people() -> None:
    rows = [FAMILY[0], ["Thomas Hawthorne", "Head", "M", "40", "Vermont"], FAMILY[3]]
    r = read_page(CENSUS.format(table="\n".join("\t".join(x) for x in rows))).reading
    assert [p.age for p in r.people] == ["8", "40"]
    assert [(x.a, x.type, x.b) for x in r.relations] == [("p2", "parent_of", "p1")]


def test_family_listed_without_headings_and_a_marriage() -> None:
    r = read_page("Name\nThomas Hawthorne\nEvent Type\nBirth Registration\nEvent Date\n12 Mar 1842\n"
                  "Parents and Siblings\nNathaniel Hawthorne\nFather\nM\n"
                  "Hannah Pell\nMother\nAnn Hawthorne\nSister").reading
    assert (r.record_type, r.people[0].birth_date) == ("birth", "12 Mar 1842")
    assert {x[:3] for x in ties(r)} == {("Nathaniel Hawthorne", "parent_of", "Thomas Hawthorne"),
                                        ("Hannah Pell", "parent_of", "Thomas Hawthorne"),
                                        ("Ann Hawthorne", "sibling_of", "Thomas Hawthorne")}
    r = read_page("Name\tMary Vane\nEvent Type\tMarriage\nMarriage Date\t3 June 1870\nGroom's Name\tThomas Hawthorne\n"
                  "Bride's Name\tMary Vane\nBride's Father's Name\tAsa Vane").reading
    assert (r.record_type, r.record_date) == ("marriage", "3 June 1870")
    assert ties(r) == {("Thomas Hawthorne", "spouse_of", "Mary Vane", True),
                       ("Asa Vane", "parent_of", "Mary Vane", True)}


def test_text_without_a_record_is_refused() -> None:
    for text in ("Just a letter about nothing.", "\n\t\n", "Name\nSex\nAge"):
        with pytest.raises(PasteError, match="No record was found"):
            read_page(text)


def ask_familysearch(c: TestClient, person: int) -> int:
    with c.app.state.services.db.tx() as conn:  # type: ignore[attr-defined]
        return conn.execute("INSERT INTO request (person_id, source, title, why, terms, created_at) VALUES "
                            "(?, 'familysearch', 'Parents of Thomas', '', 'Name: Thomas Hawthorne', '')",
                            (person,)).lastrowid


def test_a_pasted_record_is_checked_saved_linked_and_finishes_the_search(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    thomas = inside.get("/api/people").json()["people"][0]["id"]
    rid = ask_familysearch(inside, thomas)
    d = inside.post("/api/artifacts/pasted", json={"text": DEATH}).json()
    assert [(x["id"], x["fits"]) for x in d["searches"]] == [(rid, True)]
    assert inside.get("/api/artifacts").json() == []  # only a draft so far
    reading = {**d["reading"], "relations": [{**x, "a": x["a_id"], "b": x["b_id"]} for x in d["reading"]["relations"]]}
    body = {"title": d["title"], "source": d["source"], "url": d["url"], "reading": reading, "person_id": thomas}
    assert inside.post("/api/artifacts/typed", json={**body, "request_id": 999}).status_code == 404
    assert inside.get("/api/artifacts").json() == []
    doc = inside.post("/api/artifacts/typed", json={**body, "request_id": rid}).json()["id"]
    saved = inside.get(f"/api/artifact/{doc}").json()
    assert not saved["ai_allowed"] and saved["url"] == ARK and [p["id"] for p in saved["people"]] == [thomas]
    assert inside.get(f"/api/request/{rid}").json()["status"] == "done"
    work(inside)
    assert inside.get("/api/cases").json()[0]["pending"] == 1
    assert inside.post("/api/artifacts/pasted", json={"text": "hello"}).status_code == 422


def test_a_link_is_opened_only_where_programs_may(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    thomas = inside.get("/api/people").json()["people"][0]["id"]
    asked: list[str] = []
    table = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in line.split("\t")) + "</tr>"
                    for line in DEATH.splitlines() if "\t" in line)
    story = "<title>Hawthornes</title><p>" + "Thomas Hawthorne was a son of Nathaniel Hawthorne of Millbrook. " * 3
    web = inside.app.state.services.registry.connectors["web-search"]  # type: ignore[attr-defined]
    web.http.transport = site({
        "robots.txt": httpx.Response(404), "/record": f"<table>{table}</table>", "/story": story,
        "/login-first": httpx.Response(302, headers={"location": "/signin"}), "/other": "<p>Nothing</p>",
        "/hop": httpx.Response(302, headers={"location": ARK})}, asked)

    def link(url: str) -> Any:
        r = inside.post("/api/artifacts/link", json={"url": url, "person_id": thomas})
        assert r.status_code == 200, r.text
        return r.json()

    assert "does not let programs" in link(ARK)["copy"] and not asked
    assert "does not let programs" in link("https://a.example/hop")["copy"]
    assert not any("familysearch" in a for a in asked)
    assert "private network" in link("http://inside.example/record")["copy"]
    assert "sign-in" in link("https://a.example/login-first")["copy"]
    assert "could not find Thomas" in link("https://a.example/other")["copy"]
    draft = link("https://a.example/record")["draft"]
    assert draft["reading"]["people"][0]["given"] == "Thomas" and draft["source"] == "a.example"
    assert inside.get("/api/artifacts").json() == []
    doc = inside.get(f"/api/artifact/{link('https://a.example/story')['id']}").json()
    assert (doc["kind"], doc["ai_allowed"], [p["id"] for p in doc["people"]]) == ("clue", 1, [thomas])
    assert inside.post("/api/artifacts/link", json={"url": "file:///etc/passwd"}).status_code == 422


def test_a_page_printed_to_pdf(inside: TestClient) -> None:  # noqa: F811
    """A made-up census page printed by Chromium, with a wrapped place, a wrapped label and an empty table cell."""
    start(inside)
    thomas = inside.get("/api/people").json()["people"][0]["id"]
    pdf = (Path(__file__).parent / "files" / "printed-census.pdf").read_bytes()
    sent = {"file": ("thomas.pdf", pdf, "application/pdf")}
    d = inside.post("/api/artifacts/printed", files=sent).json()
    assert d["url"] == ARK and d["source"] == "FamilySearch"
    r = d["reading"]
    assert r["record_place"] == "Millbrook, Wayne, Ohio, United States of America, near the river crossing"
    assert [(p["given"], p["sex"], p["age"], p["birth_place"]) for p in r["people"]] == [
        ("Thomas", "M", "8", "Ohio"), ("Nathaniel", "M", "", "Vermont"), ("Hannah", "F", "36", "Ohio")]
    assert [(x["a_id"], x["type"], x["b_id"]) for x in r["relations"]] == [
        ("p2", "parent_of", "p1"), ("p3", "spouse_of", "p2"), ("p3", "parent_of", "p1")]
    assert inside.get("/api/artifacts").json() == []
    body = {"title": d["title"], "source": d["source"], "url": d["url"], "person_id": thomas, "reading": {
        **r, "relations": [{**x, "a": x["a_id"], "b": x["b_id"]} for x in r["relations"]]}}
    doc = inside.post("/api/artifacts/printed/save", files=sent, data={"body": json.dumps(body)}).json()["id"]
    saved = inside.get(f"/api/artifact/{doc}").json()
    assert (saved["mime"], saved["status"], saved["ai_allowed"]) == ("application/pdf", "read", 0)
    assert inside.get(f"/api/artifact/{doc}/file").content == pdf
    assert inside.post("/api/artifacts/printed", files={"file": ("x.pdf", b"%PDF-1.4 no")}).status_code == 422
    assert inside.post("/api/artifacts/printed", files={"file": ("x.pdf", b"hello")}).status_code == 422


FAMILY_PRINT = (Path(__file__).parent / "files" / "printed-family.pdf").read_bytes()


def check_the_family(r: Any) -> None:
    """What the made-up page says: a boy, his parents opened with all their details, and a sister who is not."""
    place = "Millbrook Heights, Wooster Township, Wayne, Ohio, United States"
    assert (r.record_type, r.record_date, r.record_place) == ("census", "8 April 1950", place)
    assert [(p.given, p.sex, p.age, p.birth_date, p.birth_place, p.residence, p.occupation) for p in r.people] == [
        ("Thomas", "M", "3 years", "abt 1947", "Vermont", place, ""),
        ("Nathaniel", "M", "34 years", "abt 1916", "Vermont", place, "Mill Foreman"),
        ("Hannah", "F", "33 years", "abt 1917", "Vermont", place, ""), ("Ann", "F", "8 years", "", "Ohio", "", "")]
    assert ties(r) == {("Nathaniel Hawthorne", "parent_of", "Thomas Hawthorne", True),
                       ("Hannah Hawthorne", "parent_of", "Thomas Hawthorne", True),
                       ("Ann Hawthorne", "sibling_of", "Thomas Hawthorne", True),
                       ("Hannah Hawthorne", "spouse_of", "Nathaniel Hawthorne", True)}
    who = {p.id: p.given for p in r.people}
    said = [(who.get(d.about, ""), d.label, d.value or d.date) for d in r.details if d.label != "Citation"]
    assert said == [
        ("Thomas", "Residence", "1949"), ("Thomas", "Marital status", "Mar"), ("Thomas", "Race", "W"),
        ("Thomas", "Line number", "8"), ("Nathaniel", "Residence", "1949"), ("Nathaniel", "Marital status", "Mar"),
        ("Nathaniel", "Hours worked", "60"), ("Nathaniel", "Pigeons Kept", "11"), ("Nathaniel", "Line number", "4"),
        ("Hannah", "Residence", "1949"), ("Hannah", "Marital status", "Mar"), ("Hannah", "Seeking work", "No"),
        ("Hannah", "Line number", "5"), ("Hannah", "Father's Birthplace", "Canada"), ("", "House Number", "12"),
        ("", "Enumeration District", "85-1"), ("", "FamilySearch Household Identifier Number", "189")]
    cited = next(d.value for d in r.details if d.label == "Citation")
    assert f"({ARK} : Tue Mar 19" in cited and cited.endswith("Nathaniel Hawthorne, 8 April 1950.")
    assert all(d.quote and d.quote in r.transcription for d in r.details)
    assert "County Marriages" not in r.transcription


def test_a_printed_page_with_columns_beside_the_record_and_relatives_opened() -> None:
    """Printed by Chromium as FamilySearch lays its records out: labels flush right, the citation to the left and
    similar records to the right, and a father whose residence runs over to the next page."""
    page = read_print(FAMILY_PRINT)
    d = read_page(page.text, page.url, page.title)
    check_the_family(d.reading)
    assert d.title == "Census record of Thomas Hawthorne, United States, Census, 1950"


def test_the_same_page_copied() -> None:
    page = read_print(FAMILY_PRINT)
    lines = page.text.split("\n")
    at = lines.index("Similar Records")  # in a copy the similar records can come before the family
    family = next(n for n, x in enumerate(lines) if x.endswith("Parents and Siblings"))
    text = "\n".join(lines[:family] + lines[at:] + lines[family:at])
    check_the_family(read_page(text, page.url, page.title).reading)
    values_below = "\n".join(x.replace("\t", "\t\n\n") for x in text.split("\n"))
    check_the_family(read_page(values_below.replace("\t\n\nEstimated", " Estimated"), page.url, page.title).reading)


def test_events_with_their_date_and_place_under_one_label() -> None:
    r = read_page("Ann Pell\nDeath • Ohio, Deaths, 1908-1953\nName\tAnn Pell\nDeath\t4 May 1910\tMillbrook, Ohio\n"
                  "Birth\t12 Mar 1840\tVermont\nBurial\t6 May 1910\tOak Hill Cemetery, Ohio\n"
                  "Mother's Birthplace\tCanada\nAnn Pell's Spouse and Children\nIra Vane\tHusband\tM\n"
                  "Joy Vane\tDaughter\tF").reading
    ann = r.people[0]
    assert (r.record_type, r.record_date, r.record_place) == ("death", "4 May 1910", "Millbrook, Ohio")
    assert (ann.birth_date, ann.birth_place, ann.death_date) == ("12 Mar 1840", "Vermont", "4 May 1910")
    assert ties(r) == {("Ira Vane", "spouse_of", "Ann Pell", True), ("Ann Pell", "parent_of", "Joy Vane", True),
                       ("Ira Vane", "parent_of", "Joy Vane", False)}
    assert [(d.type, d.label, d.value, d.date, d.place) for d in r.details] == [
        ("other", "Mother's Birthplace", "Canada", "", ""),
        ("burial", "Burial", "", "6 May 1910", "Oak Hill Cemetery, Ohio")]
    r = read_page("Name\tMary Vane\nMarriage\t3 June 1870\tWooster, Ohio\nMary Vane's Spouses and Children\n"
                  "John Vane\tSpouse\tM\t22", page_title='Mary Vane, "Ohio, County Marriages, 1789-2016"').reading
    assert (r.record_type, r.record_date, r.record_place) == ("marriage", "3 June 1870", "Wooster, Ohio")


def test_a_stored_page_is_read_again_and_keeps_what_was_built_on_it(inside: TestClient) -> None:  # noqa: F811
    start(inside)
    thomas = inside.get("/api/people").json()["people"][0]["id"]
    sent = {"file": ("thomas.pdf", FAMILY_PRINT, "application/pdf")}
    little = {"title": "Census page", "source": "FamilySearch", "url": ARK, "person_id": thomas, "reading": {
        "transcription": "Name: Thomas Hawthorne", "record_type": "other",
        "people": [{"id": "p1", "given": "Thomas", "surname": "Hawthorne", "quote": "Name: Thomas Hawthorne"}]}}
    doc = inside.post("/api/artifacts/printed/save", files=sent, data={"body": json.dumps(little)}).json()["id"]
    before = inside.get(f"/api/artifact/{doc}").json()["readings"][0]["people"]
    again = inside.post("/api/artifacts/printed/save", files=sent, data={"body": json.dumps(little)})
    assert again.status_code == 422 and "Read the file again" in again.json()["detail"]
    d = inside.get(f"/api/artifact/{doc}/draft?fresh=true").json()
    assert d["again"] and d["title"] == "Census page" and len(d["reading"]["people"]) == 4
    assert len(inside.get(f"/api/artifact/{doc}").json()["readings"][0]["people"]) == 1  # nothing saved yet
    r = d["reading"]
    body = {"title": d["title"], "source": d["source"], "url": d["url"], "reading": {
        **r, "people": [{**p, "was": p["id"]} for p in r["people"]],
        "relations": [{**x, "a": x["a_id"], "b": x["b_id"]} for x in r["relations"]]}}
    assert inside.post(f"/api/artifact/{doc}/found", json=body).status_code == 200
    saved = inside.get(f"/api/artifact/{doc}").json()
    assert len(saved["readings"]) == 1 and saved["readings"][0]["people"][0]["id"] == before[0]["id"]
    assert len(saved["readings"][0]["people"]) == 4 and [p["id"] for p in saved["people"]] == [thomas]
    assert not saved["ai_allowed"]

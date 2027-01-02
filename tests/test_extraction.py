"""Everything a record says is taken down, whether or not it is about the family."""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from PIL import Image
from test_agent import thomas

from genealogy_agent import extraction, proposals, strategy
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.llm import ModelError
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.pasted import read_page
from genealogy_agent.reading import Reading, details_of, save, told
from genealogy_agent.tree import known

MORE_LINES = ("\nCause of death: typhoid fever\nBuried at Oak Hill Cemetery, Millbrook, 6 May 1910"
              "\nCertificate No. 2219, volume 14\nThe Miller Mill burned that same week with great loss")
CAUSE = {"about": "p1", "type": "health", "label": "Cause of death", "value": "typhoid fever",
         "quote": "Cause of death: typhoid fever"}
BURIAL = {"about": "p1", "type": "burial", "label": "Burial", "date": "6 May 1910",
          "place": "Oak Hill Cemetery, Millbrook", "quote": "Buried at Oak Hill Cemetery, Millbrook, 6 May 1910"}
NUMBER = {"type": "reference", "label": "Certificate No.", "value": "2219, volume 14",
          "quote": "Certificate No. 2219, volume 14"}
FIRE = {"about": "", "type": "event", "label": "Fire", "value": "The Miller Mill burned with great loss",
        "quote": "The Miller Mill burned that same week with great loss"}


def full_certificate(*details: dict[str, str]) -> tuple[str, dict[str, Any]]:
    text, reading = certificate()
    return text + MORE_LINES, {**reading, "details": list(details)}


def details(world: World) -> list[dict[str, Any]]:
    return details_of(world.db.conn, world.db.value("SELECT max(id) FROM reading"))


def asked(world: World, words: str = "") -> list[str]:
    return [p for purpose, p, _ in world.model.prompts if purpose == "read" and words in p]


def listen(world: World, monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[tuple[str, int]]:
    """Answer the reading requests with a function of the prompt. Returns what was asked, with how many images."""
    seen, ask = [], world.model.ask

    def noted(purpose: str, system: str, prompt: str, images: Any = None, **kept: Any) -> dict[str, Any]:
        if purpose != "read":
            return ask(purpose, system, prompt, images, **kept)
        seen.append((prompt, len(images or [])))
        return answer(prompt, len(seen))

    monkeypatch.setattr(world.model, "ask", noted)
    return seen


def scan(world: World, title: str = "A scan", pages: int = 1) -> int:
    out = io.BytesIO()
    images = [Image.new("RGB", (300, 400), (200 + n, 255, 255)) for n in range(pages)]
    images[0].save(out, "TIFF", save_all=True, append_images=images[1:])
    with world.db.change("you", "artifact", "Added") as c:
        return world.library.add(c, out.getvalue(), title)[0]


def test_details_about_anyone_or_nobody_are_kept(world: World) -> None:
    thomas(world)
    world.record(*full_certificate(CAUSE, BURIAL, NUMBER, FIRE))
    world.run()
    assert [(d["label"], bool(d["record_person_id"]), d["quote_ok"]) for d in details(world)] == [
        ("Cause of death", True, 1), ("Burial", True, 1), ("Certificate No.", False, 1), ("Fire", False, 1)]
    assert told(details(world))[1] == "Burial (6 May 1910, Oak Hill Cemetery, Millbrook)"
    assert len(asked(world)) == 1  # nothing was left out, so nothing more was asked


def test_what_was_left_out_is_asked_for_once_more(world: World) -> None:
    thomas(world)
    world.record(*full_certificate(CAUSE))
    world.model.more = {"details": [BURIAL, FIRE, CAUSE, {**NUMBER, "about": "p9"}, "a stray word"]}
    world.run()
    second = asked(world, "Nothing was taken down yet")
    assert len(second) == 1
    lines = second[0].split("only a part:\n")[1].split("\n\nReply")[0]
    assert "Miller Mill" in lines and "Oak Hill" in lines and "typhoid" not in lines and "Nathaniel" not in lines
    assert sorted(d["label"] for d in details(world)) == ["", "Burial", "Cause of death", "Certificate No.", "Fire"]


def test_a_second_question_that_fails_loses_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    text, reading = full_certificate(CAUSE)
    world.record(text, reading)

    def answer(prompt: str, n: int) -> dict[str, Any]:
        if n > 1:
            raise ModelError("It did not reply with usable JSON.")
        return reading

    seen = listen(world, monkeypatch, answer)
    world.run()
    assert len(seen) == 2 and len(details(world)) == 1 and len(world.proposals()) == 1


def test_a_long_text_is_read_in_parts_that_know_each_other(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    line = "Nothing of note happened in the town. "
    text = "Will of Amos Pell.\n" + line * 250 + "\nHis son Enos Pell had the farm.\n" + line * 250
    text += "\nEnos Pell died."
    doc = world.record(text, {})
    world.model.readings.clear()

    def answer(prompt: str, n: int) -> dict[str, Any]:
        here = prompt.split("<record title=")[-1]
        if "Nothing was taken down yet" in prompt:
            return {}
        if "Will of Amos" in here:
            return {"record_type": "probate", "people": [
                {"id": "p1", "given": "Amos", "surname": "Pell", "quote": "Will of Amos Pell"}]}
        if "had the farm" in here:  # it began the numbering again, although it was told not to
            assert "p1: Amos Pell" in prompt and "from p2 on" in prompt
            return {"people": [{"id": "p1", "given": "Enos", "surname": "Pell", "quote": "His son Enos Pell"}],
                    "relations": [{"a": "Amos Pell", "type": "parent_of", "b": "p1", "quote": "His son Enos Pell"}],
                    "details": [{"about": "p1", "type": "property", "label": "Farm", "quote": "had the farm"}]}
        if "Enos Pell died" in here:
            return {"people": [{"id": "p2", "given": "Enos", "surname": "Pell", "death_date": "1870"}]}
        return {}

    seen = listen(world, monkeypatch, answer)
    world.run()
    assert len([p for p, _ in seen if "a part of a longer record" in p]) == 3
    people = world.db.all("SELECT * FROM record_person ORDER BY id")
    assert [(p["given"], p["death_date"]) for p in people] == [("Amos", ""), ("Enos", "1870")]
    r = world.db.one("SELECT * FROM record_relation")
    assert (r["a_id"], r["b_id"], r["quote_ok"]) == (people[0]["id"], people[1]["id"], 1)
    assert details(world)[0]["record_person_id"] == people[1]["id"]
    assert world.db.value("SELECT transcription FROM reading") == world.library.text(
        world.db.one("SELECT * FROM artifact WHERE id = ?", doc))


def test_pages_are_asked_about_one_by_one_and_divided_when_the_answer_does_not_fit(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(world, pages=2)

    def answer(prompt: str, n: int) -> dict[str, Any]:
        if n == 2:
            raise ModelError("ran out of room", too_long=True)
        return {1: {"transcription": "Page one"},
                3: {"transcription": "Ada Pell\nBen Pell", "people": [
                    {"id": "p1", "given": "Ada", "surname": "Pell", "quote": "Ada Pell", "at": "1:50"},
                    {"id": "p2", "given": "Ben", "surname": "Pell", "quote": "Ben Pell", "at": "1:100"}]},
                4: {"transcription": "Ben Pell\nCora Pell", "people": [
                    {"id": "p3", "given": "Ben", "surname": "Pell", "quote": "Ben Pell"},
                    {"id": "p4", "given": "Cora", "surname": "Pell", "quote": "Cora Pell", "at": "1:50"}]}}[n]

    seen = listen(world, monkeypatch, answer)
    world.run()
    assert [n for _, n in seen] == [1, 1, 1, 1]
    r = world.db.one("SELECT * FROM reading")
    assert (r["page_from"], r["page_to"]) == (1, 2)
    assert r["transcription"] == "Page one\n\nAda Pell\nBen Pell\n\nCora Pell"
    assert [(p["given"], p["at"]) for p in world.db.all("SELECT * FROM record_person ORDER BY id")] == [
        ("Ada", "2:26"), ("Ben", "2:53"), ("Cora", "2:74")]


def test_a_page_that_never_fits_is_given_up(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(world)

    def answer(prompt: str, n: int) -> dict[str, Any]:
        raise ModelError("ran out of room", too_long=True)

    listen(world, monkeypatch, answer)
    world.run()
    assert world.db.value("SELECT status FROM artifact") == "failed" and not world.agent._begun


def test_a_reading_goes_on_where_the_model_went_down(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    scan(world, pages=3)

    def answer(prompt: str, n: int) -> dict[str, Any]:
        if n == 3:
            raise ModelError("down", temporary=True)
        return {"transcription": f"Answer {n}"}

    started, begin = [], extraction.begin
    monkeypatch.setattr(extraction, "begin", lambda *given: started.append(given) or begin(*given))
    seen = listen(world, monkeypatch, answer)
    for _ in range(40):
        world.agent.step()
        world.time += timedelta(minutes=10)
    assert len(seen) == 4 and len(started) == 1 and not world.agent._begun
    assert world.db.value("SELECT transcription FROM reading") == "Answer 1\n\nAnswer 2\n\nAnswer 4"




def test_a_reading_begun_is_forgotten_with_its_record(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(prompt: str, n: int) -> dict[str, Any]:
        raise ModelError("down", temporary=True)

    scan(world)
    listen(world, monkeypatch, down)
    world.agent.step()
    assert [key[0] for key in world.agent._begun] == ["read"]
    world.agent.tidy()
    assert world.agent._begun  # it still waits to be read
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET status = 'read'")
    world.agent.tidy()
    assert not world.agent._begun


def test_a_second_reading_begun_is_forgotten_once_the_first_is_corrected(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(prompt: str, n: int) -> dict[str, Any]:
        raise ModelError("down", temporary=True)

    older(world)
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET extent = 'wanted'")
    listen(world, monkeypatch, down)
    world.agent.step()
    assert [key[0] for key in world.agent._begun] == ["extend"]
    world.agent.tidy()
    assert world.agent._begun
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET version = version + 1")
    world.agent.tidy()
    assert not world.agent._begun


def test_the_text_and_tables_inside_a_pdf_are_used(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    data = (Path(__file__).parent / "files" / "ruled-census.pdf").read_bytes()
    with world.db.change("you", "artifact", "Added") as c:
        doc, _ = world.library.add(c, data, "Census page")
    text, tables, exact = world.library.page_text(world.db.one("SELECT * FROM artifact WHERE id = ?", doc), 1)
    assert exact and "Floyd Son M 16 Indiana Farm hand" in text
    assert "Floyd | Son | M | 16 |  | Indiana | Farm hand" in tables  # the empty cell keeps its place

    def answer(prompt: str, n: int) -> dict[str, Any]:
        return {"transcription": "Seen by J. Marsh", "record_type": "census", "people": [
            {"id": "p1", "given": "Floyd", "surname": "Skerritt", "age": "16", "quote": "Floyd Son M 16"}]}

    seen = listen(world, monkeypatch, answer)
    world.run()
    assert seen[0][1] == 1 and tables in seen[0][0] and text in seen[0][0]
    said = world.db.value("SELECT transcription FROM reading")
    assert said.startswith(text) and said.endswith("Seen by J. Marsh")
    assert "not in the transcription" not in world.db.value("SELECT flags FROM record_person")


# Going back to older readings ------------------------------------------------------------------


def older(world: World, *, checked: bool = False) -> int:
    """A deposition as an earlier version left it, with a claim that was judged on it."""
    thomas(world)
    text, reading = full_certificate()
    doc = world.record(text, reading)
    world.run()
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET extent = '', reader = 'a model', checked = ?", (int(checked),))
    world.run()  # a check you made is something new for the judge
    world.model.prompts.clear()
    return doc


@pytest.mark.parametrize("checked", [False, True])
def test_an_older_deposition_gains_what_was_left_out(world: World, checked: bool) -> None:
    older(world, checked=checked)
    before = [dict(r) for r in world.db.all("SELECT * FROM record_person ORDER BY id")]
    assert world.run() == 0 and not world.model.prompts  # nothing happens until it is asked for
    found = extraction.older(world.db, ["WikiTree"])
    assert len(found) == 1 and extraction.requests(world.db, found) == 1
    assert not extraction.older(world.db, ["a model"])
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET extent = 'wanted'")
    world.model.readings.append({"people": [
        {"id": "p1", "given": "Thomas", "surname": "Hawthorne", "occupation": "miller"},
        {"id": "p4", "given": "Lydia", "surname": "Marsh", "role": "witness", "quote": "Miller Mill"}],
        "details": [CAUSE, FIRE]})
    world.run()
    after = [dict(r) for r in world.db.all("SELECT * FROM record_person ORDER BY id")]
    assert before[1:] == after[1:3] and after[0]["occupation"] == ("" if checked else "miller")
    assert after[3]["given"] == "Lydia" and len(details(world)) == 2
    assert world.db.value("SELECT extent FROM reading") == "full"
    assert world.db.value("SELECT count(*) FROM record_relation") == 2
    assert {purpose for purpose, *_ in world.model.prompts} == {"read"}  # the ruling on it still stands
    assert len(world.proposals()) == 1 and "p1: Thomas Hawthorne" in world.model.prompts[0][1]
    assert not extraction.older(world.db, [])


def test_a_deposition_corrected_meanwhile_is_not_overwritten(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    older(world)
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET extent = 'wanted'")

    def answer(prompt: str, n: int) -> dict[str, Any]:
        if n == 1:
            with world.db.tx() as conn:
                conn.execute("UPDATE reading SET version = version + 1")
        return {"details": [CAUSE, BURIAL, NUMBER, FIRE]}

    seen = listen(world, monkeypatch, answer)
    world.run()
    assert len(seen) == 2 and len(details(world)) == 4


def test_records_kept_from_models_are_not_read_again(world: World) -> None:
    older(world)
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET ai_allowed = 0")
        conn.execute("UPDATE reading SET extent = 'wanted'")
    assert not extraction.wanted(world.db)
    world.run()
    assert not world.model.prompts


def test_the_upgrade_marks_what_was_read_before(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    for number, upgrade in MIGRATIONS:
        if number >= 36:
            break
        old.execute("BEGIN")
        upgrade(old)
        old.execute(f"PRAGMA user_version = {number}")
        old.execute("COMMIT")
    old.execute("INSERT INTO artifact (asset_id, sha256, file, mime, title, kind, status, created_at) "
                "VALUES ('a','a','f','text/plain','t','record','read','')")
    old.execute("INSERT INTO reading (artifact_id, reader, transcription, created_at) VALUES (1,'m','words','')")
    old.close()
    db = Database(path)
    assert len(extraction.older(db, [])) == 1


# Making use of it ------------------------------------------------------------------------------


def test_details_become_facts_of_the_people_in_a_claim(world: World) -> None:
    child = thomas(world)
    world.record(*full_certificate(CAUSE, BURIAL, {**BURIAL, "quote": "words not on the page", "date": "1899"}))
    world.run()
    facts = world.db.all("SELECT * FROM fact WHERE person_id = ? AND type = 'burial'", child)
    assert [(f["date"], f["place"], f["status"]) for f in facts] == [
        ("6 May 1910", "Oak Hill Cemetery, Millbrook", "provisional")]


@pytest.mark.parametrize(("detail", "fact"), [
    ({"type": "residence", "value": "Mill Road", "date": "1900"}, ("residence", "1900", "Mill Road", "")),
    ({"type": "occupation", "value": "cooper"}, ("occupation", "1910", "", "cooper")),
    ({"type": "military", "value": "5th Ohio Infantry"}, ("military", "bef 1911", "", "5th Ohio Infantry")),
    ({"type": "military", "value": "No. 5 Battery"}, ("military", "bef 1911", "", "No. 5 Battery")),
    ({"type": "military", "value": "N Company"}, ("military", "bef 1911", "", "N Company")),
    ({"type": "military", "label": "Veteran", "value": "Yes"}, ("military", "bef 1911", "", "Veteran: yes")),
    *(({"type": "military", "label": "Veteran", "value": x, "date": "1910", "place": "Ohio"}, None) for x in (
        "No", "no.", "N", "None", "Not a veteran", "Never served", "Unknown", "No, World War II", "Not stated")),
    ({"type": "naturalization", "label": "Citizen", "value": "No"}, None),
    *(({"type": "naturalization", "value": x}, None) for x in ("Al", "Alien", "PA", "First papers", "Native-born")),
    ({"type": "naturalization", "value": "Na"}, ("naturalization", "bef 1911", "", "Na")),
    ({"type": "immigration", "label": "Immigration year", "value": "1888"}, ("immigration", "1888", "", "")),
    ({"type": "immigration", "value": "abt 1888", "place": "New York"}, ("immigration", "abt 1888", "New York", "")),
    ({"type": "immigration", "value": "SS Example", "date": "1888"}, ("immigration", "1888", "", "SS Example")),
    ({"type": "military", "value": "1862-1865"}, ("military", "1862-1865", "", "")),
    ({"type": "probate", "value": "Book 12"}, ("probate", "", "", "Book 12")),
    ({"type": "burial", "label": "Burial"}, None), ({"type": "health", "value": "typhoid"}, None)])
def test_which_details_are_facts(detail: dict[str, str], fact: Any) -> None:
    assert proposals.as_fact({"label": "", "value": "", "date": "", "place": "", **detail}, "1910", "death") == fact


@pytest.mark.parametrize(("made", "kind", "date"), [
    ("6 April 1950", "census", "bef 6 April 1950"), ("1950", "census", "bef 1951"),
    ("abt 1950", "obituary", "bef 1953"), ("", "census", ""), ("1863", "military", "")])
def test_what_a_record_looks_back_on_happened_before_it(made: str, kind: str, date: str) -> None:
    detail = {"type": "military", "label": "Unit", "value": "5th Ohio Infantry", "date": "", "place": ""}
    assert proposals.as_fact(detail, made, kind) == ("military", date, "", "5th Ohio Infantry")


def test_a_review_of_the_case_hears_the_other_details(world: World) -> None:
    child = thomas(world)
    doc = world.record(*full_certificate(CAUSE, NUMBER, FIRE))
    world.run()
    person = known(world.db, child)
    text, private = strategy.prompt(world.db, person, [])
    assert "Thomas Hawthorne, Cause of death: typhoid fever [A record]" in text and "Miller Mill burned" in text
    assert "2219" not in text and not private
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET mentions_living = 1 WHERE id = ?", (doc,))
    assert strategy.prompt(world.db, person, [])[1]
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET ai_allowed = 0 WHERE id = ?", (doc,))
    assert "typhoid" not in strategy.prompt(world.db, person, [])[0]


def test_a_correction_keeps_the_details_it_was_sent_with(world: World) -> None:
    text, reading = full_certificate(CAUSE, FIRE)
    world.record(text, reading)
    world.run()
    rid = world.db.value("SELECT id FROM reading")
    with world.db.tx() as conn:
        save(conn, 1, Reading.model_validate({**reading, "transcription": text, "details": [FIRE]}), "", checked=True,
             reading_id=rid)
    assert [d["label"] for d in details(world)] == ["Fire"]


def test_a_copied_page_keeps_the_labels_without_a_field() -> None:
    draft = read_page("Name\tAda Pell\nSex\tFemale\nRace\tWhite\nMarital Status\tWidowed\nEvent Type\tCensus\n"
                      "Event Date\t1900\nPage Number\t14\nFather's Race\tWhite\nFather's Name\tAmos Pell")
    found = {(d.about, d.label, d.value) for d in draft.reading.details}
    assert found == {("p1", "Race", "White"), ("p1", "Marital status", "Widowed"), ("p2", "Race", "White"),
                     ("", "Page Number", "14")}
    assert "Page Number: 14" in draft.reading.transcription


def test_details_in_any_shape_are_taken() -> None:
    r = Reading.model_validate({"details": [
        "bare words", {"about": ["p1", "p2"], "label": "Lodge", "value": ["Elks", "Moose"]}, 7,
        {"about": None, "type": "Burial", "date": 1900}]})
    assert [(d.about, d.type, d.label, d.value, d.date) for d in r.details] == [
        ("", "other", "", "bare words", ""), ("p1", "other", "Lodge", "Elks, Moose", ""),
        ("p2", "other", "Lodge", "Elks, Moose", ""), ("", "burial", "", "", "1900")]
    assert not Reading.model_validate({"details": "none"}).details and json.loads(r.model_dump_json())["details"]

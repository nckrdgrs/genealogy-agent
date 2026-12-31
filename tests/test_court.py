"""The judge, several trees over one registry, stored artifacts, the action log, and upgrading older data."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import httpx
import pytest
from conftest import World, certificate

from genealogy_agent import court, proposals
from genealogy_agent.actions import ActionLog
from genealogy_agent.artifacts import Library
from genealogy_agent.connectors.base import Connector, Found, Lead, Query, SourceError
from genealogy_agent.db import SCHEMA, SCHEMA_VERSION, Database, UndoError, now
from genealogy_agent.settings import Secrets, SettingsFile
from genealogy_agent.tree import create, members, parents, set_active, slots


def thomas(world: World) -> int:
    return world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)


def people(world: World) -> set[str]:
    return {f"{p['given']} {p['surname']}".strip() for p in world.db.all("SELECT * FROM person")}


# The judge -------------------------------------------------------------------------------


def test_the_judge_can_keep_a_claim_out_of_the_tree_and_you_can_overrule_it(world: World) -> None:
    child = thomas(world)
    world.model.ruling = {"ruling": "not justified", "justification": "This looks like another Thomas."}
    world.record(*certificate())
    world.run()
    [p] = world.proposals()
    assert p["strength"] == "possible" and not p["placed"] and people(world) == {"Thomas Hawthorne"}
    [ruling] = proposals.details(world.db, p["id"])["rulings"]
    assert ruling["standing"] and ruling["judge"] == "fake-judge" and "another Thomas" in ruling["justification"]
    proposals.approve(world.db, p["id"])
    assert parents(world.db, child)["father"]["strength"] == "probable"


def test_new_testimony_brings_a_new_ruling_which_can_take_a_claim_back_out(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.run()
    assert "Nathaniel Hawthorne" in people(world)
    asked = len([x for x in world.model.prompts if x[0] == "judge"])
    world.run()
    assert len([x for x in world.model.prompts if x[0] == "judge"]) == asked  # a ruling stands until something changes
    world.model.ruling = {"ruling": "not justified", "justification": "The second record undoes the first."}
    world.record(*certificate(kind="marriage", made="1865"))
    world.run()
    assert people(world) == {"Thomas Hawthorne"}
    assert world.db.value("SELECT count(*) FROM ruling WHERE proposal_id = ?", world.proposals()[0]["id"]) == 2


def test_the_judge_cannot_lift_a_claim_above_the_rules(world: World) -> None:
    thomas(world)
    world.record(*certificate(kind="obituary"), kind="newspaper")
    world.run()
    assert world.proposals()[0]["strength"] == "probable"


@pytest.mark.parametrize("answer", [{}, {"ruling": "guilty"}, {"ruling": "justified", "justification": "Trust me."},
                                    {"ruling": "justified", "relies_on": ["T9"], "justification": "See T9."}])
def test_a_ruling_that_cites_no_testimony_is_insufficient(answer: dict) -> None:
    assert court.parse(answer, 1)["verdict"] == "insufficient"


def test_hearsay_never_reaches_the_judge(world: World) -> None:
    thomas(world)
    world.record(*certificate(kind="family tree"), kind="clue")
    world.run()
    [p] = world.proposals()
    assert not [x for x in world.model.prompts if x[0] == "judge"]
    assert "secondhand" in proposals.details(world.db, p["id"])["rulings"][0]["justification"]


def test_reasoning_is_marked_deductive_or_inductive(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.run()
    steps = proposals.details(world.db, world.proposals()[0]["id"])["reasoning"]
    deduced = next(s for s in steps if s["kind"] == "deductive")
    assert "Nathaniel Hawthorne and Hannah Pell" in deduced["conclusion"] and deduced["holds"]
    assert any(s["kind"] == "inductive" for s in steps)


def test_an_interrogation_is_kept_and_its_quotes_are_checked(world: World) -> None:
    thomas(world)
    world.model.verdict |= {"questions": [
        {"question": "When was he born?", "answer": "In 1842.", "quote": "Born: 12 March 1842"},
        {"question": "Was he a sailor?", "answer": "Yes.", "quote": "a sailor of Salem"}]}
    world.record(*certificate())
    world.run()
    asked = proposals.details(world.db, world.proposals()[0]["id"])["evidence"][0]["interrogation"]
    assert [q["quote"] for q in asked] == ["Born: 12 March 1842", ""]


# Trees -----------------------------------------------------------------------------------


def test_only_the_active_tree_is_researched(world: World) -> None:
    first = thomas(world)
    other = world.person("Edith", "Marlowe", "F", "1850", "Dover, Kent", death="1920")
    with world.db.change("you", "tree", "x") as c:
        quiet = create(c, "Quiet", other, activate=False)
    assert [t.person_id for t in world.agent.targets()] == [first]
    with world.db.change("you", "tree", "x") as c:
        set_active(c, quiet)
    assert [t.person_id for t in world.agent.targets()] == [other]


def test_a_second_tree_reuses_parents_and_records_already_gathered(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.run()
    proposals.approve(world.db, world.proposals()[0]["id"])
    before = people(world)
    sister = world.person("Abigail", "Hawthorne", "F", "3 May 1846", "Millbrook, Ohio", death="1921", root=True)
    text, reading = certificate("Abigail", born="3 May 1846", made="9 June 1921")
    reading["people"][0]["sex"] = "F"
    world.record(text, reading)
    world.run()
    assert people(world) == before | {"Abigail Hawthorne"}  # no second Nathaniel or Hannah
    [p] = world.proposals()
    assert proposals.details(world.db, p["id"])["shared"] == ["Thomas Hawthorne"]
    assert len(members(world.db, sister)) == 4
    proposals.approve(world.db, p["id"], {"father_given": "Nathaniel", "mother_given": "Hannah"})
    assert people(world) == before | {"Abigail Hawthorne"}


def test_a_same_name_couple_elsewhere_is_not_joined(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.run()
    world.person("Abigail", "Hawthorne", "F", "3 May 1846", "Dover, Kent", death="1921", root=True)
    text, reading = certificate("Abigail", born="3 May 1846", place="Dover, Kent", made="9 June 1921")
    reading["people"][0]["sex"] = "F"
    world.record(text, reading)
    world.run()
    assert world.db.value("SELECT count(*) FROM person WHERE given = 'Nathaniel'") == 2


def test_an_item_found_for_one_person_is_not_downloaded_again_for_another(world: World) -> None:
    class Shelf(Connector):
        id, name, interval, same_for_everyone = "shelf", "Shelf", 1.0, True
        opened = 0

        def plan(self, person):
            return [Query(person.given, person.name, {})]

        def search(self, query):
            return [Lead("page-1", "Census page")]

        def fetch(self, lead, person):
            Shelf.opened += 1
            text, reading = certificate()
            return Found("Census page", text=text, reading={"transcription": text, **reading})

    thomas(world)
    world.registry.add(Shelf())
    world.run()
    world.person("Caleb", "Hawthorne", "M", "1850", "Millbrook, Ohio", death="1915", root=True)
    world.run()
    assert Shelf.opened == 1
    assert world.db.value("SELECT count(*) FROM lead WHERE artifact_id NOT NULL") > 1


# Artifacts and the action log --------------------------------------------------------------


def test_artifacts_are_stored_under_their_asset_id(world: World) -> None:
    from genealogy_agent.modeltest import CERTIFICATE, render

    with world.db.change("you", "artifact", "x") as c:
        doc, _ = world.library.add(c, render(CERTIFICATE), "Scan", original_name="IMG_1.jpg")
    a = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
    key = a["asset_id"]
    assert re.fullmatch(r"[0-9a-f-]{36}", key) and a["original_name"] == "IMG_1.jpg"
    assert a["file"] == f"originals/{key[:2]}/{key[2:4]}/{key}.jpg"
    assert world.library.thumbnail(a) and world.library.page_image(a, 1)
    made = world.library.folder / "thumbs" / key[:2] / key[2:4]
    assert {p.name for p in made.iterdir()} == {f"{key}_thumbnail.jpg", f"{key}_preview_1.jpg"}
    world.library.delete(a)
    assert not [p for p in world.library.folder.rglob("*") if p.is_file()]


def test_the_action_log_shows_requests_beneath_the_work_and_hides_keys(world: World) -> None:
    class Web(Connector):
        id, name, interval = "web", "Web", 1.0

        def plan(self, person):
            return [Query("good", "good", {}), Query("bad", "bad", {})]

        def search(self, query):
            self.secrets = {"key": "s3cret/key"}
            self.http.get("https://example.org/" + query.key, {"k": "s3cret/key", "q": "Thomas"})
            return []

    thomas(world)
    world.registry.add(Web(httpx.MockTransport(
        lambda r: httpx.Response(200 if "good" in r.url.path else 503, text="ok"))))
    world.run()
    log = world.agent.actions.recent()
    steps = {a["id"]: a for a in log if a["phase"] == "Discovery"}
    requests = [a for a in log if a["phase"] == "Request"]
    assert {a["status"] for a in requests} == {"success", "failed"} == {a["status"] for a in steps.values()}
    assert all(a["parent_id"] in steps for a in requests)
    assert "q=Thomas" in requests[0]["label"] and "s3cret" not in json.dumps(log)
    with pytest.raises(SourceError), world.agent.actions.run("Discovery", "x"):
        raise SourceError("down")
    with world.db.tx() as conn:
        conn.execute("INSERT INTO action (phase, label, status, started_at) VALUES ('x', 'x', 'running', '')")
    assert ActionLog(world.db).recent()[0]["status"] == "failed"  # left over from a stopped app


# Settings from .env ------------------------------------------------------------------------


def test_the_environment_wins_over_saved_settings_and_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    SettingsFile(path, env={}).update({"recheck_days": 12, "generations": 3})
    env = {"RECHECK_DAYS": "45", "WORK_TO": "", "WITHHOLD_LIVING": "false", "SOURCES_OFF": "wikitree, web",
           "MODEL_NAME": "llama", "MODEL_URL": "http://ollama:11434/v1", "MODEL_API_KEY": "k-env"}
    file = SettingsFile(path, env=env)
    s = file.get()
    assert (s.recheck_days, s.generations, s.work_to, s.withhold_living) == (45, 3, 24, False)
    assert s.reading_endpoint == s.judge_endpoint == "env/llama" and not s.endpoint("env").hosted
    assert not s.sources["wikitree"].enabled and file.env.fixed["recheck_days"] == "RECHECK_DAYS"
    file.update({"recheck_days": 99, "generations": 2, "endpoints": [e.model_dump() for e in s.endpoints]})
    assert (file.get().recheck_days, file.get().generations) == (45, 2)
    later = SettingsFile(path, env={}).get()  # the variables were removed again
    assert (later.recheck_days, later.generations, later.endpoints) == (12, 2, [])
    secrets = Secrets(Database(tmp_path / "x.sqlite3"), tmp_path / "key", env=env)
    assert secrets.get("endpoint:env") == "k-env" and "k-env" not in path.read_text()


def test_a_bad_variable_is_reported_and_skipped(tmp_path: Path) -> None:
    file = SettingsFile(tmp_path / "config.yaml",
                        env={"GENERATIONS": "ninety", "TZ": "Mars/Base", "OPEN_REQUESTS": "9"})
    assert (file.get().generations, file.get().timezone, file.get().open_requests) == (4, "UTC", 9)
    assert len(file.env.errors) == 2 and "GENERATIONS" in "".join(file.env.errors)


# Upgrading -------------------------------------------------------------------------------


def test_version_2_data_is_carried_over_and_can_still_be_undone(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA + "PRAGMA user_version = 1;")
    columns = "id, given, surname, sex, living, status, origin, notes, xref, created_at"
    for i, given in ((1, "Thomas"), (2, "Nathaniel")):
        old.execute(f"INSERT INTO person ({columns}) VALUES (?, ?, 'Hawthorne', 'M', 'no', 'confirmed', 'you', '', "
                    "NULL, ?)", (i, given, now()))
    old.row_factory = sqlite3.Row
    after = dict(old.execute("SELECT * FROM person WHERE id = 1").fetchone())
    gone = {**after, "id": 3, "given": "Gone"}
    old.execute("INSERT INTO parent_link (child_id, parent_id, role, status) VALUES (1, 2, 'father', 'confirmed')")
    old.execute("INSERT INTO kv VALUES ('root', '1')")
    for n, before, now_ in ((1, {**after, "given": "Tom"}, after), (2, gone, None)):
        old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (?, '', 'you', 'edit', 'Edited')", (n,))
        old.execute("INSERT INTO change (event_id, tbl, row_id, before, after) VALUES (?, 'person', ?, ?, ?)",
                    (n, before["id"], json.dumps(before), json.dumps(now_) if now_ else None))
    old.execute("INSERT INTO document (id, sha256, file, mime, title, kind, status, created_at) VALUES "
                "(7, 'aa11', 'aa/aa11.txt', 'text/plain', 'Bible page', 'record', 'read', '')")
    old.execute("INSERT INTO reading (document_id, reader, created_at) VALUES (7, 'you', '')")
    old.execute("INSERT INTO request (person_id, source, title, why, status, created_at) VALUES "
                "(1, 'familysearch', 'Parents of Thomas', 'x', 'nothing', '')")
    old.commit()
    old.close()
    (tmp_path / "documents" / "aa").mkdir(parents=True)
    (tmp_path / "documents" / "aa" / "aa11.txt").write_text("Thomas, born 1842")

    db = Database(path)
    library = Library(db, tmp_path / "library", old=tmp_path / "documents")
    artifact = db.one("SELECT * FROM artifact")
    assert library.text(artifact) == "Thomas, born 1842" and artifact["file"].startswith("originals/")
    assert not (tmp_path / "documents").exists()
    assert db.value("SELECT artifact_id FROM reading") == 7
    assert [s.person_id for s in slots(db, 1)] == [1, 2, None]
    assert db.one("SELECT * FROM tree")["name"] == "Thomas Hawthorne’s family"
    assert len({p["uid"] for p in db.all("SELECT uid FROM person")}) == 2
    assert list(tmp_path.glob(f"backups/*before-format-{SCHEMA_VERSION}*"))
    asked = db.one("SELECT * FROM request")
    assert (asked["source"], asked["key"], asked["status"]) == ("familysearch", "", "nothing")
    db.undo(1)
    db.undo(2)
    assert {p["given"] for p in db.all("SELECT given FROM person")} == {"Tom", "Nathaniel", "Gone"}
    with pytest.raises(UndoError):
        db.undo(1)
    assert Database(path).value("PRAGMA user_version") == SCHEMA_VERSION
    assert db.value("PRAGMA integrity_check") == "ok" and not db.all("PRAGMA foreign_key_check")

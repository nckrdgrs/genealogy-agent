"""Brothers and sisters: their records can name the parents, but never prove the link by themselves."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from conftest import World, certificate

from genealogy_agent import proposals, siblings
from genealogy_agent.connectors.base import Connector, Lead, Query
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.tree import known, parents


def thomas(world: World, born: str = "12 Mar 1842", died: str = "1910") -> int:
    return world.person("Thomas", "Hawthorne", "M", born, "Millbrook, Ohio", death=died, root=True)


def census(year: str = "1850") -> tuple:
    """A household with Thomas, 8, and Abigail, 4."""
    lines = ["Hawthorne, Nathaniel, head, 40", "Hawthorne, Thomas, son, 8", "Hawthorne, Abigail, daughter, 4"]
    people = [{"id": str(i), "given": line.split(", ")[1], "surname": "Hawthorne", "sex": "MMF"[i],
               "age": line.split(", ")[3], "quote": line} for i, line in enumerate(lines)]
    return f"{year} census, Millbrook, Ohio\n" + "\n".join(lines), {
        "record_type": "census", "record_date": year, "record_place": "Millbrook, Ohio", "people": people,
        "relations": [{"a": "0", "type": "parent_of", "b": str(i), "stated": True, "quote": lines[i]} for i in (1, 2)]}


def abigail(father: str = "Nathaniel Hawthorne", kind: str = "death") -> tuple:
    text, reading = certificate("Abigail", born="1846", father=father, made="9 June 1921", kind=kind)
    reading["people"][0]["sex"] = "F"
    return text, reading


def heard(world: World) -> list[str]:
    return [e["sibling"] for e in world.db.all("SELECT * FROM evidence ORDER BY sibling")]


def test_a_sisters_certificate_names_the_mother_but_justifies_nothing(world: World) -> None:
    child = thomas(world)
    world.record(*abigail(), title="Certificate")  # read first, before anyone knows who Abigail is
    world.record(*census(), title="1850 census")
    world.run()
    [p] = world.proposals()
    assert heard(world) == ["", "Abigail Hawthorne"]
    assert (p["mother_given"], p["mother_surname"], p["strength"]) == ("Hannah", "Pell", "probable")
    assert {k["strength"] for k in parents(world.db, child).values()} == {"probable"}
    facts = {f["date"] for f in world.db.all("SELECT * FROM fact WHERE person_id = ?", child)}
    assert not facts & {"1846", "9 June 1921"}  # her dates are not his
    assert world.db.value("SELECT count(*) FROM person WHERE given = 'Abigail'") == 0
    judged = [x for purpose, x, _ in world.model.prompts if purpose == "judge" and x.startswith("The matter")][-1]
    assert "This is about Abigail Hawthorne, a sibling of Thomas Hawthorne." in judged
    checked = [x for purpose, x, _ in world.model.prompts if purpose == "check"][-1]
    assert "Name: Abigail Hawthorne" in checked and "Sibling: Thomas Hawthorne, born 1842" in checked


def test_a_same_name_sibling_with_other_parents_starts_no_rival_claim(world: World) -> None:
    thomas(world)
    world.record(*census())
    world.record(*abigail("Amos Hawthorne"))
    world.run()
    [p] = world.proposals()
    assert proposals.named(p) == "Nathaniel Hawthorne" and heard(world) == [""] and p["conflicts"] == "[]"


def test_a_sibling_does_not_revive_a_claim_you_denied(world: World) -> None:
    child = thomas(world)
    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
    father = world.person("Nathaniel", "Hawthorne", "M")
    for pid in (child, sister):
        world.parent(pid, father, "father")
    world.record(*abigail())
    world.run()
    [p] = world.proposals()  # a sibling from the tree may open the first claim
    assert heard(world) == ["Abigail Hawthorne"] and p["strength"] == "probable"
    proposals.deny(world.db, p["id"])
    world.record(*abigail(kind="probate"))
    world.run()
    assert not world.proposals()


def test_correcting_the_record_that_made_them_siblings_withdraws_the_testimony(world: World) -> None:
    thomas(world)
    doc = world.record(*census())
    world.record(*abigail())
    world.run()
    assert heard(world) == ["", "Abigail Hawthorne"]
    with world.db.change("you", "check", "Checked") as c:
        proposals.withdraw_reading(world.db, c, world.db.value("SELECT id FROM reading WHERE artifact_id = ?", doc))
    world.run()
    assert heard(world) == [] and not world.proposals()


def test_testimony_comes_and_goes_with_the_link_that_makes_them_siblings(world: World) -> None:
    child = thomas(world)
    world.record(*abigail())
    world.run()
    assert heard(world) == []  # nobody knows who Abigail is
    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
    father = world.person("Nathaniel", "Hawthorne", "M")
    for pid in (child, sister):
        world.parent(pid, father, "father")
    world.run()
    assert heard(world) == ["Abigail Hawthorne"]
    with world.db.change("you", "edit", "Removed") as c:
        c.delete("parent_link", world.db.value("SELECT id FROM parent_link WHERE child_id = ?", sister))
    world.run()
    assert heard(world) == [] and not world.proposals()


def test_the_persons_own_certificate_outranks_a_half_sisters(world: World) -> None:
    child = thomas(world)
    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
    father = world.person("Nathaniel", "Hawthorne", "M")
    for pid in (child, sister):
        world.parent(pid, father, "father")
    world.record(*abigail())
    world.run()
    assert parents(world.db, child)["mother"]["strength"] == "probable"
    world.record(*certificate(mother="Ruth Dale"))
    world.run()
    mother = parents(world.db, child)["mother"]
    assert mother["strength"] == "probable"
    assert world.db.value("SELECT given FROM person WHERE id = ?", mother["parent_id"]) == "Ruth"
    assert [(proposals.named(p), p["strength"], p["placed"]) for p in world.proposals()] == [
        ("Nathaniel Hawthorne and Hannah Pell", "possible", 0), ("Nathaniel Hawthorne and Ruth Dale", "probable", 1)]


def test_a_sibling_who_cannot_be_found_any_more_is_treated_as_living(world: World) -> None:
    thomas(world)
    world.record(*census())
    world.record(*abigail())
    world.run()
    assert not [x for *_, x in world.model.prompts if x]
    with world.db.tx() as conn:
        conn.execute("UPDATE evidence SET sibling = 'Someone Else' WHERE sibling != ''")
    [claim] = world.proposals()
    world.model.prompts.clear()
    world.agent._rule(claim)
    assert [private for *_, private in world.model.prompts] == [True]


def test_testimony_from_before_the_upgrade_can_still_be_restored(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for _, upgrade in MIGRATIONS[:2]:
        upgrade(old)
    old.execute("PRAGMA user_version = 3")
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', '')")
    old.execute("INSERT INTO artifact (id, asset_id, sha256, file, mime, title, kind, status, created_at) "
                "VALUES (1, 'a', 's', 'f', 'text/plain', 'Will', 'record', 'read', '')")
    old.execute("INSERT INTO reading (id, artifact_id, reader, created_at) VALUES (1, 1, 'm', '')")
    old.execute("INSERT INTO record_person (id, reading_id, given) VALUES (1, 1, 'Thomas')")
    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (3, 1, 'possible', '')")
    old.execute("INSERT INTO evidence (id, proposal_id, reading_id, child_rp, stated, supports, against, verdict) "
                "VALUES (4, 3, 1, 1, 1, '[]', '[]', 'yes')")
    old.row_factory = sqlite3.Row
    before = json.dumps(dict(old.execute("SELECT * FROM evidence").fetchone()))
    old.execute("DELETE FROM evidence")
    old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (1, '', 'you', 'edit', 'Deleted the will')")
    old.execute("INSERT INTO change (event_id, tbl, row_id, before) VALUES (1, 'evidence', 4, ?)", (before,))
    old.execute("COMMIT")
    old.close()
    db = Database(path)
    db.undo(1)
    assert db.one("SELECT * FROM evidence")["sibling"] == ""


class Shelf(Connector):
    id, name, interval = "shelf", "Shelf", 1.0

    def __init__(self) -> None:
        super().__init__()
        self.searched: list[str] = []
        self.opened: list[str] = []

    def plan(self, person):
        return [Query(f"{person.given}-{n}", person.name, {"name": person.given}) for n in range(3)]

    def search(self, query):
        self.searched.append(query.params["name"])
        return [Lead(query.key, "Notice")] if query.params["name"] == "Abigail" else []

    def fetch(self, lead, person):
        self.opened.append(person.given)
        return None


def test_siblings_are_searched_for_after_the_person(world: World) -> None:
    child = thomas(world)
    shelf = Shelf()
    world.registry.add(shelf)
    world.registry.connectors["familysearch"].enabled_by_default = True
    world.record(*census())
    world.run()
    mine = [x for x in shelf.searched if x != "Nathaniel"]
    assert mine == ["Thomas"] * 3 + ["Abigail"] * 2 and shelf.opened == ["Abigail"] * 2
    world.run()
    assert len([x for x in shelf.searched if x == "Abigail"]) == 2  # dead ends are not repeated
    asked = [r["title"] for r in world.db.all("SELECT * FROM request WHERE person_id = ? ORDER BY id", child)]
    assert asked == ["Parents of Thomas Hawthorne", "Parents of Abigail Hawthorne, sibling of Thomas Hawthorne"]


def test_a_sibling_who_may_be_living_is_never_searched_for(world: World) -> None:
    child = thomas(world, "1942", "1980")
    shelf = Shelf()
    world.registry.add(shelf)
    world.registry.connectors["familysearch"].enabled_by_default = True
    world.record(*census("1950"))
    world.run()
    [sister] = siblings.find(world.db, known(world.db, child))
    assert sister.living and "Abigail" not in shelf.searched
    assert not world.db.one("SELECT 1 FROM request WHERE title LIKE '%Abigail%'")

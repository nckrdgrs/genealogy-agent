"""Addresses name people, records, trees and prepared searches by their full ID, never by a row number."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from test_app import client, inside, start  # noqa: F401

from genealogy_agent.db import SCHEMA, Database, insert
from genealogy_agent.migrations import MIGRATIONS

STATIC = Path(__file__).parents[1] / "genealogy_agent" / "static"


@pytest.fixture
def plain(inside: TestClient) -> TestClient:  # noqa: F811
    """The same app, asked without the help that turns numbers into IDs."""
    start(inside)
    inside.post("/api/artifacts", files={"files": ("will.txt", b"The will of Thomas Hawthorne", "text/plain")})
    with inside.app.state.services.db.tx() as conn:  # type: ignore[attr-defined]
        insert(conn, "request", person_id=1, source="familysearch", title="Parents", why="", created_at="")
    return TestClient(inside.app, headers=inside.headers, cookies=inside.cookies)


ASKED = [("person", "/api/person/{}"), ("person", "/api/case/{}"), ("person", "/api/questions/{}"),
         ("person", "/api/leads/{}"), ("person", "/api/trail?person_id={}"), ("person", "/api/actions?person_id={}"),
         ("person", "/api/queue?person_id={}"), ("artifact", "/api/artifact/{}"), ("artifact", "/api/artifact/{}/file"),
         ("artifact", "/api/artifact/{}/people"), ("tree", "/api/tree/{}"), ("tree", "/api/export?tree_id={}"),
         ("request", "/api/request/{}")]


@pytest.mark.parametrize(("table", "address"), ASKED)
def test_the_full_id_opens_and_the_number_does_not(plain: TestClient, table: str, address: str) -> None:
    db = plain.app.state.services.db  # type: ignore[attr-defined]
    full = db.value(f"SELECT {'asset_id' if table == 'artifact' else 'uid'} FROM {table} WHERE id = 1")
    assert str(UUID(full)) == full
    assert plain.get(address.format(full)).status_code == 200
    assert plain.get(address.format(1)).status_code == 404


def test_answers_carry_the_ids_that_pages_link_by(plain: TestClient) -> None:
    [tree] = plain.get("/api/trees").json()
    page = plain.get(f"/api/tree/{tree['treeId']}").json()
    person = page["people"][0]["personId"]
    assert page["tree"]["treeId"] == tree["treeId"]
    [searched] = plain.get("/api/leads").json()
    assert searched["personId"] == person
    assert UUID(plain.get(f"/api/leads/{person}").json()["requests"][0]["requestId"])
    [record] = plain.get("/api/artifacts").json()
    assert plain.get(f"/api/artifact/{record['assetId']}").json()["assetId"] == record["assetId"]
    assert [x["personId"] for x in plain.get("/api/trail").json()["people"]] == [person]


def test_no_page_puts_a_row_number_in_an_address() -> None:
    # What follows these in an address must be the full ID, whichever file builds it.
    places = r'(?:#/(?:person|case|log|tree|start/root|leads/person|artifacts/(?:item|again|paste/\w+))/|' \
             r'(?<![\w#/])(?:person|case|questions|leads|artifact|tree|request)/|/api/artifact/)'
    found = []
    for file in sorted(STATIC.glob("*.js")):
        for given in re.findall(places + r'(?:\$\{([^}]*)\}|" \+ ([\w.]+))', file.read_text()):
            name = next(x for x in given if x)
            if not re.search(r"(personId|childId|caseId|assetId|treeId|requestId)$", name):
                found.append((file.name, name))
    # Names for an ID that came from the address, or from an answer that holds nothing else.
    assert {name for _, name in found} <= {"id", "tid", "who", "stored", "artifact", "e.target.value",
                                          "encodeURIComponent"}, found


def test_trees_and_searches_from_before_get_an_id(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    for number, upgrade in MIGRATIONS:
        if number < 28:
            upgrade(old)
    old.execute("INSERT INTO person (id, uid, status, origin, created_at) VALUES (1, 'p', 'confirmed', 'you', '')")
    old.executemany("INSERT INTO tree (name, root_id, created_at) VALUES (?, 1, '')", [("A",), ("B",)])
    old.executemany("INSERT INTO request (person_id, source, title, why, created_at) VALUES (1, ?, 'T', '', '')",
                    [("a",), ("b",)])
    old.execute("PRAGMA user_version = 27")
    old.close()
    db = Database(path)
    for table in ("tree", "request"):
        assert len({UUID(r["uid"]) for r in db.all(f"SELECT uid FROM {table}")}) == 2

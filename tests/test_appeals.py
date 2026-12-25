"""Appeals: hearing a claim again on the same testimony."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate

from genealogy_agent import court, proposals
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.llm import ModelError, NotAvailable
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.proposals import DecisionError
from genealogy_agent.tree import known, parents

LEAD = {"record": "obituary", "who": "father", "from": 1875, "to": 1880, "place": "Ohio", "why": "It lists children."}
THIN = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin."}


def old_case(world: World, given: str = "Thomas") -> tuple[int, int]:
    """A person and a claim ruled insufficient before the judge could name records."""
    child = world.person(given, "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", death="1910", root=True)
    world.model.ruling = THIN
    world.record(*certificate(given, kind="obituary"), kind="newspaper")
    world.run()
    claim = world.db.value("SELECT id FROM proposal WHERE child_id = ?", child)
    with world.db.tx() as conn:
        conn.execute("UPDATE ruling SET edition = 0")
    return child, claim


def asked(world: World) -> list[str]:
    return [prompt for purpose, prompt, _ in world.model.prompts if purpose == "judge"]


def rulings(world: World, claim: int) -> list[dict[str, Any]]:
    return proposals.details(world.db, claim)["rulings"]


def test_an_appeal_brings_a_new_ruling_that_can_name_records(world: World) -> None:
    child, claim = old_case(world)
    assert proposals.wanted(world.db, known(world.db, child)) == []
    world.model.ruling = {**THIN, "justification": "Still thin.", "leads": [LEAD]}
    proposals.appeal(world.db, claim, "The farm was in his father's name.")
    [first] = rulings(world, claim)
    assert first["standing"]  # until the appeal is heard
    world.run()
    new, earlier = rulings(world, claim)
    assert new["standing"] and new["on_appeal"] and new["grounds"] == "The farm was in his father's name."
    assert earlier["justification"] == "Too thin." and not earlier["on_appeal"]
    assert [w.record for w in proposals.wanted(world.db, known(world.db, child))] == ["obituary"]
    assert "<argument>\nThe farm was in his father's name.\n</argument>" in asked(world)[1]
    assert "Too thin." not in asked(world)[1] and "<argument>" not in asked(world)[0]
    world.run()
    assert len(asked(world)) == 2  # heard once


def test_an_appeal_can_take_a_claim_out_of_the_tree_but_never_an_approved_one(world: World) -> None:
    child, claim = old_case(world)
    assert "father" in parents(world.db, child)
    world.model.ruling = {"ruling": "not justified", "justification": "Another Thomas."}
    proposals.appeal(world.db, claim)
    world.run()
    assert not parents(world.db, child)
    proposals.approve(world.db, claim)
    before = dict(world.db.one("SELECT * FROM proposal WHERE id = ?", claim))
    proposals.appeal(world.db, claim)
    world.run()
    assert len(rulings(world, claim)) == 3 and parents(world.db, child)["father"]["status"] == "confirmed"
    assert dict(world.db.one("SELECT * FROM proposal WHERE id = ?", claim)) == before
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'approve'"))  # still possible afterwards


def test_a_denied_claim_is_not_heard_until_the_denial_is_undone(world: World) -> None:
    _, claim = old_case(world)
    proposals.appeal(world.db, claim)
    proposals.deny(world.db, claim)
    world.run()
    assert len(asked(world)) == 1
    world.db.undo(world.db.value("SELECT max(id) FROM event WHERE kind = 'deny'"))
    world.run()
    assert len(asked(world)) == 2 and rulings(world, claim)[0]["on_appeal"]
    proposals.deny(world.db, claim)
    with pytest.raises(DecisionError, match="closed"):
        proposals.appeal(world.db, claim)


def test_an_appeal_waits_for_a_judge_and_never_falls_back_to_the_rules(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _, claim = old_case(world)

    def refuse(purpose: str, **_: Any) -> None:
        raise NotAvailable("The monthly spending limit has been reached.")

    proposals.appeal(world.db, claim)
    with monkeypatch.context() as m:
        m.setattr(world.model, "check", refuse)
        world.run()
        assert "spending limit" in world.agent.blockers["appeals"]
        assert proposals.open_appeal(world.db, claim) and len(rulings(world, claim)) == 1
    world.run()
    assert "appeals" not in world.agent.blockers and rulings(world, claim)[0]["on_appeal"]


def test_an_appeal_the_judge_cannot_answer_is_dismissed_and_the_ruling_stands(world: World) -> None:
    _, claim = old_case(world)
    proposals.appeal(world.db, claim)
    world.model.error = ModelError("It did not reply with usable JSON.")
    world.run()
    shown = proposals.details(world.db, claim)
    assert shown["appeal"]["status"] == "dismissed" and shown["appeal"]["outcome"] == str(world.model.error)
    assert [r["standing"] for r in shown["rulings"]] == [True]


def test_an_appeal_withdrawn_while_the_judge_is_thinking_changes_nothing(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _, claim = old_case(world)
    proposals.appeal(world.db, claim)
    ask = world.model.ask

    def withdraw(*args: Any, **kw: Any) -> dict[str, Any]:
        proposals.withdraw_appeals(world.db, proposals.appealed(world.db))
        return ask(*args, **kw)

    monkeypatch.setattr(world.model, "ask", withdraw)
    world.run()
    assert len(rulings(world, claim)) == 1 and not proposals.appealed(world.db)


def test_what_cannot_be_appealed(world: World) -> None:
    _, claim = old_case(world)
    proposals.appeal(world.db, claim)
    with pytest.raises(DecisionError, match="already waiting"):
        proposals.appeal(world.db, claim)
    world.person("Edith", "Marlowe", "F", "1850", "Dover, Kent", death="1920", root=True)
    text, reading = certificate("Edith", "Marlowe", "1850", "Dover, Kent", "Amos Marlowe", kind="family tree")
    reading["people"][0]["sex"] = "F"
    world.record(text, reading, kind="clue")
    world.run()
    [p] = [p for p in world.proposals() if p["father_given"] == "Amos"]
    with pytest.raises(DecisionError, match="hearsay"):
        proposals.appeal(world.db, p["id"])


def test_older_rulings_are_appealed_together_and_settled_ones_left_alone(world: World) -> None:
    first, claim = old_case(world)
    second, other = old_case(world, "Caleb")
    assert [p["id"] for p in proposals.older(world.db, {second})] == [other]
    assert proposals.appeal_older(world.db) == 2 and proposals.appeal_older(world.db) == 0
    world.run()  # both are heard, though only the second tree is active
    assert all(rulings(world, x)[0]["on_appeal"] for x in (claim, other))
    assert proposals.older(world.db) == [] and not proposals.appealed(world.db)
    with world.db.tx() as conn:
        conn.execute("UPDATE ruling SET edition = 0")
        conn.execute("UPDATE proposal SET strength = 'proven' WHERE id = ?", (claim,))
    assert [p["id"] for p in proposals.older(world.db)] == [other]


def test_a_deleted_person_comes_back_with_their_appeals(world: World) -> None:
    child, claim = old_case(world)
    proposals.appeal(world.db, claim)
    with world.db.change("you", "edit", "Deleted Thomas") as c:
        c.delete_person(child)
    world.db.undo(c.event_id)
    assert proposals.open_appeal(world.db, claim)


def test_only_rulings_from_before_the_judge_named_records_count_as_older(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    old.execute("BEGIN")
    for number, upgrade in MIGRATIONS[:3]:
        upgrade(old)
        old.execute(f"PRAGMA user_version = {number}")
    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', '')")
    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (1, 1, 'possible', '')")
    for leads in ("[]", '[{"record": "death"}]'):
        old.execute("INSERT INTO ruling (proposal_id, docket, verdict, justification, judge, created_at, leads) "
                    "VALUES (1, 'd', 'insufficient', 'j', 'm', '', ?)", (leads,))
    old.execute("COMMIT")
    old.close()
    assert [r["edition"] for r in Database(path).all("SELECT * FROM ruling ORDER BY id")] == [0, court.EDITION]

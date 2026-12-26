"""New evidence against parents the user approved."""

from __future__ import annotations

import pytest
from conftest import World, certificate

from genealogy_agent import proposals, reopen
from genealogy_agent.proposals import DecisionError
from genealogy_agent.tree import parents


def approved(world: World) -> int:
    """Thomas, whose parents were approved on a baptism."""
    pid = world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", "1910", root=True)
    world.record(*certificate(kind="baptism", made="1842"), title="Baptism")
    world.run()
    proposals.approve(world.db, world.proposals()[0]["id"])
    return pid


def rival(world: World) -> None:
    text, reading = certificate(kind="marriage", made="1865", father="Silas Hawthorne", mother="Ruth Cole")
    world.record("Marriage license, book 4, page 17.\n" + text, reading, title="Marriage")
    world.run()


def said(world: World) -> list[str]:
    return [r["message"] for r in world.db.all("SELECT message FROM event WHERE kind = 'doubt'")]


def test_an_approval_nothing_speaks_against_is_left_alone(world: World) -> None:
    approved(world)
    world.record(*certificate(kind="census", made="1850"))
    world.run()
    assert not reopen.waiting(world.db) and not said(world)
    with pytest.raises(DecisionError):
        reopen.reopen(world.db, 1)


def test_a_better_record_of_other_parents_raises_a_doubt_and_changes_nothing(world: World) -> None:
    pid = approved(world)
    before = [dict(x) for x in parents(world.db, pid).values()]
    rival(world)
    assert reopen.waiting(world.db) == [pid]
    assert "Marriage names Silas Hawthorne and Ruth Cole as the parents." in reopen.standing(world.db, 1)["reasons"][0]
    assert [dict(x) for x in parents(world.db, pid).values()] == before and len(said(world)) == 1


def test_kept_means_the_same_is_not_asked_again_but_something_new_is(world: World) -> None:
    pid = approved(world)
    rival(world)
    reopen.keep(world.db, 1)
    world.run()
    assert not reopen.waiting(world.db) and parents(world.db, pid)["father"]["status"] == "confirmed"
    text, reading = certificate(kind="death", father="Silas Hawthorne", mother="Ruth Cole")
    world.record("A certificate of the county.\n" + text, reading, title="Death")
    world.run()
    assert reopen.waiting(world.db) == [pid] and "Marriage and Death" in reopen.standing(world.db, 1)["reasons"][0]


def test_reopened_the_case_is_heard_and_decided_anew(world: World) -> None:
    pid = approved(world)
    rival(world)
    reopen.reopen(world.db, 1)
    links = parents(world.db, pid)
    assert {x["status"] for x in links.values()} == {"provisional"} and not reopen.waiting(world.db)
    assert [p["id"] for p in world.proposals()] == [1, 2]
    world.run()
    proposals.approve(world.db, 2, replace=True)
    father = world.db.one("SELECT * FROM person WHERE id = ?", parents(world.db, pid)["father"]["parent_id"])
    assert (father["given"], father["status"]) == ("Silas", "confirmed")
    world.run()
    assert not reopen.waiting(world.db)


def test_reopening_can_be_undone(world: World) -> None:
    pid = approved(world)
    rival(world)
    reopen.reopen(world.db, 1)
    world.db.undo(world.db.value("SELECT id FROM event WHERE kind = 'reopen'"))
    assert {x["status"] for x in parents(world.db, pid).values()} == {"confirmed"}
    world.run()
    assert reopen.waiting(world.db) == [pid]


def test_an_approved_grandparent_is_not_lost_with_a_reopened_parent(world: World) -> None:
    pid = approved(world)
    father = parents(world.db, pid)["father"]["parent_id"]
    world.parent(father, world.person("Amos", "Hawthorne", "M"), "father", "confirmed")
    rival(world)
    reopen.reopen(world.db, 1)
    assert world.db.value("SELECT status FROM person WHERE id = ?", father) == "confirmed"
    proposals.deny(world.db, 1)
    assert parents(world.db, father)["father"]


def test_losing_the_records_it_rested_on_raises_a_doubt(world: World) -> None:
    pid = approved(world)
    world.model.verdict = {**world.model.verdict, "same_person": "no"}
    with world.db.change("you", "edit", "Corrected") as c:
        proposals.withdraw_reading(world.db, c, 1)
    world.run()
    assert reopen.waiting(world.db) == [pid]
    assert reopen.standing(world.db, 1)["reasons"][0].startswith("No record speaks for this any more.")


def test_an_appeal_that_goes_against_it_raises_a_doubt(world: World) -> None:
    pid = approved(world)
    proposals.appeal(world.db, 1, "The town is wrong.")
    world.model.ruling = {"ruling": "not justified", "justification": "It is another Thomas."}
    world.run()
    assert reopen.waiting(world.db) == [pid]
    assert "another Thomas" in reopen.standing(world.db, 1)["reasons"][0]

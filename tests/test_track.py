"""What your decisions say about the judge."""

from __future__ import annotations

from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import proposals, track


def decide(world: World, verdict: str, approve: bool, kind: str = "death") -> None:
    """One person, one certificate, one ruling, one decision."""
    n = world.db.value("SELECT count(*) FROM proposal")
    name = ["Asa", "Bram", "Cyrus", "Dorcas", "Ephraim", "Festus"][n]
    surname = f"Hawthorne{chr(97 + n) * 4}"
    person = world.person(name, surname, birth="12 March 1842", place="Millbrook, Ohio", root=True)
    world.model.ruling = {**world.model.ruling, "ruling": verdict}
    world.record(*certificate(name=name, surname=surname, kind=kind))
    world.run()
    [claim] = [p for p in world.proposals() if p["child_id"] == person]
    (proposals.approve if approve else proposals.deny)(world.db, claim["id"])


def test_agreement_is_counted_by_judge_and_record_type(world: World) -> None:
    decide(world, "justified", True)
    decide(world, "justified", False)
    decide(world, "not justified", True, "marriage")
    decide(world, "insufficient", True, "marriage")
    found = track.summary(world.db)
    [judge] = found["judges"]
    assert (judge["name"], judge["decided"], judge["agreed"], judge["too_easy"], judge["too_strict"], judge["open"]) \
        == ("fake-judge", 4, 1, 1, 1, 1)
    assert [(r["name"], r["decided"]) for r in found["records"]] == [("death", 2), ("marriage", 2)]


def test_a_judge_you_often_overrule_is_shaky_on_those_records(world: World) -> None:
    for _ in range(3):
        assert not track.shaky(world.db, "fake-judge")
        decide(world, "justified", False)
    assert track.shaky(world.db, "fake-judge") and track.shaky(world.db, "fake-judge", ["death"])
    assert not track.shaky(world.db, "fake-judge", ["marriage"]) and not track.shaky(world.db, "another")


def test_nothing_decided_says_nothing(world: World) -> None:
    thomas(world)
    assert track.summary(world.db) == {"judges": [], "records": []}

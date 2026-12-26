"""The loop itself: nothing it meets may stop it, and it spends its time where it helps most."""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import World, certificate
from test_agent import thomas

from genealogy_agent import agent, leads, proposals, strategy
from genealogy_agent.connectors.base import Connector, Found, Lead, Query, SourceError
from genealogy_agent.db import SCHEMA, Database
from genealogy_agent.health import Health
from genealogy_agent.llm import ModelError, NotAvailable, _explain
from genealogy_agent.migrations import MIGRATIONS
from genealogy_agent.settings import Endpoint, Settings
from genealogy_agent.tree import known


def only(world: World, purpose: str, error: Exception | None) -> None:
    """Make one job of the model fail, or work again."""
    ask = type(world.model).ask.__get__(world.model)

    def answer(asked, *args, **more):
        if error and asked == purpose:
            raise error
        return ask(asked, *args, **more)

    world.model.ask = answer


# Failures ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("status", "body", "waits"), [
    (401, "", True), (403, "", True), (404, "", True), (402, "", True), (500, "", True), (429, "", True),
    (400, "Your credit balance is too low", True), (400, "image too large", False),
    (403, "Your input was flagged by moderation", False)])
def test_trouble_with_the_endpoint_is_told_from_trouble_with_the_request(status: int, body: str, waits: bool) -> None:
    chosen = Settings.model_validate({"endpoints": [{"id": "x", "name": "X", "base_url": "http://x/v1", "models": [
        {"name": "m"}]}]}).chosen("x/m")
    assert _explain(status, body, chosen).temporary is waits


def test_health_blames_the_work_only_when_other_work_succeeds(world: World) -> None:
    health = Health(lambda: world.time)
    for _ in range(9):
        assert not health.failed("a", "bad")
    assert not health.ready("a") and health.ready("b")
    world.time += timedelta(hours=1)
    assert health.ready("a") and health.resting("bad")  # so that other work goes first
    health.worked("a", "good")
    assert health.failed("a", "bad")


def test_a_record_that_brings_the_endpoint_down_does_not_block_the_others(world: World) -> None:
    thomas(world)
    poison = world.record("Unreadable", {}, title="Poison")
    good = world.record(*certificate())
    world.model.readings.pop(0)
    ask = world.model.ask

    def answer(purpose, system, prompt, *args, **more):
        if purpose == "read" and "Poison" in prompt:
            raise ModelError("X answered with error 500.", temporary=True)
        return ask(purpose, system, prompt, *args, **more)

    world.model.ask = answer
    for _ in range(8):
        world.run()
        world.time += timedelta(hours=3)
    status = {r["id"]: r["status"] for r in world.db.all("SELECT * FROM artifact")}
    assert status == {poison: "failed", good: "read"}
    assert "Nathaniel Hawthorne" in {f"{p['given']} {p['surname']}" for p in world.db.all("SELECT * FROM person")}


def test_an_unforeseen_failure_sets_one_record_aside_and_the_rest_goes_on(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    first = world.record("Unrelated", {"record_type": "other"})
    world.record(*certificate())
    compare = agent.compare
    broken = [True]

    def flaky(db, reading, person):
        if broken[0] and reading["artifact_id"] == first:
            raise ValueError("a surprise")
        return compare(db, reading, person)

    monkeypatch.setattr(agent, "compare", flaky)
    world.run()
    assert len(world.proposals()) == 1
    assert world.db.value("SELECT count(*) FROM event WHERE message LIKE '%ValueError%'") == 3  # once for each person
    broken[0] = False
    world.time += timedelta(hours=2)
    world.run()
    assert world.db.value("SELECT count(*) FROM comparison") == 6


def test_a_full_disk_stops_everything_instead(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(world.agent, "_compare_one", full)
    full.__name__ = "_compare_one"
    with pytest.raises(sqlite3.OperationalError):
        world.agent.step()


def test_one_endpoint_that_is_down_leaves_the_others_working(world: World) -> None:
    def config(s) -> None:
        s.update(endpoints=[{"id": x, "name": x, "base_url": f"http://{x}/v1", "models": [{"name": "m"}]}
                            for x in ("reader", "thinker")], reading_endpoint="reader/m",
                 reasoning_endpoint="thinker/m")

    thomas(world)
    data: dict = {}
    config(data)
    settings = Settings.model_validate(data)
    world.settings.get = lambda: settings  # type: ignore[method-assign]
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    only(world, "read", ModelError("reader is down", temporary=True))
    world.record(*certificate(made="5 May 1911"))
    with world.db.tx() as conn:
        conn.execute("DELETE FROM ruling")
    world.run()
    assert list(world.agent.blockers) == ["model reader/m"]
    assert proposals.standing_ruling(world.db, world.db.one("SELECT * FROM proposal WHERE id = ?", claim["id"]))


def test_an_answer_that_does_not_fit_is_asked_for_one_page_at_a_time(world: World) -> None:
    thomas(world)
    doc = world.record("A long file", {})
    world.model.readings.clear()
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET pages = 3 WHERE id = ?", (doc,))
    seen = []

    def read(model, library, d, first, last, *, endpoint_id="", problem="", lessons=""):
        seen.append((first, last))
        if last > first:
            raise ModelError("ran out of room", too_long=True)
        return agent.Reading(transcription=f"Page {first}")

    world_read, agent.read = agent.read, read
    try:
        world.run()
    finally:
        agent.read = world_read
    assert seen == [(1, 3), (1, 1), (2, 2), (3, 3)]
    assert world.db.value("SELECT status FROM artifact") == "read"


def test_a_failed_deposition_is_told_what_was_wrong(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    world.record(text, {**reading, "people": "none"})
    world.model.readings.append({"transcription": text, **reading})
    world.run()
    asked = [p for purpose, p, _ in world.model.prompts if purpose == "read"]
    assert "could not be used" not in asked[0] and "not in the expected form (at people)" in asked[1]
    assert len(world.proposals()) == 1


def test_testimony_heard_without_a_model_is_interrogated_and_judged_later(world: World) -> None:
    thomas(world)
    check = type(world.model).check.__get__(world.model)

    def barred(purpose, **more):
        if purpose != "read":
            raise NotAvailable("The monthly spending limit has been reached.")
        return check(purpose, **more)

    world.model.check = barred
    only(world, "read", None)
    ask = world.model.ask

    def refuse(purpose, *args, **more):
        world.model.check(purpose)
        return ask(purpose, *args, **more)

    world.model.ask = refuse
    world.record(*certificate())
    world.run()
    assert world.db.value("SELECT verdict FROM evidence") == "not asked"
    assert [r["judge"] for r in world.db.all("SELECT * FROM ruling")] == ["The rules of evidence"]
    world.model.check = check
    world.time += timedelta(hours=2)
    world.run()
    assert world.db.value("SELECT verdict FROM evidence") == "yes"
    assert world.db.value("SELECT judge FROM ruling ORDER BY id DESC") == "fake-judge"
    assert world.proposals()[0]["strength"] == "proven"


def test_a_late_interrogation_can_find_a_stranger(world: World) -> None:
    thomas(world)
    only(world, "check", ModelError("no usable JSON"))
    world.record(*certificate())
    world.run()
    assert len(world.proposals()) == 1
    only(world, "check", None)
    world.model.verdict = {"same_person": "no", "argument": "A different man."}
    world.time += timedelta(hours=2)
    world.run()
    assert not world.proposals() and world.db.value("SELECT outcome FROM comparison") == "different"


# Order --------------------------------------------------------------------------------------


class Shelf(Connector):
    id, name, interval = "shelf", "Shelf", 1.0

    def __init__(self, found: dict[str, list[Lead]] | None = None) -> None:
        super().__init__()
        self.found, self.searched, self.opened = found or {}, [], []
        self.broken: set[str] = set()

    def plan(self, person):
        return [Query(f"{person.name} {n}", f"{person.name} {n}", {}) for n in range(2)]

    def search(self, query):
        self.searched.append(query.key)
        if query.key in self.broken:
            raise SourceError("timed out")
        return self.found.get(query.key, [])

    def fetch(self, lead, person):
        self.opened.append(lead.external_id)
        return Found(lead.title, text=f"Nothing of use in {lead.external_id}.",
                     reading={"transcription": f"Nothing of use in {lead.external_id}."})


def test_a_pile_of_records_does_not_hold_up_the_searches(world: World) -> None:
    thomas(world)
    shelf = Shelf()
    world.registry.add(shelf)
    for n in range(12):
        world.record(f"Page {n}", {"record_type": "other"})
    for _ in range(agent.READS_IN_A_ROW + 1):
        world.agent.step()
    assert len(shelf.searched) == 1
    world.run()
    assert not world.db.one("SELECT 1 FROM artifact WHERE status = 'new'")


def test_a_short_record_is_read_before_a_long_file(world: World) -> None:
    thomas(world)
    long, short = world.record("Long", {}), world.record("Short", {})
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET pages = 90 WHERE id = ?", (long,))
    world.agent.step()
    assert world.db.value("SELECT artifact_id FROM reading") == short


def test_the_lead_that_looks_like_the_person_is_opened_first(world: World) -> None:
    person = known(world.db, thomas(world))
    assert leads.fit(person, "Obituary of Thos. Hawthorne", "Millbrook, 1910") > leads.fit(
        person, "Hawthorne family", "") > leads.fit(person, "Town council minutes", "1955")
    shelf = Shelf({"Thomas Hawthorne 0": [Lead("dull", "Town council"), Lead("good", "Death of Thomas Hawthorne")]})
    world.registry.add(shelf)
    world.run()
    assert shelf.opened == ["good", "dull"]


def test_a_search_that_led_to_strangers_gives_way_to_fresh_searches(world: World) -> None:
    thomas(world)
    shelf = Shelf({"Thomas Hawthorne 0": [Lead(str(n), "Page") for n in range(5)]})
    world.registry.add(shelf)
    for _ in range(4):
        world.agent.step()
        world.time += timedelta(seconds=10)
    assert shelf.opened == ["0", "1", "2"]
    world.agent.step()
    assert shelf.searched[1:] == ["Thomas Hawthorne 1"]
    world.time += timedelta(seconds=10)
    world.run()
    assert shelf.opened == ["0", "1", "2", "3", "4"]  # none is lost


def test_a_search_is_given_up_only_if_the_source_answers_others(world: World) -> None:
    thomas(world)
    shelf = Shelf()
    shelf.broken = {"Thomas Hawthorne 0", "Thomas Hawthorne 1"}
    world.registry.add(shelf)
    for _ in range(12):
        world.run()
        world.time += timedelta(hours=7)
    assert not world.db.one("SELECT 1 FROM search")  # the source is down, so nothing was searched
    shelf.broken = {"Thomas Hawthorne 0"}
    for _ in range(6):
        world.run()
        world.time += timedelta(hours=7)
    assert world.db.value("SELECT count(*) FROM search") == 2


def test_a_search_that_finds_nothing_new_is_repeated_less_often(world: World) -> None:
    thomas(world)
    shelf = Shelf()
    world.registry.add(shelf)
    days = []
    for day in range(0, 230, 5):
        before = len(shelf.searched)
        world.run()
        if len(shelf.searched) > before:
            days.append(day)
        world.time += timedelta(days=5) - timedelta(seconds=1)
    assert len(days) == 4 and days[2] - days[1] > 1.5 * (days[1] - days[0])
    shelf.found = {"Thomas Hawthorne 0": [Lead("new", "Page")]}
    world.time += timedelta(days=400)
    world.run()
    barren = {r["key"]: r["barren"] for r in world.db.all("SELECT * FROM search")}
    assert barren["Thomas Hawthorne 0"] == 0 and barren["Thomas Hawthorne 1"] > 3


# Reviewing a case ------------------------------------------------------------------------------


def reviews(world: World) -> list[str]:
    return [p for purpose, p, _ in world.model.prompts if purpose == "plan"]


def test_a_case_that_runs_dry_is_reviewed_once_and_its_spelling_is_searched(world: World) -> None:
    child = thomas(world)
    shelf = Shelf()
    world.registry.add(shelf)
    world.model.review = {"assessment": "The surname may be misspelled.", "searches": [
        {"record": "death", "who": "person", "given": "Thomas", "surname": "Hawthorn", "from": 1910, "to": 1911},
        {"record": "death", "who": "person", "given": "Peter", "surname": "Smith"},
        {"record": "obituary", "who": "father", "given": "Nathaniel", "surname": "Hawthorne"}]}
    world.run()
    assert len(reviews(world)) == 1 and "Thomas Hawthorne 0 (0 found)" in reviews(world)[0]
    assert shelf.searched == ["Thomas Hawthorne 0", "Thomas Hawthorne 1", "Thomas Hawthorn 0", "Thomas Hawthorn 1"]
    kept = strategy.details(world.db, child)
    # A stranger's name and a father nobody has claimed are not searched for.
    assert [x["surname"] for x in kept["searches"]] == ["Hawthorn"] and "misspelled" in kept["assessment"]
    world.run()
    assert len(reviews(world)) == 1
    with world.db.change("you", "edit", "Added a burial") as c:
        c.insert("fact", person_id=child, type="burial", place="Harlan, Ohio", status="confirmed")
    world.run()
    assert len(reviews(world)) == 2


def test_a_review_is_not_told_of_records_no_model_may_see_or_of_parents_in_the_tree(world: World) -> None:
    child = thomas(world)
    world.parent(child, world.person("Zebulon", "Hawthorne", "M", death="1870"), "father")
    world.registry.add(Shelf())
    text, reading = certificate(kind="obituary", father="Secret Hawthorne")
    with world.db.change("you", "artifact", "Typed") as c:
        doc, _ = world.library.add(c, text.encode(), "Barred", ai_allowed=False)
        agent.save(c.conn, doc, agent.Reading.model_validate({"transcription": text, **reading}), "you")
        c.conn.execute("UPDATE artifact SET status = 'read'")
    world.run()
    asked = [p for p in reviews(world) if "parents of Thomas" in p]
    assert asked and not any(word in p for p in asked for word in ("Secret", "Barred", "Zebulon"))


def test_nobody_living_is_reviewed(world: World) -> None:
    world.person("Avery", "Hawthorne", birth="1990", root=True)
    world.registry.add(Shelf())
    world.run()
    assert not reviews(world)


# Upgrading ------------------------------------------------------------------------------------


def test_records_blamed_for_a_refused_key_are_read_again_after_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "genealogy.sqlite3"
    old = sqlite3.connect(path, isolation_level=None)
    old.executescript(SCHEMA)
    for number, upgrade in MIGRATIONS[:10]:
        old.execute("BEGIN")
        upgrade(old)
        old.execute(f"PRAGMA user_version = {number}")
        old.execute("COMMIT")
    for n, error in enumerate(("X refused the key.", "The file could not be opened (ValueError).")):
        old.execute("INSERT INTO artifact (asset_id, sha256, file, mime, title, kind, status, attempts, error, "
                    "created_at) VALUES (?,?,'f','text/plain','t','record','failed',4,?,'')", (str(n), str(n), error))
    old.close()
    db = Database(path)
    assert [r["status"] for r in db.all("SELECT status FROM artifact ORDER BY id")] == ["new", "failed"]


# Remembering failures ---------------------------------------------------------------------


def test_work_that_kept_failing_is_still_left_alone_after_a_restart(world: World) -> None:
    item = "job", 3, ("wikitree", "search", "a b|1842")
    world.agent.health.set_aside(item)
    world.agent.health.set_aside(item)
    again = Health(lambda: world.time, world.db)
    assert again.resting(item) and again.tries(item) == 2 and not again.resting(("job", 4, ("a", "b", "c")))
    world.time += timedelta(hours=5)
    assert not again.resting(item)
    again.worked("source wikitree", item)
    assert Health(lambda: world.time, world.db).tries(item) == 0


def test_a_service_that_was_down_is_tried_again_after_a_restart(world: World) -> None:
    world.agent.health.failed("a", "x")
    assert not world.agent.health.ready("a") and Health(lambda: world.time, world.db).ready("a")


def test_new_settings_forget_old_failures_for_good(world: World) -> None:
    world.agent.health.set_aside("x")
    world.agent.retry_model()
    assert Health(lambda: world.time, world.db).tries("x") == 0
    world.agent.health.set_aside("y")
    world.time += timedelta(days=60)
    assert Health(lambda: world.time, world.db).tries("y") == 0
    assert world.db.value("SELECT count(*) FROM setback") == 0


# Alarms -----------------------------------------------------------------------------------


def test_a_model_that_stays_away_raises_the_alarm_after_a_day(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    only(world, "read", ModelError("X could not be reached.", temporary=True))
    world.run()
    assert world.agent.blockers and not world.agent.alarms()
    world.time += timedelta(hours=30)
    world.run()
    [alarm] = world.agent.alarms()
    assert "held up for 1 day" in alarm and "X could not be reached" in alarm
    only(world, "read", None)
    world.time += timedelta(hours=2)
    world.run()
    assert not world.agent.alarms() and world.db.get("held_up") == {}


def test_a_step_that_never_ends_and_a_dead_source_raise_the_alarm(world: World) -> None:
    world.agent._began["searches"] = world.time
    assert not world.agent.alarms()
    world.time += timedelta(hours=2)
    assert "on one step for 2 hours" in world.agent.alarms()[0]
    world.agent._began.clear()
    world.registry.connectors["wikitree"].enabled_by_default = True
    with world.db.tx() as conn:
        conn.execute("INSERT INTO source_state (source, failures, error) VALUES ('wikitree', 9, 'Error 500.')")
    world.agent.step()
    world.time += timedelta(days=4)
    [alarm] = world.agent.alarms()
    assert "WikiTree has not answered for 4 days. Error 500." in alarm
    world.db.set("paused", True)
    assert not world.agent.alarms()


def test_work_that_keeps_failing_is_reported_once_there_is_much_of_it(world: World) -> None:
    for item in range(5):
        for _ in range(4):
            world.agent.health.set_aside(item)
    assert "5 pieces of work keep failing" in world.agent.alarms()[0]
    world.agent.retry_model()
    assert not world.agent.alarms()


# Budget -----------------------------------------------------------------------------------


def test_once_the_days_share_is_spent_claims_wait_for_tomorrow(world: World) -> None:
    thomas(world)
    world.record(*certificate())
    world.model.share_spent = lambda endpoint: "Today’s share is spent."  # type: ignore[method-assign]
    world.run()
    assert not world.model.prompts and world.agent.blockers == {"budget": "Today’s share is spent."}
    world.time += timedelta(days=2)
    assert not world.agent.alarms()
    del world.model.share_spent
    world.run()
    [claim] = world.proposals()
    assert claim["strength"] == "proven" and not world.agent.blockers


# Backup models ----------------------------------------------------------------------------


def two_models(world: World, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A main model and a backup for every job. Returns the list of which one was asked, as it grows."""
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "main"}, {"name": "spare"}])],
        "reading_endpoint": "m/main", "reasoning_endpoint": "m/main",
        "reading_backup": "m/spare", "reasoning_backup": "m/spare"}))
    asked: list[str] = []
    ask = world.model.ask

    def noted(purpose: str, *args: Any, endpoint_id: str = "", **kept: Any) -> dict[str, Any]:
        asked.append(endpoint_id)
        if endpoint_id == "m/main":
            raise ModelError("It is not running.", temporary=True)
        return ask(purpose, *args, endpoint_id=endpoint_id, **kept)

    monkeypatch.setattr(world.model, "ask", noted)
    return asked


def test_a_backup_model_takes_over_when_the_first_is_down(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    asked = two_models(world, monkeypatch)
    world.record(*certificate())
    world.run()
    assert asked == ["m/main", "m/spare", "m/spare", "m/spare"]
    [claim] = world.proposals()
    assert claim["strength"] == "proven"


def test_a_backup_model_takes_what_the_first_may_not_see(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = two_models(world, monkeypatch)

    def check(purpose: str, *, private: bool = False, endpoint_id: str = "") -> None:
        if private and endpoint_id == "m/main":
            raise NotAvailable("It is about living people.")

    monkeypatch.setattr(world.model, "check", check)
    doc = world.record(*certificate())
    with world.db.tx() as conn:
        conn.execute("UPDATE artifact SET mentions_living = 1 WHERE id = ?", (doc,))
    world.run()
    assert asked == ["m/spare"]
    monkeypatch.setattr(world.model, "check", lambda *_, **__: (_ for _ in ()).throw(NotAvailable("No model.")))
    with pytest.raises(NotAvailable):
        world.agent._check("read", False)


@pytest.mark.parametrize(("small", "asked"), [
    ({"same_person": "yes", "relationship_shown": True, "against": [], "argument": "It fits."}, ["m/small"]),
    ({"same_person": "unsure", "relationship_shown": True, "against": []}, ["m/small", "m/main"]),
    (ModelError("Nonsense."), ["m/small", "m/main"]),
])
def test_easy_interrogations_go_to_the_small_model_and_its_doubts_to_the_main_one(
        world: World, monkeypatch: pytest.MonkeyPatch, small: Any, asked: list[str]) -> None:
    thomas(world)
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "main"}, {"name": "small"}])],
        "reading_endpoint": "m/main", "reasoning_endpoint": "m/main", "small_endpoint": "m/small"}))
    seen, ask = [], world.model.ask

    def noted(purpose: str, *args: Any, endpoint_id: str = "", **kept: Any) -> dict[str, Any]:
        if purpose == "check":
            seen.append(endpoint_id)
        if endpoint_id == "m/small":
            if isinstance(small, Exception):
                raise small
            return small
        return ask(purpose, *args, endpoint_id=endpoint_id, **kept)

    monkeypatch.setattr(world.model, "ask", noted)
    world.record(*certificate())
    world.run()
    assert seen == asked
    assert world.proposals()[0]["strength"] == "proven"


# Two things at once -----------------------------------------------------------------------


def test_a_slow_model_does_not_hold_up_a_search(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    searched, answered = threading.Event(), threading.Event()
    busy: list[str] = []

    class Quick(Shelf):
        def search(self, query: Query) -> list[Lead]:
            searched.set()
            return []

    ask = world.model.ask

    def slow(*args: Any, **kept: Any) -> dict[str, Any]:
        searched.wait(10)
        busy.append(world.agent.activity["text"])
        answered.set()
        return ask(*args, **kept)

    monkeypatch.setattr(world.model, "ask", slow)
    world.record(*certificate())
    world.registry.connectors["shelf"] = Quick()
    world.agent.start()
    try:
        assert answered.wait(10) and searched.is_set()
        until = time.monotonic() + 10
        while not world.proposals() and time.monotonic() < until:
            time.sleep(0.02)
    finally:
        world.agent.stop()
    assert "Deposing A record" in busy[0]
    assert world.proposals() and not any(x.is_alive() for x in world.agent._threads.values())


def test_a_line_close_to_an_answer_gets_every_other_turn(world: World) -> None:
    child = thomas(world)
    father = world.person("Nathaniel", "Hawthorne", "M", birth="1812", place="Ohio", death="1880")
    world.parent(child, father, "father")
    others = [world.person(f"Child {x}", "Reed", "M", birth="1840", place="Ohio", death="1900") for x in "AB"]
    with world.db.tx() as conn:
        conn.execute("INSERT INTO proposal (child_id, father_given, strength, created_at) VALUES (?, 'Silas', "
                     "'probable', '')", (father,))
    assert world.agent._close([child, father, *others]) == {father}
    turns = []
    world.agent._research = lambda person_id, s: turns.append(person_id) or True  # type: ignore[assignment]
    world.agent._lines = lambda: ([child, father], {})  # type: ignore[method-assign]
    for _ in range(8):
        world.agent._research_one()
    assert turns.count(father) == turns.count(child) == 4


def test_the_next_page_follows_a_full_one_after_everything_else(world: World) -> None:
    thomas(world)

    class Deep(Shelf):
        def search(self, query: Query) -> list[Lead]:
            query.more = query.key.startswith("Thomas Hawthorne 0")
            return super().search(query)

    shelf = Deep()
    world.registry.add(shelf)
    world.run()
    assert shelf.searched == ["Thomas Hawthorne 0", "Thomas Hawthorne 1", "Thomas Hawthorne 0|page 2",
                              "Thomas Hawthorne 0|page 3"]


def test_leads_the_small_model_calls_unlikely_are_opened_last(world: World) -> None:
    child = thomas(world)
    found = [Lead(str(n), f"Thomas Hawthorne {n}", f"https://shelf/{n}") for n in range(4)]
    shelf = Shelf({"Thomas Hawthorne 0": found})
    world.registry.add(shelf)
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "small"}])],
        "small_endpoint": "m/small"}))
    world.model.screen = {"unlikely": [1, 9, "x"]}
    world.agent.step()  # the search
    world.agent.step()  # the look through its leads
    promising, doubtful = agent.leads.ranked(world.db, known(world.db, child))
    assert [r["external_id"] for r in promising] == ["1", "2", "3"] and [r["external_id"] for r in doubtful] == ["0"]
    world.time += timedelta(minutes=1)
    world.run()
    assert world.db.value("SELECT count(*) FROM lead WHERE status = 'new'") == 0


def test_theories_are_carried_from_one_review_to_the_next(world: World) -> None:
    child = thomas(world)
    world.registry.add(Shelf())
    world.model.review = {"assessment": "Look in Vermont.", "searches": [], "theories": [
        {"theory": "The family came from Vermont.", "for": "A neighbor did.", "next": "A Vermont baptism"},
        "nonsense", {"for": "nothing"}, {"theory": "He was adopted.", "state": "surely"}]}
    world.run()
    assert len(reviews(world)) == 1 and "- none yet" in reviews(world)[0]
    kept = strategy.details(world.db, child)["theories"]
    assert [(x["theory"], x["state"]) for x in kept] == [
        ("The family came from Vermont.", "open"), ("He was adopted.", "open")]
    world.model.ruling = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin."}
    world.record(*certificate(kind="obituary"), kind="newspaper")
    world.run()
    assert "The family came from Vermont. (so far open). For: A neighbor did." in reviews(world)[1]

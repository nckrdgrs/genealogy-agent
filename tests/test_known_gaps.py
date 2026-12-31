"""Known gaps between the agent and docs/AGENT_SPEC.md, by their number in docs/agent_spec_comparison.md.

Each is expected to fail for now. The marks are strict, so a test that starts to pass fails the run until its mark is
taken off, and from then on it guards the fix.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World, certificate
from test_agent import thomas
from test_benchmark import Clerk, met

from genealogy_agent import absence, benchmark, proposals
from genealogy_agent.connectors.base import Connector, Http, Lead, Query, SourceError
from genealogy_agent.llm import ModelError
from genealogy_agent.tree import known, parents


def gap(number: int, why: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"Finding {number}: {why}")


def vague(world: World) -> int:
    """Someone of whom little is known, so that a namesake is easily taken for them."""
    return world.person("Thomas", "Hawthorne", "M", "abt 1842", "Ohio", root=True)


def namesake(kind: str = "death") -> tuple[str, dict[str, Any]]:
    return certificate(born="5 September 1843", place="Dayton, Ohio", father="Reuben Hawthorne", mother="Mary Cole",
                       kind=kind)


def wedding() -> tuple[str, dict[str, Any]]:
    """The namesake's marriage, which gives a town and no age."""
    text, reading = certificate(place="Dayton", father="Reuben Hawthorne", mother="Mary Cole", kind="marriage",
                                made="1866")
    reading["people"][0] |= {"birth_date": "", "birth_place": ""}
    return text.replace("Born: 12 March 1842 at Dayton\n", ""), reading


def census(year: str, age: str, *around: str) -> tuple[str, dict[str, Any]]:
    """A household whose relationships are not stated."""
    head, wife, child = "Hawthorne, Nathaniel, farmer", "Hannah, keeps house", f"Thomas, {age}, at school in {year}"
    return f"Census of {year}, Millbrook, Ohio\n" + "\n".join((head, wife, child, *around)), {
        "record_type": "census", "record_date": year, "record_place": "Millbrook, Ohio",
        "people": [{"id": "1", "given": "Thomas", "surname": "Hawthorne", "sex": "M", "age": age, "quote": child},
                   {"id": "2", "given": "Nathaniel", "surname": "Hawthorne", "sex": "M", "quote": head},
                   {"id": "3", "given": "Hannah", "surname": "Hawthorne", "sex": "F", "quote": wife}],
        "relations": [{"a": "2", "type": "parent_of", "b": "1", "stated": False, "quote": head},
                      {"a": "3", "type": "parent_of", "b": "1", "stated": False, "quote": wife}]}


def strength(world: World) -> str:
    [claim] = world.proposals()
    return str(claim["strength"])


class Archive(Connector):
    """A source that lists everyone, and either holds nothing on the person or cannot be searched."""

    id = "archive"
    name = "The archive"
    interval = 0.0
    records = ("census",)
    complete = "It covers everyone counted"

    def __init__(self, broken: bool) -> None:
        super().__init__()
        self.broken = broken

    def plan(self, person: Any) -> list[Query]:
        return [Query("thomas", "“Thomas Hawthorne”", {})]

    def search(self, query: Query) -> list[Lead]:
        if self.broken:
            raise SourceError("The search page is gone.", permanent=True)
        return []


def missing(world: World, broken: bool) -> list[str]:
    person = thomas(world)
    world.registry.add(Archive(broken))
    world.run()
    assert world.db.value("SELECT count(*) FROM search WHERE source = 'archive'") == 1
    return absence.lines(world.db, known(world.db, person), world.registry.connectors)


@gap(1, "a birth year and a state are enough to prove a parent")
def test_one_loosely_matched_record_proves_nothing(world: World) -> None:
    vague(world)
    world.record(*namesake())
    world.run()
    assert strength(world) != "proven"


@gap(1, "the same, over the whole loop with a model that believes everything")
def test_a_namesake_nearby_is_not_let_in(world: World, tmp_path: Path) -> None:
    papers = (*benchmark.PAPERS, benchmark.STRANGERS[-1])  # by itself, since the others hold the research up early on
    found = benchmark.run(world.settings, Clerk(papers, careful=False), tmp_path, papers=papers)
    [outcome] = met(found).values()
    assert outcome not in ("let in", "not met")


@gap(2, "what a suggestion added to the tree helps to prove that suggestion")
def test_a_suggestion_does_not_vouch_for_itself(world: World) -> None:
    vague(world)
    world.record(*namesake("obituary"), kind="newspaper")
    world.run()
    assert strength(world) != "proven"
    world.record(*wedding())
    world.run()
    assert strength(world) != "proven"


def test_an_empty_search_of_a_complete_source_is_told(world: World) -> None:
    assert missing(world, broken=False)


@gap(3, "a search that failed is kept as one that found nothing")
def test_a_failed_search_is_not_told_as_an_absence(world: World) -> None:
    assert not missing(world, broken=True)


@gap(4, "two records can prove parents that neither states")
def test_inferred_parents_are_not_proven_by_two_censuses(world: World) -> None:
    thomas(world)
    world.record(*census("1850", "8", "Abel Crane, 51, miller, born in Vermont", "Ruth, 47"), title="1850 census")
    world.record(*census("1860", "18", "Page 41, visited in June", "Joseph Pike, 23, smith"), title="1860 census")
    world.run()
    assert world.db.value("SELECT count(*) FROM evidence") == 2
    assert strength(world) != "proven"


@gap(5, "approving confirms a parent whose name was cleared")
def test_a_parent_whose_name_was_cleared_is_not_approved(world: World) -> None:
    child = thomas(world)
    world.record(*certificate())
    world.run()
    [claim] = world.proposals()
    proposals.approve(world.db, claim["id"], {"mother_given": "", "mother_surname": ""})
    links = parents(world.db, child)
    assert links["father"]["status"] == "confirmed"
    assert "mother" not in links


@gap(6, "a date that is not on the page still counts for the match")
def test_a_date_that_is_not_on_the_page_does_not_count(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    world.record(text.replace("Born: 12 March 1842", "Born: not known"), reading)
    world.run()
    assert "not in the transcription" in world.db.value("SELECT flags FROM record_person WHERE given = 'Thomas'")
    told = " ".join(r["supports"] for r in world.db.all("SELECT supports FROM evidence"))
    assert "Birth year fits" not in told


@gap(7, "a copy of a record brings back what it was rejected on")
def test_a_copy_does_not_bring_back_a_rejected_answer(world: World) -> None:
    thomas(world)
    text, reading = certificate()
    world.record(text, reading)
    world.run()
    [claim] = world.proposals()
    proposals.deny(world.db, claim["id"], "Another Thomas")
    world.record(f"Index copy\n{text}", reading, title="Index copy")
    world.run()
    assert not world.proposals()


@gap(8, "the rules prove a parent without a judge")
def test_nothing_is_proven_without_a_judge(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    ask = world.model.ask

    def silent(purpose: str, *args: Any, **more: Any) -> dict[str, Any]:
        if purpose == "judge":
            raise ModelError("No usable answer.")
        return ask(purpose, *args, **more)

    monkeypatch.setattr(world.model, "ask", silent)
    world.record(*certificate())
    world.run()
    assert strength(world) != "proven"


@gap(10, "a key goes along when a source redirects to another site")
def test_a_key_does_not_follow_a_redirect_to_another_site() -> None:
    seen: dict[str, str | None] = {}

    def answer(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request.headers.get("x-api-key")
        if request.url.host == "archive.example":
            return httpx.Response(302, headers={"location": "https://elsewhere.example/"})
        return httpx.Response(200, text="{}")

    try:
        Http("The archive", httpx.MockTransport(answer)).get("https://archive.example/", headers={"x-api-key": "key"})
    except SourceError:
        pass  # refusing to follow is as good
    assert seen["archive.example"] == "key"
    assert seen.get("elsewhere.example") is None

"""Copies of one record count once."""

from __future__ import annotations

import pytest
from conftest import World, certificate

from genealogy_agent.copies import repeats, same


def page(kind: str, date: str, place: str = "Millbrook, Ohio", text: str = "", doc: int = 0) -> dict[str, object]:
    return {"record_type": kind, "record_date": date, "record_place": place, "doc_id": doc,
            "transcription": text or f"{kind} {date} {place} " * 3 + str(doc) * 9}


@pytest.mark.parametrize(("a", "b", "one"), [
    (page("death", "4 May 1910", text="Certificate no. 12, father Nathaniel"), page("death", "1910", "Ohio"), True),
    (page("death", "30 Dec 1909", text="a long certificate"), page("death", "3 Jan 1910"), True),
    (page("death", "1910", text="a long certificate"), page("death", ""), True),
    (page("death", "1910", text="a long certificate"), page("death", "1910", "Albany, New York"), False),
    (page("census", "1850", text="Nathaniel, 41, farmer"), page("census", "1860"), False),
    (page("census", "1850", text="Nathaniel, 41, farmer"), page("census", "June 1850"), True),
    (page("marriage", "1865", text="bride and groom"), page("marriage", ""), False),
    (page("birth", "1842", text="a child named"), page("baptism", "1842"), False),
    (page("obituary", "1910", text="Died, at home"), page("obituary", "1910"), False),
    (page("obituary", "1910", text="Died at home, Thomas"), page("newspaper", "1911", text="Died at home, Thomas"),
     True),
    (page("birth", "1842", text="Name: Thomas"), page("marriage", "1865", text="Name: Thomas"), False)])
def test_what_counts_as_one_record(a: dict[str, object], b: dict[str, object], one: bool) -> None:
    assert same(a, b) is one and same(b, a) is one


def test_each_repeat_points_to_the_first(world: World) -> None:
    rows = [page("death", "1910", text="certificate", doc=1), page("census", "1850", doc=2),
            page("death", "1910", "Ohio", doc=3), page("death", "", doc=4)]
    assert repeats(rows) == {2: 0, 3: 0}


def test_an_index_entry_does_not_back_up_its_own_record(world: World) -> None:
    world.person("Thomas", "Hawthorne", "M", "12 Mar 1842", "Millbrook, Ohio", root=True)
    text, reading = certificate(kind="census", made="1 June 1850")
    world.record(text, reading, title="1850 census page")
    world.record(f"Index, volume 9, line 14.\n{text}\nIndexed by a volunteer from microfilm.", reading, title="Index")
    world.run()
    assert world.proposals()[0]["strength"] == "probable"
    asked = [p for _, p, _ in world.model.prompts if p.startswith("The matter:")]
    assert "This records the same event as T1. Count the two as one witness." in asked[-1]
    world.record(*certificate(kind="obituary"), kind="newspaper")
    world.run()
    assert world.proposals()[0]["strength"] == "proven"

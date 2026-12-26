"""A second look at doubtful words."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from conftest import World, certificate
from PIL import Image
from test_agent import thomas

from genealogy_agent import look


def scan(world: World, reading: dict[str, Any], transcription: str) -> int:
    """An image of a record, and what the model will make of it."""
    out = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(out, "PNG")
    with world.db.change("you", "artifact", "Added") as c:
        doc = world.library.add(c, out.getvalue(), "A scan")
    world.model.readings.append({**reading, "transcription": transcription})
    return doc[0] if isinstance(doc, tuple) else doc


def answers(world: World, monkeypatch: pytest.MonkeyPatch, entry: dict[str, Any]) -> list[tuple[str, int]]:
    asked, ask = [], world.model.ask

    def noted(purpose: str, system: str, prompt: str, images: Any = None, **kept: Any) -> dict[str, Any]:
        if system == look.SYSTEM:
            asked.append((prompt, len(images)))
            return {"entries": [{"image": 1, "found": True, "sure": True, **entry}]}
        return ask(purpose, system, prompt, images, **kept)

    monkeypatch.setattr(world.model, "ask", noted)
    return asked


def doubtful_certificate() -> tuple[str, dict[str, Any]]:
    text, reading = certificate(surname="Hawth[?]")
    reading["people"][0]["at"] = "1:30"
    return text, reading


def test_a_doubtful_name_is_read_again_before_it_is_compared(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    text, reading = doubtful_certificate()
    scan(world, reading, text)
    asked = answers(world, monkeypatch, {"given": "Thomas", "surname": "Hawthorne"})
    world.run()
    assert len(asked) == 1 and asked[0][1] == 1
    p = world.db.one("SELECT * FROM record_person ORDER BY id LIMIT 1")
    assert p["surname"] == "Hawthorne"
    assert json.loads(p["flags"])[-1] == ("A second look read the surname as “Hawthorne”, where the first reader had "
                                          "“Hawth”.")
    assert len(world.proposals()) == 1


@pytest.mark.parametrize("entry", [{"surname": "Hawthorne", "sure": False}, {"surname": "Pickering"},
                                   {"surname": "Hawthorne", "found": False}])
def test_an_unsure_or_quite_different_answer_changes_nothing(world: World, monkeypatch: pytest.MonkeyPatch,
                                                             entry: dict[str, Any]) -> None:
    text, reading = doubtful_certificate()
    scan(world, reading, text)
    asked = answers(world, monkeypatch, entry)
    world.run()
    p = world.db.one("SELECT * FROM record_person ORDER BY id LIMIT 1")
    assert len(asked) == 1 and p["surname"] == "Hawth" and look.UNSURE in json.loads(p["flags"])


def test_the_place_on_the_page() -> None:
    reading = {"page_from": 4, "page_to": 5, "transcription": "a" * 60 + "Amos Reed" + "b" * 31}
    assert look.place(reading, {"at": "2:40", "quote": ""}) == (5, 0.4)
    page, down = look.place(reading, {"at": "9:40", "quote": "Amos Reed"})
    assert page == 5 and 0.15 < down < 0.25


def test_the_enlarged_part_is_a_strip_of_the_page(world: World) -> None:
    doc = scan(world, {}, "")
    row = world.db.one("SELECT * FROM artifact WHERE id = ?", doc)
    with Image.open(io.BytesIO(world.library.band(row, 1, 0.0))) as image:
        assert image.size == (300, 100)


def test_only_what_two_readers_read_differently_is_looked_at_again(world: World,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    text, reading = certificate(surname="Hawthorns")
    scan(world, reading, text)
    asked = answers(world, monkeypatch, {"given": "Thomas", "surname": "Hawthorne"})
    monkeypatch.setattr(look, "MOST", 6)
    for _ in range(2):
        world.agent.step()
    assert not asked
    with world.db.tx() as conn:
        conn.execute("UPDATE reading SET ocr_by = 'ocr', ocr_text = ?", (text.replace("Hawthorns", "Hawthorne"),))
        conn.execute("DELETE FROM evidence")
    world.run()
    [(prompt, images)] = asked
    assert images == 1 and "OCR read “Hawthorne” where this says “Hawthorns”" in prompt and "Hannah" not in prompt
    assert world.db.value("SELECT surname FROM record_person ORDER BY id LIMIT 1") == "Hawthorne"

"""Leafing through long files first."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from conftest import World
from PIL import Image
from test_agent import thomas

from genealogy_agent import skim
from genealogy_agent.settings import Endpoint


def test_the_family_name_in_the_text_decides_the_order() -> None:
    texts = [f"Page {n} of a county history, with nothing about anyone in the family." for n in range(1, 51)]
    texts[39] += " Nathaniel Hawthorne came to Millbrook. The Hawthorne farm was sold."
    texts[9] += " Mr. Hawthorn was a guest."
    assert skim.by_text(texts, ["Hawthorne"]) == [40, 10]
    assert skim.by_text(["", "", "x"], ["Hawthorne"]) is None
    found = skim.order(50, [40, 10])
    assert found[:5] == [40, 41, 10, 11, 1] and sorted(found) == list(range(1, 51))


def test_batches_follow_the_order_and_cover_every_page() -> None:
    doc = {"pages": 9, "pages_read": 0, "page_order": json.dumps(skim.order(9, [5, 9]))}
    seen = []
    while doc["pages_read"] < 9:
        first, last = skim.batch(doc, 3)
        seen.append((first, last))
        doc["pages_read"] += last - first + 1
    assert seen[0] == (5, 6) and seen[1] == (9, 9)
    assert sorted(p for a, b in seen for p in range(a, b + 1)) == list(range(1, 10))


def test_a_small_model_leafs_through_scans(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    thomas(world)
    world.settings.save(world.settings.get().model_copy(update={
        "endpoints": [Endpoint(id="m", name="M", base_url="http://m", models=[{"name": "small"}])],
        "small_endpoint": "m/small"}))
    out = io.BytesIO()
    pages = [Image.new("RGB", (60, 80), (200 + n, 255, 255)) for n in range(8)]
    pages[0].save(out, "TIFF", save_all=True, append_images=pages[1:])
    with world.db.change("you", "artifact", "Added") as c:
        world.library.add(c, out.getvalue(), "A scanned file")
    sheets, read, ask = [], [], world.model.ask

    def noted(purpose: str, system: str, prompt: str, images: Any = None, **kept: Any) -> dict[str, Any]:
        if system == skim.SYSTEM:
            sheets.append((len(images), "Hawthorne" in prompt))
            return {"pages": [6, 99]} if "5 to 8" in prompt else {}
        if purpose == "read":
            assert "Hawthorne" not in prompt
            read.append(len(images))
            return {"record_type": "other"}
        return ask(purpose, system, prompt, images, **kept)

    monkeypatch.setattr(world.model, "ask", noted)
    world.run()
    assert sheets == [(4, True), (4, True)] and sum(read) == 8
    first = world.db.one("SELECT * FROM reading ORDER BY id LIMIT 1")
    assert (first["page_from"], first["page_to"]) == (6, 7)
    assert world.db.value("SELECT status FROM artifact") == "read"

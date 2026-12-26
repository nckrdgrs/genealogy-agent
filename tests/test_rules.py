"""What the reader is told about each kind of record."""

from __future__ import annotations

import pytest
from conftest import World

from genealogy_agent.reading import PROMPT, RECORD_TYPES, RULES, guess, instructions


@pytest.mark.parametrize(("title", "text", "kind"), [
    ("1880 census, Millbrook, Ohio", "", "census"), ("Death certificate of Amos Reed", "", "death"),
    ("Obituary of Clara Reed", "", "obituary"), ("Last will and testament", "", "probate"),
    ("Page 4", "MARRIAGE LICENSE. The groom, Silas Reed", "marriage"),
    ("Reed family Bible", "", "bible"), ("Marriage of Will Reed", "", "marriage"),
    ("DSC_0012", "", ""), ("Willis Reed", "", "")])
def test_the_kind_is_told_by_the_title_or_the_first_words(title: str, text: str, kind: str) -> None:
    assert guess(title, text) == kind


def test_the_reader_gets_the_rules_for_that_kind(world: World) -> None:
    world.record("Head: Amos Reed", {}, title="1880 census, Millbrook")
    world.record("Something", {}, title="Scan 7")
    world.run()
    first, second = [p for purpose, p, _ in world.model.prompts if purpose == "read"]
    assert RULES["census"] in first and RULES["census"] not in second
    assert set(RULES) <= set(RECORD_TYPES) and instructions("") == PROMPT

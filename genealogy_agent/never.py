"""Things the user knows never happened, such as a marriage, so that nobody looks for a record of them.

Each is kept as a fact of its own type, beside births and deaths, so it is shown, undone, exported and set aside like
any other. Only the user or an imported file can say so: that no record was found never proves it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Never:
    type: str  # as stored
    topic: str  # what it is about
    label: str
    effect: str  # what it changes for the agent
    records: tuple[str, ...] = ()  # kinds of record that then cannot exist, from court.RECORDS
    facts: tuple[str, ...] = ()  # kinds of fact it contradicts
    question: str = ""  # the question it answers, from questions.KINDS


ALL = (
    Never("never married", "Marriage", "Never married",
          "No marriage record, husband or wife is looked for, and a record that gives them one counts as a sign of "
          "someone else.", ("marriage",), (), "marriage"),
    Never("no children", "Children", "No children",
          "A record that gives them a child counts as a sign of someone else."),
    Never("no brothers or sisters", "Brothers and sisters", "No brothers or sisters",
          "None are looked for, and a record that gives them one counts as a sign of someone else.",
          (), (), "siblings"),
    Never("never served", "Military service", "Never served",
          "No military or pension record is looked for.", ("military",), ("military",)),
    Never("never moved abroad", "Moving to another country", "Never moved to another country",
          "No passenger list or citizenship paper is looked for.", ("immigration",),
          ("immigration", "naturalization")),
    Never("never baptized", "Baptism", "Never baptized", "No baptism record is looked for.",
          ("baptism",), ("baptism",)),
    Never("no grave", "Grave", "No grave, such as after a cremation",
          "No grave or burial record is looked for.", ("burial",), ("burial",)),
    Never("no obituary", "Obituary", "No obituary", "No obituary is looked for.", ("obituary",)),
    Never("no will or estate", "Will or estate", "No will or estate", "No will or estate paper is looked for.",
          ("probate",), ("probate",)),
)
KINDS = {x.type: x for x in ALL}


def ruled_out(types: Iterable[str]) -> set[str]:
    """The kinds of record that cannot exist for someone of whom these are known."""
    return {r for t in types if t in KINDS for r in KINDS[t].records}


def spoken(fact_type: str) -> str:
    """A type of fact as it is shown."""
    return KINDS[fact_type].label if fact_type in KINDS else fact_type.capitalize()

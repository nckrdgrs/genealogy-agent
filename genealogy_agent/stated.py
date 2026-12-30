"""What the user knows of someone's life in general, such as that they never married, or married more than once.

Each choice decides what is looked for. One that something never happened rules its records out. One that it did opens a
question until it is answered. Each is kept as a fact of its own type, beside births and deaths, so it is shown, undone,
exported and set aside like any other. Only the user or an imported file can say so, never the agent.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Choice:
    type: str  # as stored
    label: str  # in the menu, beneath its topic
    effect: str  # what it changes for the agent
    rules_out: tuple[str, ...] = ()  # kinds of record that then cannot exist, from court.RECORDS
    denies: tuple[str, ...] = ()  # kinds of fact it contradicts
    asks: tuple[str, ...] = ()  # questions it opens, from questions.MORE
    said: str = ""  # the same where the topic is not shown, if the label does not say it by itself

    @property
    def text(self) -> str:
        return self.said or self.label


@dataclass(frozen=True)
class Topic:
    id: str
    label: str
    choices: tuple[Choice, ...]
    after_death: bool = False  # means nothing for someone living


_WED = "The agent looks for whom they married, until a husband or wife is in your tree."
_AGAIN = "The agent keeps looking for another marriage until your tree has two."
_SPLIT = "It also looks for the divorce record."
_LOST = "It also looks for when their husband or wife died."
_OTHER = "counts as a sign of someone else."

TOPICS = (
    Topic("marriage", "Marriage", (
        Choice("never married", "Never married", "No marriage or divorce record, husband or wife is looked for, and a "
               f"record that gives them one {_OTHER}", ("marriage", "divorce"), ("divorce",)),
        Choice("partner, never married", "Had a partner, never married", "No marriage or divorce record is looked for. "
               "A partner in your tree is no conflict, unless a wedding is entered.", ("marriage", "divorce"),
               ("divorce",)),
        Choice("married", "Married", _WED),
        Choice("divorced", "Divorced", f"{_WED} {_SPLIT}", asks=("divorce",)),
        Choice("widowed", "Widowed", f"{_WED} {_LOST}", asks=("widowed",)),
        Choice("remarried", "Remarried", _AGAIN, said="Married more than once"),
        Choice("divorced and remarried", "Divorced and remarried", f"{_AGAIN} {_SPLIT}", asks=("divorce",)),
        Choice("widowed and remarried", "Widowed and remarried", f"{_AGAIN} {_LOST}", asks=("widowed",)))),
    Topic("children", "Children", (
        Choice("no children", "No children", f"None are looked for, and a record that gives them a child {_OTHER}"),
        Choice("had children", "Had children", "The agent looks for who they were, until one is in your tree.",
               asks=("children",)),
        Choice("more children", "Had more than your tree shows", "The agent keeps looking for the others.",
               asks=("children",), said="Had more children than the tree shows"),
        Choice("all children known", "All are in your tree", f"No others are looked for, and a record that gives them "
               f"another child {_OTHER}", said="All their children are in the tree"))),
    Topic("siblings", "Brothers and sisters", (
        Choice("no brothers or sisters", "None, an only child", f"None are looked for, and a record that gives them "
               f"one {_OTHER}", said="No brothers or sisters"),
        Choice("had brothers or sisters", "Had brothers or sisters", "The agent looks for who they were, until one is "
               "in your tree."),
        Choice("more brothers or sisters", "Had more than your tree shows", "The agent keeps looking for the others.",
               said="Had more brothers or sisters than the tree shows"),
        Choice("all brothers and sisters known", "All are in your tree", "No others are looked for, and a record that "
               f"gives them another {_OTHER}", said="All their brothers and sisters are in the tree"))),
    Topic("military", "Military service", (
        Choice("never served", "Never served", "No military or pension record is looked for.", ("military",),
               ("military",)),
        Choice("draft only", "Registered for the draft, never served", "The agent looks for the draft card, which "
               "often names a relative.", asks=("military",)),
        Choice("served", "Served", "The agent looks for a service record, until your tree says when or where.",
               asks=("military",), said="Served in the military"),
        Choice("served, with a pension", "Served and drew a pension", "The agent looks for the pension file, which "
               "often names the wife, children and parents.", asks=("military",),
               said="Served in the military and drew a pension"),
        Choice("died in service", "Died in service", "The agent looks for a service or casualty record from around "
               "their death.", asks=("military",), said="Died in military service"))),
    Topic("immigration", "Moving to another country", (
        Choice("never moved abroad", "Never moved to another country", "No passenger list or citizenship paper is "
               "looked for.", ("immigration", "naturalization"), ("immigration", "naturalization")),
        Choice("moved abroad", "Moved to another country", "The agent looks for the passenger list or border record, "
               "until your tree says when or where.", asks=("immigration",)),
        Choice("became a citizen", "Moved and became a citizen", "The agent looks for the passenger list and the "
               "citizenship papers.", asks=("immigration", "naturalization"),
               said="Moved to another country and became a citizen there"),
        Choice("never a citizen", "Moved, never became a citizen", "The agent looks for the passenger list, but for "
               "no citizenship papers.", ("naturalization",), ("naturalization",), ("immigration",),
               "Moved to another country and never became a citizen there"),
        Choice("moved and returned", "Moved away and came back", "The agent looks for passenger lists in both "
               "directions.", asks=("immigration",), said="Moved to another country and came back"))),
    Topic("baptism", "Baptism", (
        Choice("never baptized", "Never baptized", "No baptism record is looked for.", ("baptism",), ("baptism",)),
        Choice("baptized as a baby", "Baptized as a baby", "The agent looks in church registers from the years after "
               "the birth.", asks=("baptism",)),
        Choice("baptized when older", "Baptized when older", "The agent looks in church registers from later in life, "
               "and does not take the baptism for a sign of when they were born.", asks=("baptism",)))),
    Topic("burial", "Grave", (
        Choice("no grave", "No grave", "No grave or burial record is looked for.", ("burial",), ("burial",)),
        Choice("cremated", "Cremated, no grave", "No grave or burial record is looked for.", ("burial",), ("burial",)),
        Choice("lost at sea", "Lost at sea or never found", "No grave or burial record is looked for.", ("burial",),
               ("burial",)),
        Choice("ashes buried", "Cremated, ashes buried", "The agent looks for where, until your tree says so.",
               asks=("burial",)),
        Choice("buried", "Buried", "The agent looks for where, until your tree says so.", asks=("burial",)),
        Choice("unmarked grave", "Buried without a gravestone", "The agent looks in burial registers, but not among "
               "photos of gravestones.", asks=("burial",))), True),
    Topic("obituary", "Obituary", (
        Choice("no obituary", "No obituary", "No obituary is looked for.", ("obituary",)),
        Choice("had an obituary", "Had an obituary", "The agent looks for it until you have it.", asks=("obituary",)),
        Choice("have the obituary", "You already have it", "No obituary is looked for.", ("obituary",),
               said="Had an obituary, already found")), True),
    Topic("probate", "Will or estate", (
        Choice("no will or estate", "No will or estate", "No will or estate paper is looked for.", ("probate",),
               ("probate",)),
        Choice("left a will", "Left a will", "The agent looks for it until you have it. A will often names the "
               "children.", asks=("probate",)),
        Choice("left no will", "Left no will, but an estate was settled", "The agent looks for the estate papers, "
               "which list the heirs.", asks=("probate",)),
        Choice("have the will", "You already have the papers", "No will or estate paper is looked for.",
               ("probate",), said="Left a will or estate papers, already found")), True),
)
ALL = tuple(c for t in TOPICS for c in t.choices)
KINDS = {c.type: c for c in ALL}
TOPIC = {c.type: t for t in TOPICS for c in t.choices}

UNMARRIED = {"never married", "partner, never married"}
AGAIN = {"remarried", "divorced and remarried", "widowed and remarried"}
# What a record that names a relative speaks against, by the question it answers.
NONE = {"marriage": UNMARRIED, "children": {"no children"}, "siblings": {"no brothers or sisters"}}
COMPLETE = {"children": "all children known", "siblings": "all brothers and sisters known"}
MORE = {"children": "more children", "siblings": "more brothers or sisters"}


def ruled_out(types: Iterable[str]) -> set[str]:
    """The kinds of record that cannot exist, or are not needed, for someone of whom these are known."""
    return {r for t in types if t in KINDS for r in KINDS[t].rules_out}


def asked(types: Iterable[str]) -> list[str]:
    """The further questions these open."""
    return [q for t in sorted(types) if t in KINDS for q in KINDS[t].asks]


def spoken(fact_type: str) -> str:
    """A type of fact as it is shown."""
    return KINDS[fact_type].text if fact_type in KINDS else fact_type.capitalize()

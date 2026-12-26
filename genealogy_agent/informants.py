"""Who told the clerk. A record is only as good as what the person who gave the information could have known."""

from __future__ import annotations

import re

_FAMILY = re.compile(
    r"\b(?:self|himself|herself|father|mother|parents?|wife|widow|husband|widower|son|daughter|dau|brother|sister"
    r"|sibling|uncle|aunt|nephew|niece|cousin|grand\w+|step\w+|(?:son|daughter|father|mother|brother|sister)-in-law"
    r"|in-law|relative|family)\b", re.I)
_STRANGER = re.compile(
    r"\b(?:hospital|asylum|infirmary|sanat?ori?um|sanitarium|poorhouse|poor farm|county (?:home|farm)|almshouse|prison"
    r"|penitentiary|institution|records?|superintendent|matron|warden|nurse|doctor|dr|m\.? ?d|physician|coroner"
    r"|undertaker|mortician|funeral (?:home|director)|sheriff|police|neighbou?r|friend|landlord|landlady|boarder"
    r"|lodger|employer|clerk|sexton|unknown|not known|no one)\b", re.I)


def stranger(informant: str) -> bool:
    """Whether the informant is known to be no relative. A name alone tells nothing, so it is not held against it."""
    return bool(_STRANGER.search(informant)) and not _FAMILY.search(informant)


def told(record_type: str, informant: str) -> str:
    """What the judge should bear in mind about the informant. Empty when the record names none."""
    if not informant:
        return ""
    if stranger(informant) and record_type in ("death", "burial"):
        return (f"The information was given by: {informant}. That is no relative, who could hardly know the parents "
                "at first hand.")
    return f"The information was given by: {informant}."

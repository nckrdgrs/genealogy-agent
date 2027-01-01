"""What the Sources page tells about each source: how to get in, what its terms allow, what it is good for, how it has
done so far, whom in the tree it fits, and where no source reaches."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import coverage, fitting, limits
from .atlas import abroad
from .connectors import Registry
from .connectors.base import Connector
from .connectors.policies import ALSO, Policy
from .db import Database
from .names import fold, full
from .places import states
from .settings import Settings, SourceConfig
from .tree import Known, known, off_limits, sought

log = logging.getLogger(__name__)

SLOW = 15  # seconds for one search or record, on average
MOST_GAPS = 30
YOUR_OWN = "own-papers"

# How to get in, in the order shown.
ACCESS = {
    "own": "Your own records", "open": "Free and open (no account or API key)", "account": "Free (account needed)",
    "key": "Free (API key needed)", "setup": "Needs setting up", "paid": "Paid subscription"}
# What the agent does with it, in the order shown.
HOW = {"agent": "Searched by the agent", "prepared": "Prepared for everyone it fits",
       "needed": "Prepared when a record is needed", "browse": "For you to open from a person’s page"}
STANDS = {
    "ai": {"allowed": ("AI allowed", "good"), "approval": ("AI needs approval", "warn"),
           "training": ("No AI training", "warn"), "barred": ("AI not allowed", "bad"),
           "silent": ("AI not mentioned", ""), "unchecked": ("AI not checked", "")},
    "programs": {"allowed": ("Programmatic access allowed", "good"),
                 "approval": ("Programmatic access needs approval", "warn"),
                 "training": ("Programmatic access allowed", "good"),
                 "barred": ("No programmatic access", "bad"), "silent": ("Programmatic access not mentioned", ""),
                 "unchecked": ("Programmatic access not checked", "")},
    "bulk": {"allowed": ("Bulk download allowed", "good"), "approval": ("Bulk download needs approval", "warn"),
             "training": ("Bulk download allowed", "good"), "barred": ("No bulk download", "bad"),
             "silent": ("Bulk download not mentioned", ""), "unchecked": ("Bulk download not checked", "")}}
GOOD_FOR = {
    "birth": "Birth records", "baptism": "Baptism records", "marriage": "Marriage records",
    "divorce": "Divorce records", "death": "Death records", "burial": "Burials and graves",
    "obituary": "Obituaries", "census": "Census records", "immigration": "Immigration records",
    "naturalization": "Naturalization records", "military": "Military records", "probate": "Wills and probate",
    "land": "Land records", "court": "Court records", "bible": "Family Bibles", "yearbook": "Yearbooks",
    "newspaper": "Newspapers", "directory": "Town directories", "book": "Published histories",
    "family tree": "Family trees", "map": "Maps", "place": "Place names and borders", "catalog": "Archive catalogs",
    "dna": "DNA matches"}


def access(c: Connector) -> str:
    if c.id == YOUR_OWN:
        return "own"
    if c.id == "web-search":
        return "setup"
    if c.cost == "free":
        return "key" if c.credentials else "account"
    return c.cost


def how(c: Connector, overridden: bool) -> str:
    if c.mode == "automatic" or overridden:
        return "agent"
    return "prepared" if c.general else "needed" if c.records else "browse"


def good_for(c: Connector) -> list[str]:
    kinds = c.holds or c.records
    return [k for k in GOOD_FOR if k in kinds or (k == "newspaper" and c.kind == "newspaper")]


def usage(c: Connector, overridden: bool) -> list[dict[str, str]]:
    """The tags on how it may be used. What the terms do not mention is marked, so the page can keep it aside."""
    if c.id == YOUR_OWN:
        return []
    how = {"id": "agent", "label": "Searched by the agent", "tone": ""} if c.mode == "automatic" or overridden else {
        "id": "prepared", "label": "Prepared searches only", "tone": ""}
    policy = c.policy or Policy()
    if not policy.checked:
        return [how, {"id": "unchecked", "label": "Terms not checked", "tone": ""}]
    tags = [how]
    for about, stand in (("ai", policy.ai), ("programs", policy.programs), ("bulk", policy.bulk)):
        label, tone = STANDS[about][stand]
        tags.append({"id": f"{about}-{stand}", "label": label, "tone": tone,
                     **({"quiet": "yes"} if stand in ("silent", "unchecked") else {})})
    return tags + [{"id": x, "label": ALSO[x], "tone": ""} for x in policy.also]


def where(c: Connector) -> list[str]:
    return [p.title() for p in c.places] or (["United States"] if c.american else ["Anywhere"])


# How each is doing ----------------------------------------------------------------------


def status(db: Database, registry: Registry, settings: Settings, c: Connector, now: datetime) -> dict[str, str]:
    """One word on whether a source can be used right now, and why not."""
    def say(key: str, label: str, tone: str = "", why: str = "") -> dict[str, str]:
        return {"id": key, "label": label, "tone": tone, "why": why}

    if not registry.enabled(c):
        return say("off", "Off")
    if missing := registry.missing(c):
        return say("key", "Needs a key" if c.credentials and c.id != "web-search" else "Needs setting up", "warn",
                   f"Fill in: {', '.join(missing)}.")
    if c.fault:
        return say("trouble", "Having trouble", "bad", c.fault)
    if over := limits.held(db, settings, c.id, now):
        until, why = over
        return say("limit", "Limit reached" if "limit" in why else "Outside its hours", "warn", why) | {
            "until": until.isoformat()}
    r = db.one("SELECT * FROM source_state WHERE source = ?", c.id)
    if c.mode == "assisted" and not c.overridden:
        return say("ready", "Ready", "", "The agent prepares searches here and you open them.")
    if r and r["code"] in (401, 403):
        return say("blocked", "Blocked", "bad", r["error"] or "It turned the agent away or asked for a sign-in.")
    if r and r["code"] == 429:
        return say("limit", "Limit reached", "warn", r["error"] or "It asked the agent to slow down.") | {
            "until": r["next_at"]}
    if r and r["failures"]:
        return say("trouble", "Having trouble", "bad", r["error"])
    if r and r["worked_at"]:
        if r["seconds"] > SLOW:
            return say("slow", "Slow", "warn", f"It takes about {r['seconds']:.0f} seconds to answer.")
        return say("working", "Working", "good")
    return say("untried", "Not used yet")


def records(db: Database, registry: Registry) -> dict[str, dict[str, Any]]:
    """What came of each source so far: searches run, records found, and those you accepted."""
    result: dict[str, dict[str, Any]] = {c: {"searches": 0, "found": 0, "accepted": 0, "last": ""}
                                         for c in registry.connectors}
    by_name = {c.name: c.id for c in registry.connectors.values()}

    def note(source: str, last: str = "", searches: int = 0) -> None:
        if source in result:
            result[source]["searches"] += searches
            result[source]["last"] = max(result[source]["last"], last or "")

    for r in db.all("SELECT source, count(*) AS n, max(searched_at) AS last FROM search GROUP BY source"):
        note(r["source"], r["last"], r["n"])
    for r in db.all("SELECT source, count(*) AS n, max(closed_at) AS last FROM request WHERE status != 'open' "
                    "GROUP BY source"):
        note(r["source"], r["last"], r["n"])
    for r in db.all("SELECT source, worked_at FROM source_state"):
        note(r["source"], r["worked_at"])
    found: dict[str, set[int]] = defaultdict(set)
    for r in db.all("SELECT DISTINCT source, artifact_id FROM lead WHERE artifact_id NOT NULL"):
        found[r["source"]].add(r["artifact_id"])
    for r in db.all("SELECT id, source FROM artifact"):
        if r["source"] in by_name:
            found[by_name[r["source"]]].add(r["id"])
    accepted = {r["artifact_id"] for r in db.all(
        "SELECT r.artifact_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id JOIN reading r "
        "ON r.id = e.reading_id WHERE p.status = 'approved' UNION SELECT r.artifact_id FROM fact f "
        "JOIN record_person rp ON rp.id = f.record_person_id JOIN reading r ON r.id = rp.reading_id "
        "WHERE f.status = 'confirmed'")}
    for source, ids in found.items():
        if source in result:
            result[source]["found"], result[source]["accepted"] = len(ids), len(ids & accepted)
    return result


def elsewhere(registry: Registry, settings: Settings, person: Known) -> list[dict[str, Any]]:
    """The sites that are on and fit someone, each with a link to open now. The agent's own are left out."""
    found = []
    for c in sorted(registry.connectors.values(), key=lambda c: registry.place(c, settings)):
        if c.mode != "assisted" or c.id == YOUR_OWN or not registry.enabled(c, settings) or not c.website:
            continue
        try:
            if fitting.fits(c, person) and c.covers(person):
                url = c.link(person)
                found.append({"id": c.id, "name": c.name, "about": c.about, "limits": c.limits, "url": url,
                              "filled": url != c.website, "good_for": [GOOD_FOR[x] for x in good_for(c)]})
        except Exception:  # an add-on source may fail in any way
            log.exception("Could not link to %s", c.id)
    return found


# The sources against the tree -----------------------------------------------------------


def _useful(c: Connector, person: Known) -> bool:
    """Whether the agent would search or prepare anything here for this person."""
    try:
        if not fitting.fits(c, person):
            return False
        named = [person] if c.birth_name else person.by_surname()
        return any(c.applies(p) if c.mode == "assisted" else c.plan(p) for p in named)
    except Exception:  # an add-on source may fail in any way
        log.exception("Could not tell whom %s fits", c.id)
        return False


@dataclass
class _Gap:
    record: str
    region: str
    low: int
    high: int
    people: list[int] = field(default_factory=list)
    could: dict[str, None] = field(default_factory=dict)  # ids of sources that would cover it, in order


def _region(places: Iterable[str]) -> tuple[str, bool]:
    """The first state or country named, and whether it is in the United States."""
    for place in places:
        if found := states([place]):
            return found[0].title(), True
        if found := abroad([place]):
            return found[0].title(), False
        if last := place.split(",")[-1].strip():
            return last, False
    return "", False


def _there(c: Connector, region: str, in_us: bool) -> bool:
    if c.american:
        return in_us
    return not c.places or fold(region) in c.places or (in_us and bool({"united states", "usa"} & set(c.places)))


def _wants(db: Database, person: Known) -> list[tuple[str, int, int, list[str]]]:
    """The basic records still missing for someone, with the years and places to look in."""
    low, high = person.birth
    if not (low and high):
        if not person.birth_guess:
            return []
        low, high = person.birth_guess - 15, person.birth_guess + 15
    died = person.death[1] or 9999
    after = [person.death_place, *person.places] if person.death_place else person.places
    wants = []
    seeking = bool(sought(db, person.id))
    if seeking or not person.birth_year:
        wants.append(("birth", low, high, person.places))
    if not db.one("SELECT 1 FROM fact WHERE person_id = ? AND type = 'marriage' AND date != '' AND set_aside = 0",
                  person.id) and not db.one("SELECT 1 FROM couple WHERE date != '' AND ? IN (a_id, b_id)", person.id):
        wants.append(("marriage", low + 16, min(high + 45, died), person.places))
    if person.living != "yes" and not person.death_year:
        first, last = person.death
        wants.append(("death", first or low, last or high + 100, after))
    if seeking:
        wants.append(("census", low, min(high + 18, died), person.places))
    return wants


def _covers(c: Connector, person: Known, record: str, low: int, high: int, region: str, in_us: bool) -> bool:
    """Whether a source has the record itself. Newspapers, graves and family trees only tell of it."""
    return (c.kind == "record" and not c.stones and c.id != YOUR_OWN and "newspaper" not in c.holds
            and record in (c.holds or c.records)
            and _there(c, region, in_us) and fitting.fits(c, person, (record,), low, high, region))


def against(db: Database, registry: Registry, settings: Settings, people: Iterable[int]) -> dict[str, Any]:
    """Whom each source fits, and which records no source in use covers."""
    sources = sorted(registry.connectors.values(), key=registry.place)
    names: dict[int, dict[str, str]] = {}
    fit: dict[str, list[int]] = {c.id: [] for c in sources}
    gaps: dict[tuple[str, str], _Gap] = {}
    total = unknown = living = 0
    in_use = {c.id for c in sources if registry.enabled(c) and not registry.missing(c)}
    for person_id in people:
        if off_limits(db, person_id):
            living += 1
            continue
        person = known(db, person_id)
        total += 1
        names[person_id] = {"name": person.name,
                            "personId": db.value("SELECT uid FROM person WHERE id = ?", person_id)}
        for c in sources:
            if _useful(c, person):
                fit[c.id].append(person_id)
        wants = _wants(db, person)
        if not wants or not person.places:
            unknown += 1
            continue
        for record, low, high, places in wants:
            region, in_us = _region(places)
            if first := coverage.first_year(record, region, []):
                low = max(low, first)
            span = fitting.span(record, person, low, high, region) if region and low <= high else None
            if span is None:
                continue
            able = [c.id for c in sources if _covers(c, person, record, *span, region, in_us)]
            if any(x in in_use and limits.for_whom(db, settings.sources.get(x), person_id) for x in able):
                continue
            gap = gaps.setdefault((record, region), _Gap(record, region, *span))
            gap.low, gap.high = min(gap.low, span[0]), max(gap.high, span[1])
            gap.people.append(person_id)
            gap.could |= dict.fromkeys(able)
    worst = sorted(gaps.values(), key=lambda g: (-len(g.people), g.region, g.record))
    return {"people": total, "living": living, "unknown": unknown, "names": names, "fit": fit,
            "more_gaps": max(0, len(worst) - MOST_GAPS),
            "gaps": [{"record": g.record, "text": f"No source you have on covers {GOOD_FOR[g.record].lower()} in "
                                                  f"{g.region}, {g.low}" + (f" to {g.high}" if g.high > g.low else ""),
                      "people": g.people,
                      "could": list(g.could)} for g in worst[:MOST_GAPS]]}


# Sets of sources ------------------------------------------------------------------------


def _can_enter(registry: Registry, config: SourceConfig | None, c: Connector) -> bool:
    kind = access(c)
    if kind in ("own", "open"):
        return True
    if kind in ("key", "setup"):
        return not registry.missing(c)
    return bool(config and config.account) or registry.enabled(c)


def profiles(registry: Registry, settings: Settings) -> list[dict[str, Any]]:
    """One-click sets, with what each would change. Web search is left as it is, because it sends names elsewhere."""
    def unrestricted(c: Connector) -> bool:
        return c.id == YOUR_OWN or bool(c.policy and c.policy.ai in ("allowed", "silent"))

    sets = [
        ("free", "Free only", "Every source that costs nothing", lambda c: access(c) != "paid"),
        ("ai", "No AI restrictions", "Only sources whose terms allow AI or do not mention it. Those with terms nobody "
         "has checked are turned off", unrestricted),
        ("access", "Everything I have access to", "Every open source, and those you have an account, a subscription "
         "or a key for", lambda c: _can_enter(registry, settings.sources.get(c.id), c))]
    result = []
    for key, name, about, wanted in sets:
        on: list[str] = []
        off: list[str] = []
        for c in registry.connectors.values():
            if c.id == "web-search" or f"source:{c.id}" in registry.settings.env.fixed:
                continue
            if wanted(c) != registry.enabled(c):
                (on if wanted(c) else off).append(c.id)
        result.append({"id": key, "name": name, "about": about, "on": on, "off": off})
    return result


def shown(db: Database, registry: Registry, settings: Settings, now: datetime) -> list[dict[str, Any]]:
    """The part of each source this page adds to what the app already tells."""
    done = records(db, registry)
    result = []
    names = {r["id"]: full(r["given"], r["surname"]) for r in db.all("SELECT id, given, surname FROM person")}
    for place, c in enumerate(sorted(registry.connectors.values(), key=registry.place)):
        config = settings.sources.get(c.id) or SourceConfig()
        policy = c.policy or Policy()
        overridden = registry.overridden(c)
        c.overridden = overridden
        result.append({
            "connector": c, "place": place, "access": access(c), "how": how(c, overridden),
            "usage": usage(c, overridden),
            "good_for": good_for(c), "where": where(c), "years": [y if y not in (0, 9999) else None for y in c.years],
            "policy": {"note": policy.note, "url": policy.url, "read": policy.read},
            "status": status(db, registry, settings, c, now), "record": done[c.id],
            "today": limits.used_today(db, c.id, now, settings.timezone), "own": c.id.startswith("own-site-"),
            "limits": config.model_dump(include={"account", "per_day", "work_from", "work_to", "who", "who_id"})
            | {"who_name": names.get(config.who_id, "")}})
    return result

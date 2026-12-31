"""What the research costs: requests and dollars for each proven link, by person and by source."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .db import Database
from .names import full

MOST = 12  # people listed


def _links(db: Database) -> list[Any]:
    """Parent links the agent proved, each with the person it is about."""
    return db.all("SELECT id, child_id, proposal_id FROM parent_link WHERE proposal_id NOT NULL "
                  "AND strength = 'proven'")


def summary(db: Database, sources: dict[str, str]) -> dict[str, Any]:
    """``sources`` gives the name of each source by its id."""
    links = _links(db)
    proven = Counter(x["child_id"] for x in links)
    requests, dollars, visits = Counter[int](), Counter[int](), Counter[int]()
    before = {"requests": 0, "dollars": 0.0}  # used before the app kept track of what each request was for
    other = {"requests": 0, "dollars": 0.0}  # tests, and records nobody in the tree was searched for
    # A deposition counts for the person whose search turned the record up, or else the one it testified about.
    of = {r["artifact_id"]: r["person_id"] for r in db.all(
        "SELECT r.artifact_id, min(p.child_id) AS person_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id "
        "JOIN reading r ON r.id = e.reading_id GROUP BY r.artifact_id")}
    of |= {r["artifact_id"]: r["person_id"] for r in db.all(
        "SELECT artifact_id, min(person_id) AS person_id FROM lead WHERE artifact_id NOT NULL GROUP BY artifact_id")}
    since = db.value("SELECT min(at) FROM usage WHERE person_id NOT NULL OR artifact_id NOT NULL")
    reading: Counter[int] = Counter()
    for u in db.all("SELECT at, person_id, artifact_id, count(*) AS n, sum(cost) AS cost FROM usage "
                    "GROUP BY person_id, artifact_id, CASE WHEN person_id IS NULL AND artifact_id IS NULL THEN at END"):
        if u["artifact_id"]:
            reading[u["artifact_id"]] += u["cost"]
        person = u["person_id"] or of.get(u["artifact_id"])
        if person:
            requests[person] += u["n"]
            dollars[person] += u["cost"]
        else:
            rest = before if u["artifact_id"] is None and (since is None or u["at"] < since) else other
            rest["requests"] += u["n"]
            rest["dollars"] += u["cost"]
    for v in db.all("SELECT person_id, count(*) AS n FROM visit WHERE person_id NOT NULL GROUP BY person_id"):
        visits[v["person_id"]] = v["n"]
    names = {p["id"]: full(p["given"], p["surname"]) for p in db.all("SELECT id, given, surname FROM person")}
    people = [{"person_id": x, "name": names[x], "requests": requests[x], "searches": visits[x],
               "dollars": round(dollars[x], 4), "proven": proven[x]}
              for x in {*requests, *visits, *proven} if x in names]
    people.sort(key=lambda x: (-x["dollars"], -x["requests"] - x["searches"], x["name"]))
    total = db.need("SELECT count(*) AS n, coalesce(sum(cost), 0) AS cost FROM usage")
    calls = db.value("SELECT count(*) FROM visit")
    count = len(links)
    return {"proven": count, "requests": total["n"], "searches": calls, "dollars": round(total["cost"], 4),
            "per_link": {"requests": round(total["n"] / count, 1), "searches": round(calls / count, 1),
                         "dollars": round(total["cost"] / count, 4)} if count else None,
            "people": people[:MOST], "more": max(0, len(people) - MOST), "before": before, "other": other,
            "sources": _sources(db, sources, reading, {x["proposal_id"] for x in links})}


def _sources(db: Database, names: dict[str, str], reading: Counter[int], proven: set[int]) -> list[dict[str, Any]]:
    calls = {r["source"]: r["n"] for r in db.all("SELECT source, count(*) AS n FROM visit GROUP BY source")}
    found: dict[str, dict[str, Any]] = {}

    def row(name: str) -> dict[str, Any]:
        return found.setdefault(name, {"name": name, "searches": 0, "artifacts": 0, "dollars": 0.0, "links": 0})

    for source, n in calls.items():
        row(names.get(source, source))["searches"] += n
    for a in db.all("SELECT id, source FROM artifact"):
        r = row(a["source"] or "Added by you")
        r["artifacts"] += 1
        r["dollars"] += reading[a["id"]]
    for e in db.all("SELECT DISTINCT e.proposal_id, a.source FROM evidence e JOIN reading r ON r.id = e.reading_id "
                    "JOIN artifact a ON a.id = r.artifact_id"):
        row(e["source"] or "Added by you")["links"] += e["proposal_id"] in proven
    return sorted(found.values(), key=lambda x: (-x["links"], -x["searches"], x["name"]))

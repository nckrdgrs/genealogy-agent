"""Scale/perf smoke test (GEN-161, halftime hardening).

Builds a synthetic ~2,000-person tree and measures the operations
Sprint 5/6 will run against real data: ``scan_gaps``, planning,
one worker task, canonical-file rewrite cost, and duplicate
detection. Kept out of the fast suite: skipped unless
``GENEALOGY_RUN_PERF=1`` is set.

Run it with::

    GENEALOGY_RUN_PERF=1 .venv/bin/python -m pytest \
        tests/test_perf_scale.py -s -q

Timings print to stdout; the recorded numbers and the write-
coalescing verdict live in PROGRESS.md (Sprint 4d). No timing
assertions — wall-clock thresholds in CI are flaky; the assertions
are that the operations complete and return sane counts.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from sqlalchemy import insert

from genealogy_agent.config import AppConfig
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.research import duplicates as dup
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    ClaimCandidate,
    MockAdapter,
    SearchResult,
)
from genealogy_agent.research.planner import plan_tasks
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree.models import (
    Citation,
    Claim,
    Family,
    Person,
    PersonFamily,
    Source,
    new_uuid,
)
from genealogy_agent.tree.store import TreeStore

pytestmark = [
    pytest.mark.perf,
    pytest.mark.skipif(
        os.environ.get("GENEALOGY_RUN_PERF") != "1",
        reason="perf smoke test; set GENEALOGY_RUN_PERF=1 to run",
    ),
]

PERSON_COUNT = 2000
# 200 surnames with varied initials/Soundex codes. (A first cut
# used Surname000..199, which all share one Soundex code and put
# all 2,000 people in one blocking bucket — a generator artefact,
# but a useful reminder that blocking quality matters at scale.)
_PREFIXES = [
    "Ash", "Baker", "Clark", "Davis", "Evans", "Frost", "Green",
    "Hall", "Ingram", "Jones", "King", "Lewis", "Moore", "Nash",
    "Owen", "Price", "Quinn", "Reed", "Smith", "Taylor", "Under",
    "Vance", "Ward", "Young", "Zimmer",
]
_SUFFIXES = ["", "son", "field", "ton", "wood", "ley", "ford", "ham"]
_ENDINGS = ["", "e", "s", "er", "man"]
# 1,000 surnames for 2,000 people (2 per surname): a 4-generation
# tree widened to 2,000 has many surnames, not 10 same-surname
# people per name. Dense-surname trees are slower in duplicate
# detection — candidate scoring measured ~9.5 ms/pair in Sprint
# 4d profiling (8,256 candidates on a 200-surname variant).
SURNAMES = [
    f"{pre}{suf}{end}"
    for pre in _PREFIXES for suf in _SUFFIXES for end in _ENDINGS
]
GIVEN = [
    "John", "Mary", "Thomas", "Elizabeth", "William", "Sarah",
    "James", "Ann", "George", "Martha", "Henry", "Jane", "Charles",
    "Emma", "Edward", "Alice", "Samuel", "Ruth", "Joseph", "Grace",
]


def _build_tree(store: TreeStore) -> str:
    """Bulk-build ~2,000 deceased persons in families. Returns root id.

    Direct bulk inserts (setup cost is not what GEN-161 measures);
    every person gets approved birth+death claims and a citation,
    except person 0, who has no birth claim (the worker's task).
    """
    source_id = new_uuid()
    persons: list[dict] = []
    claims: list[dict] = []
    citations: list[dict] = []
    families: list[dict] = []
    memberships: list[dict] = []
    ids = [new_uuid() for _ in range(PERSON_COUNT)]
    for i, person_id in enumerate(ids):
        surname = SURNAMES[i % len(SURNAMES)]
        birth_year = 1750 + (i % 150)
        persons.append({
            "id": person_id, "given_names": GIVEN[i % len(GIVEN)],
            "surname": surname, "birth_surname": "", "sex": "M",
            "status": "deceased", "privacy_flag": False,
        })
        if i != 0:
            claim_id = new_uuid()
            claims.append({
                "id": claim_id, "subject_id": person_id,
                "subject_kind": "person", "claim_type": "birth",
                "value_raw": "", "value_norm": "",
                "date_raw": str(birth_year), "date_norm": str(birth_year),
                "date_qualifier": "exact",
                "place_raw": "Millbrook", "place_norm": "millbrook",
                "status": "approved", "confidence": 90,
            })
            citations.append({
                "id": new_uuid(), "claim_id": claim_id,
                "source_id": source_id, "evidence_id": None,
                "page": "p. 1", "quote": "",
            })
        claims.append({
            "id": new_uuid(), "subject_id": person_id,
            "subject_kind": "person", "claim_type": "death",
            "value_raw": "", "value_norm": "",
            "date_raw": str(birth_year + 70),
            "date_norm": str(birth_year + 70),
            "date_qualifier": "exact",
            "place_raw": "Millbrook", "place_norm": "millbrook",
            "status": "approved", "confidence": 90,
        })
    for start in range(0, PERSON_COUNT - 3, 4):
        family_id = new_uuid()
        families.append({"id": family_id, "type": "married"})
        for offset, role in enumerate(
            ("spouse", "spouse", "child", "child")
        ):
            memberships.append({
                "person_id": ids[start + offset],
                "family_id": family_id, "role": role,
            })
    with store._engine.begin() as connection:
        connection.execute(insert(Source), [{
            "id": source_id, "title": "Parish register",
            "type": "primary", "repository": "", "url_or_path": "",
            "external_id": "", "notes": "",
        }])
        connection.execute(insert(Person), persons)
        connection.execute(insert(Family), families)
        connection.execute(insert(PersonFamily), memberships)
        connection.execute(insert(Claim), claims)
        connection.execute(insert(Citation), citations)
    return ids[0]


def _timed(label: str, fn):
    start = time.perf_counter()
    result = fn()
    elapsed = time.perf_counter() - start
    print(f"PERF {label}: {elapsed:.3f}s")
    return result, elapsed


def test_scale_perf_smoke(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data", auto_sync=False)
    root_id, build_s = _timed("build_2000_person_tree", lambda: _build_tree(store))
    stats = store.stats()
    print(f"PERF tree: {stats}")
    assert stats["persons"] == PERSON_COUNT

    config = AppConfig()
    config.tree.root_person_id = root_id
    config.research.rate_limit_seconds = 0

    scanned, _ = _timed(
        "scan_gaps", lambda: queue_module.scan_gaps(store, config=config)
    )
    print(f"PERF scan_gaps result: {scanned}")

    tasks = store.list_research_tasks(status="open")
    print(f"PERF open tasks after scan: {len(tasks)}")
    plan, _ = _timed("plan_tasks", lambda: plan_tasks(store, tasks, config))
    print(
        f"PERF plan: {len(plan.ordered)} ordered, "
        f"{len(plan.parked)} parked"
    )

    missing = next(
        t for t in tasks
        if t.type == "missing_event" and t.person_id == root_id
    )
    result = SearchResult(
        title="Birth register — John Ash, 1750, Millbrook",
        snippet="parish register entry",
        date="1750",
        record_type="register",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1750", place_raw="Millbrook"
        ),
    )
    worker = Worker(
        store, config,
        adapters=[MockAdapter({"john ash": [result]})],
        llm_client=FakeLLMClient(
            json_response={
                "supports": True, "contradicts": False, "reason": "match"
            }
        ),
        sleep=lambda s: None,
    )
    outcome, _ = _timed("worker_one_task", lambda: worker.run_task(missing))
    print(f"PERF worker outcome: {outcome}")

    _, rewrite_s = _timed("canonical_rewrite", store.write_files)
    json_size = (store.data_dir / "tree.json").stat().st_size
    ged_size = (store.data_dir / "tree.ged").stat().st_size
    print(
        f"PERF canonical files: tree.json {json_size} bytes, "
        f"tree.ged {ged_size} bytes, rewrite {rewrite_s:.3f}s"
    )

    pairs, _ = _timed(
        "detect_duplicates",
        lambda: dup.detect_duplicates(store, config),
    )
    print(f"PERF duplicate pairs at/above review threshold: {len(pairs)}")
    assert build_s >= 0  # setup timing recorded, not asserted

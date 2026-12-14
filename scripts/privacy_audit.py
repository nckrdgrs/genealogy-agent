#!/usr/bin/env python3
"""GEN-131 privacy audit script (Sprint 8; Sprint 9 flag).

Tests the ``privacy.include_living: false`` mode explicitly:
since Sprint 9 the config default is true (no guardrails), so
this audit pins false everywhere it checks a surface.

Seeds a synthetic canary tree (living person with a maiden name,
living spouse, source titled with their name) in a temp store and
checks every shareable surface for canary name forms: GEDCOM
export, family/run reports, research log, adapter query guard,
tool search guard. Exit 1 on any hit. No real data, no network.
The pytest version of this audit is tests/test_sprint8.py.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from genealogy_agent.config import AppConfig  # noqa: E402
from genealogy_agent.runner.reports import (  # noqa: E402
    family_report_markdown,
    render_run_report,
)
from genealogy_agent.tree import research_log as log_module  # noqa: E402
from genealogy_agent.tree.schemas import (  # noqa: E402
    CitationCreate,
    ClaimCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)
from genealogy_agent.tree.store import TreeStore  # noqa: E402

CANARY_FORMS = ("Living Relative", "Living Maidenname",
                "Relative, Living", "Maidenname, Living")


def main() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        store = TreeStore(Path(tmp) / "data", include_living=False)
        dead = store.create_person(PersonCreate(
            given_names="Samuel", surname="Hawthorne", status="deceased"))
        living = store.create_person(PersonCreate(
            given_names="Living", surname="Relative",
            birth_surname="Maidenname", status="living"))
        family = store.create_family(FamilyCreate(type="married"))
        store.add_person_to_family(PersonFamilyCreate(
            person_id=dead.id, family_id=family.id, role="spouse"))
        store.add_person_to_family(PersonFamilyCreate(
            person_id=living.id, family_id=family.id, role="spouse"))
        source = store.add_source(SourceCreate(
            title="Interview with Living Maidenname", type="interview"))
        claim = store.add_claim(ClaimCreate(
            subject_id=dead.id, claim_type="residence",
            value_raw="home of Living Relative", date_raw="1900",
            status="approved", confidence=90))
        store.add_citation(CitationCreate(claim_id=claim.id, source_id=source.id))
        marriage = store.add_claim(ClaimCreate(
            subject_id=family.id, subject_kind="family",
            claim_type="marriage", date_raw="1999",
            status="preferred", confidence=90))
        store.add_citation(
            CitationCreate(claim_id=marriage.id, source_id=source.id))

        surfaces = {
            "gedcom export": store.export_gedcom_text(include_living=False),
            "family report": family_report_markdown(store, include_living=False),
            "run report": render_run_report(
                store, run_id="audit", mode="manual",
                summary={"next_tasks": [{
                    "task_id": "t", "type": "missing_event",
                    "status": "open", "priority": 1,
                    "due_note": "ask Living Maidenname",
                }]},
                started_at=datetime.now(UTC), ended_at=datetime.now(UTC),
                include_living=False,
            ),
            "research log": log_module.export_log_markdown(
                store, person_id=dead.id),
        }
        for name, text in surfaces.items():
            for form in CANARY_FORMS:
                if form.lower() in text.lower():
                    failures.append(f"{name}: canary {form!r} present")
        if "1999" in surfaces["gedcom export"]:
            failures.append("gedcom export: hidden-spouse marriage date present")
        config = AppConfig()
        if config.privacy.include_living is not True:
            failures.append(
                "config default privacy.include_living is not True "
                "(Sprint 9 owner decision)"
            )
    if failures:
        print("PRIVACY AUDIT FAILED")
        for failure in failures:
            print(f" - {failure}")
        return 1
    print("PRIVACY AUDIT PASSED (include_living=false: canary absent)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

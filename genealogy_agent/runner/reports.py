"""Run + family reports (GEN-104/120, SPEC §12/§14).

- Per-run Markdown report in ``logs/runs/<run_id>/report.md``:
  tasks attempted, findings, proposals, auto-adds, errors, and
  the next tasks in the queue. The web UI lists/serves these.
- Family report: readable Markdown — people + preferred facts,
  families, research log summary, source list.

Privacy (Sprint 9): ``privacy.include_living`` defaults True, so
living persons appear in both reports. With it false (or
``include_living=False`` here) possibly-living persons are
excluded/redacted as in Sprint 8.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.privacy import (
    filter_for_export,
    is_possibly_living,
    redact_living_names,
)
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "family_report_markdown",
    "list_run_reports",
    "render_run_report",
    "run_report_path",
    "write_run_report",
]

_PRIVATE = "[possibly living — private]"


def run_report_path(logs_dir: str | Path, run_id: str) -> Path:
    return Path(logs_dir) / "runs" / run_id / "report.md"


def list_run_reports(logs_dir: str | Path) -> list[Path]:
    """Existing per-run reports, newest run directory first."""
    runs_dir = Path(logs_dir) / "runs"
    if not runs_dir.is_dir():
        return []
    return sorted(
        (p / "report.md" for p in runs_dir.iterdir()
         if p.is_dir() and (p / "report.md").is_file()),
        key=lambda p: p.parent.name,
        reverse=True,
    )


def _claims_by_person(store: TreeStore) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for claim in store.list_claims():
        if claim.subject_kind == "person":
            grouped.setdefault(claim.subject_id, []).append(claim)
    return grouped


def _redact_all(
    store: TreeStore, text: str, cutoff_years: int,
    include_living: bool = False,
) -> str:
    """Post-render sweep: every living name form (GEN-131)."""
    variants: dict[str, list[str]] = {}
    for variant in store.list_all_name_variants():
        variants.setdefault(variant.person_id, []).append(variant.value_raw)
    return redact_living_names(
        text, store.list_persons(), _claims_by_person(store),
        cutoff_years=cutoff_years, variants_by_person=variants,
        replacement=_PRIVATE, include_living=include_living,
    )


def render_run_report(
    store: TreeStore,
    *,
    run_id: str,
    mode: str,
    summary: dict[str, Any],
    started_at: datetime,
    ended_at: datetime,
    cutoff_years: int = 110,
    note: str = "",
    include_living: bool = False,
) -> str:
    """Markdown report for one shared-runner sprint (GEN-104)."""
    def clean(value: object) -> str:
        return _redact_all(
            store, str(value), cutoff_years,
            include_living=include_living,
        )

    lines = [
        f"# Run report — {run_id}",
        "",
        f"- Mode: {mode}",
        f"- Started: {started_at.isoformat()}",
        f"- Ended: {ended_at.isoformat()}",
        f"- Tasks attempted: {summary.get('tasks_attempted', 0)}"
        f" (done {summary.get('tasks_done', 0)},"
        f" parked {summary.get('tasks_parked', 0)},"
        f" blocked {summary.get('tasks_blocked', 0)})",
        f"- Findings: {summary.get('findings', 0)}",
        f"- Proposals opened: {summary.get('proposals', 0)}",
        f"- Auto-adds: {summary.get('auto_added', 0)}",
        f"- Errors: {summary.get('errors', 0)}",
    ]
    if summary.get("deadline_reached"):
        lines.append("- Sprint time cap reached; remaining tasks deferred.")
    if note:
        lines.append(f"- Note: {clean(note)}")
    scanned = summary.get("scanned") or {}
    if scanned:
        lines.append(
            "- Gap scan: {created} created, {skipped} already tracked,"
            " {conflicts_created} conflict, {duplicates_created}"
            " duplicate tasks.".format(
                created=scanned.get("created", 0),
                skipped=scanned.get("skipped", 0),
                conflicts_created=scanned.get("conflicts_created", 0),
                duplicates_created=scanned.get("duplicates_created", 0),
            )
        )
    lines += ["", "## Tasks attempted", ""]
    results = summary.get("task_results") or []
    if not results:
        lines.append("_No tasks were attempted this run._")
    for result in results:
        task = store.get_research_task(str(result.get("task_id", "")))
        who = ""
        if task is not None and task.person_id:
            person = store.get_person(task.person_id)
            if person is not None:
                grouped = _claims_by_person(store)
                who = (
                    f" — {_PRIVATE}"
                    if not include_living and is_possibly_living(
                        person, grouped.get(person.id, []),
                        cutoff_years=cutoff_years,
                    )
                    else f" — {person_display_name(person)}"
                )
        lines.append(
            f"- `{result.get('task_id', '')}`"
            f" ({task.type if task else 'unknown'}){who}:"
            f" {result.get('status', 'unknown')},"
            f" findings {result.get('findings', 0)},"
            f" proposals {result.get('proposals', 0)},"
            f" auto-adds {result.get('auto_added', 0)}"
        )
        if result.get("park_reason"):
            lines.append(f"  - Parked: {clean(result['park_reason'])}")
        if result.get("reason"):
            lines.append(f"  - Reason: {clean(result['reason'])}")
        if result.get("error"):
            lines.append(f"  - Error: {clean(result['error'])}")
    lines += ["", "## Errors", ""]
    errors = [r for r in results if r.get("error")]
    if errors:
        for result in errors:
            lines.append(
                f"- `{result.get('task_id', '')}`: {clean(result['error'])}"
            )
    else:
        lines.append("_No errors._")
    lines += ["", "## Next tasks", ""]
    next_tasks = summary.get("next_tasks") or []
    if not next_tasks:
        lines.append("_Queue is empty (or everything is parked/blocked)._")
    for item in next_tasks:
        lines.append(
            f"- `{item.get('task_id', '')}` ({item.get('type', '')},"
            f" {item.get('status', '')}, priority {item.get('priority', '')}):"
            f" {clean(item.get('due_note') or '')}"
        )
    lines.append("")
    return _redact_all(
        store, "\n".join(lines), cutoff_years,
        include_living=include_living,
    )


def write_run_report(
    logs_dir: str | Path, run_id: str, markdown: str
) -> Path:
    path = run_report_path(logs_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown, encoding="utf-8")
    return path


def family_report_markdown(
    store: TreeStore,
    *,
    include_living: bool = False,
    cutoff_years: int = 110,
    generated_at: datetime | None = None,
) -> str:
    """Readable family report (GEN-120): people, families, log, sources."""
    generated = generated_at or datetime.now(UTC)
    grouped = _claims_by_person(store)
    persons = filter_for_export(
        store.list_persons(), grouped,
        include_living=include_living, cutoff_years=cutoff_years,
    )
    visible_ids = {p.id for p in persons}
    hidden = len(store.list_persons()) - len(persons)
    lines = [
        "# Family report",
        "",
        f"Generated {generated.isoformat()}.",
    ]
    if hidden and not include_living:
        lines.append(
            f"{hidden} possibly-living person(s) excluded"
            " (pass --include-living to include them)."
        )
    lines += ["", "## People", ""]
    if not persons:
        lines.append("_No (non-living) people in the tree yet._")
    for person in sorted(persons, key=person_display_name):
        lines.append(f"### {person_display_name(person)}")
        lines.append("")
        lines.append(f"- ID: `{person.id}`  Sex: {person.sex}"
                     f"  Status: {person.status}")
        claims = [
            c for c in grouped.get(person.id, [])
            if c.status in ("preferred", "approved")
        ]
        claims.sort(key=lambda c: (c.claim_type, c.created_at))
        if not claims:
            lines.append("- No approved facts recorded.")
        for claim in claims:
            cited = ", ".join(
                detail.source.title
                for detail in citations_module.claim_citation_detail(
                    store, claim.id
                )
            )
            value = " ".join(
                part for part in
                (claim.value_raw, claim.date_raw, claim.place_raw) if part
            )
            lines.append(
                f"- **{claim.claim_type}**: {value}"
                f" ({claim.status}, confidence {claim.confidence})"
                + (f" — {cited}" if cited else " — unsourced")
            )
        lines.append("")
    lines += ["## Families", ""]
    family_lines: list[str] = []
    for family in store.list_families():
        members = []
        for membership in store.list_family_members(family.id):
            if membership.person_id not in visible_ids:
                members.append(f"{membership.role}: {_PRIVATE}")
                continue
            member = store.get_person(membership.person_id)
            if member is not None:
                members.append(
                    f"{membership.role}: {person_display_name(member)}"
                )
        if members:
            family_lines.append(
                f"- Family `{family.id}` ({family.type}): "
                + "; ".join(sorted(members))
            )
    lines += family_lines or ["_No families recorded._"]
    lines += ["", "## Research log", ""]
    tasks = store.list_research_tasks()
    by_status: dict[str, int] = {}
    for task in tasks:
        by_status[task.status] = by_status.get(task.status, 0) + 1
    lines.append(
        f"{len(tasks)} research task(s): "
        + (", ".join(f"{k} {v}" for k, v in sorted(by_status.items()))
           or "none")
        + "."
    )
    proposals = store.list_proposals()
    pending = sum(1 for p in proposals if p.status == "pending")
    lines.append(
        f"{len(proposals)} proposal(s), {pending} pending review."
    )
    runs = store.list_runs()
    if runs:
        last = runs[-1]
        lines.append(
            f"Last recorded run: `{last.run_id}`"
            f" ({last.tasks_attempted} task(s),"
            f" {last.findings_count} finding(s), {last.errors} error(s))"
            + (f" — report: {last.report_path}" if last.report_path else "")
            + "."
        )
    for task in tasks[:50]:
        note = task.due_note or task.id
        lines.append(
            f"- Task ({task.type}, {task.status},"
            f" priority {task.priority}): {note}"
        )
    lines += ["", "## Sources", ""]
    sources = store.list_sources()
    if not sources:
        lines.append("_No sources recorded._")
    for source in sorted(sources, key=lambda s: s.title):
        bits = [source.type]
        if source.repository:
            bits.append(source.repository)
        if source.url_or_path:
            bits.append(source.url_or_path)
        lines.append(f"- **{source.title}** ({'; '.join(bits)})")
    lines.append("")
    rendered = "\n".join(lines)
    # GEN-131: claim values, source titles/paths, task notes can
    # name living people indirectly — sweep the whole report.
    return rendered if include_living else _redact_all(
        store, rendered, cutoff_years, include_living=include_living
    )

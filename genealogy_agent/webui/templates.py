"""HTML rendering for the local web UI (GEN-110–114).

Plain Python string templates with ``html.escape`` — no template
engine dependency. Every value that comes from the tree is escaped;
the UI is localhost-only, but there is no reason to let a surname
break the page (or inject markup).

Pages: queue, person, tree, conflicts, research log, audit log.
"""

from __future__ import annotations

import html
from typing import Any

__all__ = ["page", "render_audit_page", "render_conflicts_page",
           "render_log_page", "render_person_page", "render_queue_page",
           "render_run_report_page", "render_runs_page",
           "render_tree_page"]

_CSS = """
body { font-family: system-ui, sans-serif; max-width: 960px;
  margin: 2em auto; padding: 0 1em; color: #1a1a1a; }
nav a { margin-right: 1em; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; }
th, td { border: 1px solid #ccc; padding: 0.4em 0.6em;
  text-align: left; vertical-align: top; }
th { background: #f0f0f0; }
.muted { color: #666; }
.badge { display: inline-block; padding: 0.1em 0.5em; border-radius: 4px;
  background: #eee; font-size: 0.9em; }
.badge.pending { background: #fff3cd; }
.badge.approved { background: #d4edda; }
.badge.rejected { background: #f8d7da; }
.badge.deferred { background: #e2e3e5; }
form.inline { display: inline; }
label { display: block; margin: 0.5em 0; }
textarea { width: 100%; }
"""


def _esc(value: object) -> str:
    return html.escape("" if value is None else str(value))


def page(title: str, body: str, *, message: str = "") -> str:
    """Full HTML page with nav. ``message`` is a one-line status note."""
    msg = f'<p class="muted">{_esc(message)}</p>' if message else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{_esc(title)} — Genealogy agent</title>
<style>{_CSS}</style></head>
<body>
<nav>
<a href="/queue">Review queue</a>
<a href="/tree">Tree</a>
<a href="/conflicts">Conflicts</a>
<a href="/audit">Audit log</a>
<a href="/runs">Runs</a>
</nav>
<h1>{_esc(title)}</h1>
{msg}
{body}
<p class="muted">Local only — this UI binds 127.0.0.1 and is never exposed.
No login: anyone on this machine can reach it, no one else can.</p>
</body>
</html>
"""


def _review_form(proposal_id: str, csrf_token: str = "") -> str:
    actions = ["approve", "reject", "approve_with_edit", "merge_duplicate",
               "keep_separate", "defer"]
    options = "".join(
        f'<option value="{a}">{a.replace("_", " ")}</option>' for a in actions
    )
    return f"""<form method="post" action="/proposals/{_esc(proposal_id)}/review">
<input type="hidden" name="csrf_token" value="{_esc(csrf_token)}">
<label>Action <select name="action">{options}</select></label>
<label>Reason (required)
<input type="text" name="reason" size="60" required></label>
<label>Reviewed by <input type="text" name="reviewed_by" size="30"></label>
<label>Edits (JSON, approve_with_edit only)
<textarea name="edits" rows="2" cols="60"></textarea></label>
<input type="submit" value="Apply review">
</form>"""


def render_queue_page(
    rows: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    *,
    status_filter: str,
    person_filter: str,
    min_confidence: int,
    include_living: bool,
    message: str = "",
    task_rows: list[dict[str, Any]] | None = None,
    csrf_token: str = "",
) -> str:
    """The review queue (GEN-111): proposals + conflicts."""
    filter_form = f"""<form method="get" action="/queue">
<label>Status <select name="status">
{"".join(
  f'<option value="{s}"{" selected" if s == status_filter else ""}>{s}</option>'
  for s in ["pending", "approved", "rejected", "deferred", "all"])}
</select></label>
<label>Person <input type="text" name="person" value="{_esc(person_filter)}"></label>
<label>Min confidence
<input type="number" name="min_confidence" value="{min_confidence}" min="0" max="100"></label>
<label><input type="checkbox" name="include_living" value="1"
{" checked" if include_living else ""}> include living persons</label>
<input type="submit" value="Filter">
</form>"""
    if not rows:
        proposal_html = "<p>No proposals match these filters.</p>"
    else:
        cells = []
        for row in rows:
            evidence_links = " ".join(
                f'<a href="/evidence/{_esc(eid)}">evidence</a>'
                for eid in row.get("evidence_ids", [])
            )
            breakdown = row.get("score_breakdown") or {}
            breakdown_html = (
                "<br>".join(
                    f"{_esc(k)}: {_esc(v)}" for k, v in sorted(breakdown.items())
                )
                if breakdown
                else '<span class="muted">no breakdown recorded</span>'
            )
            distance = row.get("distance")
            distance_html = (
                f"{distance} step(s)" if distance is not None
                else '<span class="muted">unknown</span>'
            )
            conflict_html = (
                '<span class="badge">conflict</span>'
                if row.get("has_conflict")
                else ""
            )
            form_cell = (
                _review_form(row["id"], csrf_token)
                if row["status"] in ("pending", "deferred")
                else ""
            )
            person_cell = (
                f'<a href="/person/{_esc(row["person_id"])}">{_esc(row["person_name"])}</a>'
                if row.get("person_id")
                else '<span class="muted">—</span>'
            )
            band = row.get("band") or ""
            band_html = f" ({_esc(band)})" if band else ""
            evidence_cell = evidence_links or '<span class="muted">—</span>'
            cells.append(
                "<tr>"
                f"<td><code>{_esc(row['id'])}</code></td>"
                f"<td>{person_cell}</td>"
                f"<td>{_esc(row['diff'])} {conflict_html}</td>"
                f"<td>{evidence_cell}</td>"
                f"<td>{row['confidence']}{band_html}<br>{breakdown_html}</td>"
                f"<td>{distance_html}</td>"
                f"<td><span class=\"badge {_esc(row['status'])}\">"
                f"{_esc(row['status'])}</span><br>"
                f"<span class=\"muted\">{_esc(row.get('review_note') or '')}</span></td>"
                f"<td>{form_cell}</td>"
                "</tr>"
            )
        proposal_html = (
            "<table><tr><th>Proposal</th><th>Person</th><th>Proposed change</th>"
            "<th>Evidence</th><th>Confidence + score breakdown</th>"
            "<th>Distance from approved evidence</th>"
            "<th>Status</th><th>Review</th></tr>"
            + "".join(cells)
            + "</table>"
        )
    if conflicts:
        conflict_rows = "".join(
            "<tr>"
            f"<td><a href=\"/person/{_esc(c['person_id'])}\">{_esc(c['person_name'])}</a></td>"
            f"<td>{_esc(c['claim_type'])}</td>"
            f"<td>{_esc(c['description'])}</td>"
            f"<td>{_esc(c['sources'])}</td>"
            "</tr>"
            for c in conflicts
        )
        conflict_html = (
            "<h2>Conflicts</h2>"
            "<p>Direct contradictions. Any finding touching these facts is "
            "forced to Propose, regardless of score.</p>"
            "<table><tr><th>Person</th><th>Fact</th><th>Both sides</th>"
            "<th>Sources</th></tr>" + conflict_rows + "</table>"
        )
    else:
        conflict_html = "<h2>Conflicts</h2><p>No direct contradictions found.</p>"
    if task_rows:
        task_cells = "".join(
            "<tr>"
            f"<td><span class=\"badge {_esc(t['status'])}\">"
            f"{_esc(t['status'])}</span></td>"
            f"<td>{_esc(t['type'])}</td>"
            f"<td>{_esc(t['person_name'] or '—')}</td>"
            f"<td>{_esc(t['reason'] or '(none recorded)')}"
            + (
                f"<br><span class=\"muted\">{_esc(t['hypothesis'])}</span>"
                if t.get("hypothesis") else ""
            )
            + "</td>"
            f"<td>{_esc(t['since'] or 'unknown')}</td>"
            f"<td>{t['attempts']}</td>"
            f"<td>{_esc(t['next_retry_at'] or 'when re-planned / unblocked')}</td>"
            "</tr>"
            for t in task_rows
        )
        tasks_html = (
            "<h2>Parked / blocked research tasks</h2>"
            "<table><tr><th>Status</th><th>Type</th><th>Person</th>"
            "<th>Reason</th><th>Since</th><th>Attempts</th>"
            "<th>Next retry</th></tr>" + task_cells + "</table>"
        )
    else:
        tasks_html = (
            "<h2>Parked / blocked research tasks</h2>"
            "<p>No parked or blocked research tasks.</p>"
        )
    return page(
        "Review queue",
        filter_form + proposal_html + conflict_html + tasks_html,
        message=message,
    )


def render_person_page(
    person: dict[str, Any],
    claims: list[dict[str, Any]],
    families: list[dict[str, Any]],
    variants: list[dict[str, Any]],
    *,
    private: bool,
    include_living: bool,
) -> str:
    """One person, read-only (GEN-114)."""
    if private:
        body = (
            "<p><strong>This person is possibly living and is private.</strong></p>"
            "<p>Claims, sources, and evidence are hidden. "
            'Pass <code>?include_living=1</code> to show them — the same '
            "explicit opt-in as <code>--include-living</code> on export.</p>"
        )
        return page(f"{_esc(person['name'])}", body)
    if not claims:
        claim_html = "<p>No claims recorded yet.</p>"
    else:
        rows = []
        for claim in claims:
            sources = "<br>".join(
                f'<a href="/evidence/{_esc(eid)}">{_esc(title)}</a>'
                if eid
                else _esc(title)
                for title, eid in claim["sources"]
            )
            sources_cell = sources or '<span class="muted">unsourced</span>'
            rows.append(
                "<tr>"
                f"<td>{_esc(claim['claim_type'])}</td>"
                f"<td>{_esc(claim['value_raw'])}</td>"
                f"<td>{_esc(claim['date_raw'])}</td>"
                f"<td>{_esc(claim['place_raw'])}</td>"
                f"<td><span class=\"badge {_esc(claim['status'])}\">"
                f"{_esc(claim['status'])}</span></td>"
                f"<td>{claim['confidence']}</td>"
                f"<td>{sources_cell}</td>"
                "</tr>"
            )
        claim_html = (
            "<table><tr><th>Fact</th><th>Value</th><th>Date</th><th>Place</th>"
            "<th>Status</th><th>Confidence</th><th>Sources</th></tr>"
            + "".join(rows)
            + "</table>"
        )
    variant_html = ""
    if variants:
        variant_html = "<h2>Name variants</h2><ul>" + "".join(
            f"<li>{_esc(v['variant_type'])}: {_esc(v['value_raw'])}</li>"
            for v in variants
        ) + "</ul>"
    family_html = ""
    if families:
        family_html = "<h2>Families</h2><ul>" + "".join(
            f"<li>{_esc(f['type'])} — {_esc(f['role'])} "
            f"(family <code>{_esc(f['id'])}</code>)</li>"
            for f in families
        ) + "</ul>"
    log_link = (
        f'<p><a href="/log?person={_esc(person["id"])}">Research log</a> '
        f'· <a href="/log?person={_esc(person["id"])}&amp;format=md">'
        "research log (Markdown)</a></p>"
    )
    toggle = (
        ""
        if include_living
        else f'<p><a href="/person/{_esc(person["id"])}?include_living=1">'
        "show living persons</a></p>"
    )
    body = (
        f"<p>Sex: {_esc(person['sex'])} · Status: {_esc(person['status'])} "
        f"· id <code>{_esc(person['id'])}</code></p>"
        f"<h2>Claims</h2>{claim_html}{variant_html}{family_html}{log_link}{toggle}"
    )
    return page(person["name"], body)


def render_tree_page(
    rows: list[dict[str, Any]], *, include_living: bool
) -> str:
    """Tree overview, read-only (GEN-114)."""
    if not rows:
        body = "<p>No persons in the tree yet.</p>"
    else:
        cells = "".join(
            "<tr>"
            f"<td><a href=\"/person/{_esc(r['id'])}\">{_esc(r['name'])}</a></td>"
            f"<td>{_esc(r['birth'])}</td>"
            f"<td>{_esc(r['death'])}</td>"
            f"<td>{_esc(r['status'])}</td>"
            "</tr>"
            for r in rows
        )
        body = (
            "<table><tr><th>Person</th><th>Birth</th><th>Death</th>"
            "<th>Status</th></tr>" + cells + "</table>"
        )
    toggle = (
        ""
        if include_living
        else '<p><a href="/tree?include_living=1">show living persons</a></p>'
    )
    return page("Tree", body + toggle)


def render_conflicts_page(conflicts: list[dict[str, Any]]) -> str:
    """All direct contradictions, side by side (GEN-032)."""
    if not conflicts:
        body = "<p>No direct contradictions found.</p>"
    else:
        rows = "".join(
            "<tr>"
            f"<td><a href=\"/person/{_esc(c['person_id'])}\">{_esc(c['person_name'])}</a></td>"
            f"<td>{_esc(c['claim_type'])}</td>"
            f"<td>{_esc(c['description'])}</td>"
            f"<td>{_esc(c['sources'])}</td>"
            "</tr>"
            for c in conflicts
        )
        body = (
            "<p>Any finding touching these facts is forced to Propose, "
            "regardless of score (SPEC §8).</p>"
            "<table><tr><th>Person</th><th>Fact</th><th>Both sides</th>"
            "<th>Sources</th></tr>" + rows + "</table>"
        )
    return page("Conflicts", body)


def render_log_page(
    title: str, entries: list[dict[str, Any]], *, markdown_href: str
) -> str:
    """Research log view (GEN-031)."""
    if not entries:
        body = "<p>No research logged yet.</p>"
    else:
        items = "".join(
            f"<li><strong>{_esc(e['kind'])}</strong> "
            f"({_esc(e['created_at'])}): {_esc(e['text'])}</li>"
            for e in entries
        )
        body = f"<ul>{items}</ul>"
    body += f'<p><a href="{markdown_href}">Download as Markdown</a></p>'
    return page(title, body)


def render_audit_page(
    rows: list[dict[str, Any]], *, csrf_token: str = ""
) -> str:
    """Recent audit-log entries, with Undo where reversible (GEN-113)."""
    if not rows:
        body = "<p>No audit entries yet.</p>"
    else:
        cells = []
        for row in rows:
            undo = ""
            if row["reversible"]:
                undo = (
                    f'<form class="inline" method="post" '
                    f'action="/audit/{_esc(row["id"])}/undo">'
                    f'<input type="hidden" name="csrf_token" '
                    f'value="{_esc(csrf_token)}">'
                    '<input type="submit" value="Undo">'
                    "</form>"
                )
            cells.append(
                "<tr>"
                f"<td>{_esc(row['timestamp'])}</td>"
                f"<td>{_esc(row['actor'])}</td>"
                f"<td>{_esc(row['action'])}</td>"
                f"<td>{_esc(row['entity_type'])} {_esc(row['entity_id'])}</td>"
                f"<td>{undo}</td>"
                "</tr>"
            )
        body = (
            "<table><tr><th>When</th><th>Actor</th><th>Action</th>"
            "<th>Entity</th><th></th></tr>" + "".join(cells) + "</table>"
            "<p>Undo reverts the change from the audit log's before/after "
            "record. The revert itself is logged.</p>"
        )
    return page("Audit log", body)


def render_runs_page(
    rows: list[dict[str, Any]], *, csrf_token: str = "", message: str = ""
) -> str:
    """Run reports + manual trigger (GEN-103/104)."""
    form = f"""<form method="post" action="/runs/manual">
<input type="hidden" name="csrf_token" value="{_esc(csrf_token)}">
<label>Max tasks <input type="number" name="max_tasks" value="1"
 min="1" max="100"></label>
<input type="submit" value="Run research sprint now">
</form>
<p class="muted">Manual runs use the same shared runner and report
as daemon/cron runs. The sprint runs synchronously; findings go to
the review queue, nothing is auto-added by default.</p>"""
    if rows:
        items = "".join(
            f'<li><a href="/runs/{_esc(r["run_id"])}">{_esc(r["run_id"])}</a>'
            f' <span class="muted">{_esc(r.get("modified", ""))}</span></li>'
            for r in rows
        )
        listing = f"<ul>{items}</ul>"
    else:
        listing = "<p>No run reports yet.</p>"
    return page("Runs", form + listing, message=message)


def render_run_report_page(run_id: str, markdown: str) -> str:
    """One run report, escaped (GEN-104)."""
    body = f"<pre>{_esc(markdown)}</pre>"
    body += '<p><a href="/runs">All runs</a></p>'
    return page(f"Run report {run_id}", body)

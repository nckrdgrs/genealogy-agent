# Validation Checklist — genealogy-agent v1.0.0

Every implemented functionality, how to test it, and what should
happen. Check items off as you verify them on your machine.

**Setup assumed:** fresh copy of the project, venv created,
`pip install -e ".[dev]"`, `config.yaml` copied from
`config.example.yaml`, model configured in `.env` (or
`genealogy_agent/llm/config.py`). Items marked **[model]** need
your Ollama running. **[network]** items query real providers.
Daemon service management is Linux/systemd-only (owner
decision 2026-12-13).

Tip: use a scratch copy of the project for destructive tests
(undo, merge, daemon) and your real tree only where noted.

---

## 1. Install & basics

- [ ] **Version**
  - Test: package installs and reports its version.
  - How: `genealogy version`
  - Expected: prints `1.0.0`.
- [ ] **Status (empty tree)**
  - Test: status works before seeding.
  - How: `genealogy status`
  - Expected: shows no tree seeded yet, hybrid architecture as
    shipped default, console log level, daemon not running,
    config file path. No crash.
- [ ] **Status JSON**
  - Test: machine-readable status, clean stdout.
  - How: `genealogy status --json`
  - Expected: pure JSON on stdout (log lines, if any, on stderr
    only); includes `console_log_level` and architecture fields.
- [ ] **Full test suite**
  - Test: shipped tests pass on your machine.
  - How: `python -m pytest -q`
  - Expected: all passed (579 + 1 skipped perf test at Sprint 10).

## 2. Configuration

- [ ] **Config strictness**
  - Test: typos in config fail fast.
  - How: add a bogus key to `config.yaml`, run `genealogy status`.
  - Expected: clear configuration error naming the key, exit 2.
    Remove the key afterwards.
- [ ] **Invalid enum value**
  - Test: bad architecture value rejected.
  - How: set `llm.architecture: banana`, run `genealogy status`.
  - Expected: configuration error naming `llm.architecture`.
- [ ] **Terminal logging verbosity**
  - Test: `logging.console_level` controls stderr logs.
  - How: set `console_level: WARNING`, run `genealogy status`;
    then `DEBUG`; then `OFF`.
  - Expected: WARNING = quiet; DEBUG = verbose log lines on
    stderr; OFF = no console logs. File logs in `logs/` are
    written in all three cases.
- [ ] **Verbose/quiet flags**
  - Test: per-run override.
  - How: `genealogy -v status`, `genealogy -q status`,
    `genealogy -v -q status`.
  - Expected: DEBUG logs / WARNING-only / error exit 2 for both
    flags together.
- [ ] **Command narration (Sprint 10)**
  - Test: every command says what it is doing, per verbosity.
  - How: `genealogy scan-gaps` (default INFO), then
    `genealogy -v scan-gaps`, then `genealogy -q scan-gaps`;
    spot-check `plan`, `run-once --max-tasks 1`, `import-gedcom`,
    `backup`, `duplicates`, `queue --json`.
  - Expected: INFO = steps with counts on stderr as it works
    (scan-gaps: persons examined, gaps by type, tasks created);
    DEBUG adds per-person/per-task detail; WARNING = no INFO
    narration, final result line still on stdout. `--json`
    stdout parses as pure JSON at every level.
- [ ] **Secrets not in repo**
  - Test: no credentials shipped.
  - How: check `.env` is gitignored and absent from the zip;
    model in repo code is `change-me`.
  - Expected: only `.env.example` present; no API keys anywhere.

## 3. LLM connection [model]

- [ ] **LLM smoke**
  - Test: endpoint + model reachable.
  - How: `genealogy llm-smoke`
  - Expected: a short reply (e.g. "ok") with latency in ms.
- [ ] **Placeholder model behaviour**
  - Test: unconfigured model fails clearly, not silently.
  - How: temporarily unset your model env, run `llm-smoke` and
    `d7-harness` (no `--fake`).
  - Expected: clear "model not configured / placeholder" message
    with instructions; no fake results.

## 4. Seeding & GEDCOM import

- [ ] **Seed starting person**
  - Test: seed from user facts.
  - How: `genealogy seed --interactive` (or `--file seed.json`)
    with your starting-person facts (per README), then
    `genealogy status`.
  - Expected: tree seeded, root person set, facts approved at
    confidence 100.
- [ ] **Seed refuses non-empty tree**
  - Test: no accidental overwrite.
  - How: run `genealogy seed --interactive` again (and
    `genealogy seed --file <seed.json>`).
  - Expected: immediate refusal with clear message, before any
    questions are asked; tree unchanged.
- [ ] **GEDCOM import (your real file)**
  - Test: real 5.5.1 import incl. BOM tolerance.
  - How: `genealogy import-gedcom --file yourfile.ged`
  - Expected: imports without error; persons/families/claims
    counts printed; warnings aggregated by tag (short list, not
    hundreds of lines). Imported claims are *proposed* at
    confidence 50, never auto-verified.
- [ ] **Import idempotency**
  - Test: re-import creates no duplicates.
  - How: run the same import again.
  - Expected: no new persons/claims created (or counts show
    already-present), tree unchanged.
- [ ] **Undo import**
  - Test: import is reversible.
  - How: note the import run id, `genealogy undo-import <run-id>`,
    then `genealogy status`.
  - Expected: imported data removed; pre-import data intact.
- [ ] **Ancestry GEDCOM detection**
  - Test: Ancestry exports recognised, never trusted.
  - How: import an Ancestry-exported .ged (if you have one).
  - Expected: reported as Ancestry source; claims still proposed
    at 50, not verified.
- [ ] **Local file import**
  - Test: evidence vault import + hashing.
  - How: `genealogy import-files <a .txt/.md file>`, check
    `data/evidence/`.
  - Expected: file stored content-addressed by SHA-256;
    re-importing the same file does not duplicate it.

## 5. Tree inspection (CLI)

- [ ] **Person view**
  - Test: one person with facts + sources.
  - How: `genealogy search "<surname>"` to get an id, then
    `genealogy person <id>` (and `--json`).
  - Expected: facts with status/confidence and citations shown;
    living people shown in full by default
    (`privacy.include_living: true`).
- [ ] **Local search**
  - Test: name/birth/place search, no provider queries.
  - How: `genealogy search "Name" --born 1840-1850 --place Town`
  - Expected: matching local people only; works offline.
- [ ] **Claims list**
  - Test: discover claim ids for citations.
  - How: `genealogy claims` (try `--person <id>`, `--status
    proposed`, `--type birth`, `--json`).
  - Expected: id, person, type, value, date, place, status,
    confidence, citation count per claim.
- [ ] **Citations list**
  - Test: citations for one claim (id from `genealogy claims`).
  - How: `genealogy citations --claim <claim-id>`
  - Expected: source, page/quote, evidence link listed.
- [ ] **Unsourced claims**
  - Test: find facts with no citation.
  - How: `genealogy unsourced`
  - Expected: list of uncited claims (imported GEDCOM claims
    have import citations; seeded/approved facts may appear
    until sourced).
- [ ] **Conflicts**
  - Test: contradictions surfaced, not overwritten.
  - How: `genealogy conflicts`
  - Expected: single-valued facts with competing claims listed
    side by side; nothing auto-resolved.
- [ ] **Research log**
  - Test: per-person/fact audit of searches.
  - How: after a research run, `genealogy log --person <id>`
    (check `--help` for exact flags).
  - Expected: searches incl. negative results (`no_result` with
    exact query) listed in order.

## 6. Export & backup

- [ ] **GEDCOM export**
  - Test: round-trip export.
  - How: `genealogy export --format gedcom --out tree.ged`,
    open the file; re-import into a scratch copy.
  - Expected: valid GEDCOM, living people included by default;
    with `privacy.include_living: false` they are excluded.
- [ ] **JSON export privacy gate**
  - Test: JSON export follows include_living.
  - How: `genealogy export --format json --out tree.json`.
  - Expected: succeeds by default (include_living true); with
    `privacy.include_living: false` it refuses unless
    `--include-living` is added.
- [ ] **Backup**
  - Test: timestamped backup with manifest.
  - How: `genealogy backup`, inspect the backup folder.
  - Expected: SQLite + data + evidence copied, `manifest.json`
    with per-file SHA-256, sensitivity warning printed, restore
    instructions shown. Nothing deleted.

## 7. Research queue & planning

- [ ] **Scan gaps**
  - Test: tasks opened per gap, idempotent.
  - How: `genealogy scan-gaps` twice; `genealogy queue`.
  - Expected: first run opens tasks (missing birth/death/
    marriage/parents, unsourced, duplicates); second run opens
    no duplicates. Queue listed by priority.
- [ ] **Planner strategies (D4)**
  - Test: BFS / priority / DFS selectable.
  - How: set `research.strategy` to each value in turn
    (`bfs` / `priority` / `dfs`); `genealogy plan` each time.
  - Expected: task order changes per strategy; `priority` is
    the default; D10 decay visible for far-from-approved tasks.
- [ ] **Parked / blocked tasks (Sprint 10)**
  - Test: waiting tasks are viewable with reasons.
  - How: after a run that parks/blocks something (or with
    far-from-evidence tasks), `genealogy queue --parked`,
    `genealogy queue --blocked`, `genealogy queue --parked --json`,
    `genealogy status`, web UI `/queue`.
  - Expected: each task shows type, person, reason, since,
    attempts, next retry (or "when re-planned / unblocked"),
    hypothesis. Status shows parked/blocked counts; web UI
    lists them. Empty state says so plainly.
- [ ] **Queue JSON**
  - Test: `genealogy queue --json` is pure JSON on stdout.

## 8. Research runs [model]

- [ ] **Run once (hybrid default)**
  - Test: one sprint end-to-end.
  - How: enable at least the local-files source (or WikiTree,
    see §10), `genealogy run-once`.
  - Expected: tasks attempted within bounds (≤10 tasks,
    ≤5 searches/task, ≤10 LLM calls/task), proposals created
    for review, nothing auto-added, report written to
    `logs/runs/<run-id>/report.md`.
- [ ] **Manual trigger**
  - Test: `genealogy manual` behaves like run-once.
  - Expected: same runner, same report format.
- [ ] **Run report content**
  - Test: report completeness + living redaction.
  - How: open the latest `logs/runs/*/report.md`.
  - Expected: attempted/done/parked/blocked, findings,
    proposals, errors, next tasks. Living names appear by
    default; none with `privacy.include_living: false`.
- [ ] **Idempotency across runs**
  - Test: second sprint opens no duplicate proposals.
  - How: `genealogy run-once` again immediately.
  - Expected: no duplicate proposals for the same findings.
- [ ] **Architecture switch (D7)**
  - Test: each architecture selectable and functional.
  - How: set `llm.architecture` to `pipeline`, `tool-calling`,
    `hybrid`, `test` in turn; `genealogy status` +
    `genealogy run-once --max-tasks 1` each time.
  - Expected: status shows the selected architecture; each run
    completes or parks cleanly; proposals only, never auto-add
    (except legacy `test` if auto-add explicitly enabled).
- [ ] **No-LLM behaviour**
  - Test: research without a model degrades honestly.
  - How: unset model, `genealogy run-once --max-tasks 1`.
  - Expected: typed candidates recorded as leads; nothing
    proposed; no invented facts.

## 9. Scoring & duplicates

- [ ] **Score breakdown (D6)**
  - Test: finding score is auditable.
  - How: `genealogy score --finding <id>` after a run; switch
    `scoring.method` between weighted/bayesian/both and repeat.
  - Expected: method, score, band (high ≥85 / medium ≥60 /
    lead ≥40 / discard <40), full factor breakdown.
- [ ] **Duplicate scan (D5)**
  - Test: candidate pairs with breakdown; no auto-merge.
  - How: `genealogy duplicates` (and `--judge` with model).
  - Expected: pairs listed with fuzzy score breakdown;
    same-name different-person pairs listed but not merged;
    nothing merged without your review.
- [ ] **Keep-separate memory**
  - Test: rejected pair never re-proposed.
  - How: keep a pair separate in review, re-run
    `genealogy duplicates` / `scan-gaps`.
  - Expected: that pair no longer appears.

## 10. Real data providers [network]

- [ ] **WikiTree search**
  - Test: real adapter, public profiles only.
  - How: enable `sources.wikitree`, run a sprint on a task for
    a deceased ancestor likely on WikiTree.
  - Expected: results paced ≥2 s apart, cached (second run
    same query = cache hit, no new request), citations attached
    to proposals, living/non-public profiles skipped.
- [ ] **Chronicling America**
  - Test: newspaper search actually filters.
  - How: confirm `sources.public_archives` is enabled
    (Chronicling America; default-on), run a sprint.
  - Expected: results match name + date range (not millions of
    unfiltered hits); mentions corroborate only, no claim
    proposed from a newspaper mention alone.
- [ ] **Local files source**
  - Test: vault search as a provider.
  - How: import a text file mentioning an ancestor, enable
    `sources.local_files`, run a sprint.
  - Expected: citation lands on the hash-verified evidence file.
- [ ] **Disabled source never queried**
  - Test: config enable/disable honoured.
  - How: disable a source, run a sprint, check run report/log.
  - Expected: disabled provider absent from searches.
- [ ] **Rate limiting across processes**
  - Test: daemon + manual don't double-hit a provider.
  - How: start daemon, immediately `genealogy run-once`.
  - Expected: provider requests stay paced (check timestamps
    in logs); no burst.

## 11. Review queue (web UI + CLI)

- [ ] **Web UI starts, localhost only**
  - Test: `genealogy webui`, open the printed URL.
  - Expected: binds 127.0.0.1 only; queue, tree, person, runs
    pages load; living people shown (redacted only with
    `privacy.include_living: false`).
- [ ] **Review actions**
  - Test: approve / reject / approve-with-edit / merge /
    keep-separate / defer, reason required.
  - How: act on proposals in the UI (scratch tree).
  - Expected: each action applies, requires a reason, is
    audit-logged; rejected proposals never reappear.
- [ ] **CLI review**
  - Test: `genealogy review approve|reject|defer|merge|
    keep-separate|edit <proposal-id> --note "<reason>"`
    mirror the UI (proposal id + `--note` required).
- [ ] **Undo audit**
  - Test: `genealogy undo-audit <entry-id>` reverts an action
    (including a merge) to the prior state.
- [ ] **Manual run from web UI**
  - Test: trigger a sprint from `/runs`.
  - Expected: sprint runs, report appears in the runs list.
- [ ] **CSRF protection**
  - Test: POSTs without token rejected (optional, technical).
  - Expected: 403; normal UI use unaffected.

## 12. Daemon & scheduling (service: Linux/systemd only)

- [ ] **Daemon start/status/stop**
  - How: `genealogy daemon start`, `genealogy daemon status`,
    `genealogy daemon stop`.
  - Expected: starts detached, status shows running + pid,
    stop is graceful; `logs/daemon.log` written.
- [ ] **Single instance**
  - How: `genealogy daemon start` twice.
  - Expected: second start refused ("already running").
- [ ] **Quiet hours & interval**
  - Test: config honoured.
  - How: set a short interval + quiet hours covering now;
    watch `logs/daemon.log`.
  - Expected: no sprint during quiet hours; sprints on
    interval outside them. Restore sane values after.
- [ ] **Crash resume**
  - Test: kill the daemon mid-sprint, restart it.
  - Expected: in-progress tasks resume/park cleanly; no
    duplicate proposals; canonical files reconcile.
- [ ] **Daemon service install/enable/disable/uninstall**
  - How: `genealogy daemon install` (twice — idempotent),
    `genealogy daemon status`, `genealogy daemon enable`,
    `genealogy daemon disable`, `genealogy daemon uninstall`.
  - Expected: unit at
    `~/.config/systemd/user/genealogy-agent.service`; install
    does not enable/start; enable = autostart at login, does
    not start now; disable does not stop a running daemon;
    uninstall stops/disables and removes the unit. On
    non-Linux: clear unsupported-platform message.
- [ ] **Cron**
  - Test: scheduled `run-once` per README examples.
  - Expected: runs unattended, exits, report written.
- [ ] **Unattended soak**
  - Test: daemon left running for a week.
  - Expected: sprints on schedule, reports accumulate, no
    duplicates, no runaway provider traffic, tree only changes
    via your approvals.

## 13. D7 harness

- [ ] **Fake smoke**
  - How: `genealogy d7-harness --fake --repeats 1 --no-smoke`
  - Expected: completes ~1 min, all three architectures scored,
    report labelled not-evidence; no network, no provider calls.
- [ ] **Real harness [model]**
  - How: `genealogy d7-harness`
  - Expected: smoke + 3 repeats on the fixture with mock
    adapters (still no real providers); `d7-harness-report.md`
    + JSON with correct facts, false merges, hallucinations,
    calls/task, decision-rule outcome. Default unchanged
    unless you pass `--apply-default`.

## 14. Privacy — `privacy.include_living` (spot checks)

- [ ] **Default true: living fully operable**
  - Test: with shipped config, a living person appears in
    `genealogy person/search/claims`, web UI, exports, and
    reports; research tasks about them run normally.
- [ ] **False: guardrails restored**
  - How: set `privacy.include_living: false`, restart/re-run.
  - Expected: living person redacted/hidden in person/search/
    claims/UI; JSON export refuses without `--include-living`;
    task about a living relative produces no provider query
    naming them; judges refuse living pairs.
- [ ] **Invalid value fails fast**
  - How: set `privacy.include_living: banana`, `genealogy status`.
  - Expected: configuration error naming the key.
- [ ] **Privacy audit script**
  - How: `python scripts/privacy_audit.py`
  - Expected: PASSED.
- [ ] **Log redaction**
  - Test: set a dummy API key env var, trigger an error,
    check logs.
  - Expected: key value never appears in `logs/` or terminal.

## 15. Family report & docs

- [ ] **Family report**
  - How: `genealogy report --out family.md`, read it.
  - Expected: people + approved facts, families, research-log
    summary, source list; living included by default.
- [ ] **README first-run**
  - Test: follow README from a fresh copy on a clean folder.
  - Expected: every step works as written.
- [ ] **Source guide / log template**
  - Test: `docs/SOURCE_GUIDE.md` matches actual adapter
    behaviour you observed in §10.

## 16. Acceptance gate (SPEC §19 / G1–G7)

- [ ] **G1**: verified tree back 4 generations on your real
  seeded tree, all lines, via proposals you approved.
- [ ] **Daemon service on Linux** proven (§12).
- [ ] **Week soak** proven (§12).
- [ ] **Tag v1.0** on GitHub once the above pass.

---

*Generated 2026-12-08 for v1.0.0; updated Sprint 9 (2026-12-13). If an item fails,
note the command, config values (no secrets), and the exact
error — that's a bug report.*

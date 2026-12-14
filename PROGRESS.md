# Progress Report — Genealogy Agent

A record of what has been built and verified in this project. It is a
log of delivered work only — not a todo list, not a plan, and not a
place for upcoming work. Anything not listed here has not been built.

Last updated: 2026-12-13 (Sprint 9 validation fixes delivered).

## Status

- Sprint 0 — delivered 2026-12-07, validated by the owner on their machine.
- Sprint 1 — delivered 2026-12-07, validated by the owner on their machine.
- Sprint 2 — delivered 2026-12-07, validated by the owner on their machine.
- Sprint 3 — delivered 2026-12-07, validated by the owner on their machine.
- Sprint 4a — delivered 2026-12-08, validated by the owner on their machine.
- Sprint 4b — delivered 2026-12-08, awaiting the owner's validation.
- Sprint 4c — delivered 2026-12-08, awaiting the owner's validation.
- Sprint 4d — halftime hardening (GEN-153–162), delivered
  2026-12-08, awaiting the owner's validation.
- Sprint 5a — real source adapters (GEN-081/083/084/130/132/163),
  delivered 2026-12-08, awaiting the owner's validation. Built in
  parallel with the owner's Sprint 4d validation, at their
  direction. FamilySearch GEN-082 remains deferred.
- Sprint 5a.2 — terminal logging verbosity (GEN-164–166),
  delivered 2026-12-08, validated by the owner ("things seem to
  be working", 2026-12-08).
- Sprint 6 — execution modes, reports & backup
  (GEN-100–104/120–122), delivered 2026-12-08, awaiting the
  owner's validation (incl. the unattended-week soak).
- Sprint 6.1 hotfix — GEDCOM UTF-8 BOM tolerance, delivered
  2026-12-08 after the owner hit `not a GEDCOM line:
  '\ufeff0 HEAD'` importing a Windows-saved .ged file. Parser
  strips a leading BOM; import reads `utf-8-sig`. Two
  regression tests; suite 494 passed + 1 skipped.
- Sprint 7a — D7 seam, skills file, guarded tools, structured
  pipeline, verifier (GEN-092/093/094/098), delivered
  2026-12-08, awaiting the owner's validation. D7 decided
  2026-12-08: all three architectures config-selectable.
- Sprint 7b — tool-calling, hybrid, D7 harness
  (GEN-095/096/097 + GEN-141/142/143), delivered 2026-12-08.
- Sprint 8 — hardening & v1.0 prep (GEN-131/150/151/152 +
  GEDCOM tag warnings), delivered 2026-12-08, awaiting the
  owner's validation. **Default architecture is `hybrid`** —
  the owner chose it directly 2026-12-08, not from harness
  evidence. Version 1.0.0; SPEC §19 real-tree criteria are
  explicitly pending owner validation (see Sprint 8 section).
- Sprint 9 — validation fixes (GEN-167–171), delivered
  2026-12-13 from owner validation feedback: daemon service
  commands (Linux/systemd only), ms-validator.sh removed,
  seed refusal fixed, living guardrails behind
  `privacy.include_living` (default true), `genealogy claims`.

## Sprint 0 — Repo skeleton, config, logging, CLI, LLM client (GEN-001/002/003/004/090)

Built and verified 2026-12-07.

- Repo skeleton: Python 3.12+, `pyproject.toml`, MIT license, README,
  `.gitignore`, `config.yaml` / `config.example.yaml`, `.env.example`.
- Config: Pydantic v2 models, `extra="forbid"` (unknown keys fail fast),
  missing `config.yaml` falls back to built-in defaults. Auto-add is OFF
  by default. Defaults include generations target 4, research strategy
  `priority`, scoring `weighted`, duplicates `both`, execution `daemon`,
  evidence decay 0.85 per step, 3-step limit.
- Logging: rotating `logs/agent.log`, per-run `logs/runs/<run_id>/run.log`,
  run id on every line, secret-redacting filter. `logs/audit.jsonl`
  writer exists; no state-changing command wrote to it yet at this point.
- CLI (Typer): `genealogy status`, `genealogy status --json`,
  `genealogy llm-smoke`, `genealogy version`.
- LLM client: OpenAI-compatible httpx client (`complete`, `complete_json`),
  retries on 429/5xx, invalid JSON retried once then fails, `trust_env=False`,
  API key from env only, never logged. `FakeLLMClient` for tests. Only
  `client.py` imports httpx.
- Verification: 42 pytest tests passed; ruff clean; mypy --strict clean
  (14 source files). Fresh-extract smoke test passed.

## Sprint 1 — Core store: fact-centric + hybrid sync (GEN-010–016)

Built and verified 2026-12-07.

- Persons/families: `persons` (UUID, names, sex, living/deceased/unknown,
  privacy flag), `families`, `person_family` (child/spouse), `external_ids`
  (FamilySearch/Ancestry as external identifiers only, never the key).
  Migration 001 (`create_all` + `schema_migrations` row, no Alembic).
- Claims (D2): every fact is its own claim row (subject, claim_type,
  value/date/place raw + normalised, qualifier, status
  proposed/approved/rejected/preferred, confidence). Person rows hold no
  birth/death dates. Conflicting claims coexist and are listable.
  Preferred-claim selector with an explicit rule, logged to the audit log.
- Uncertain dates, name variants, places: parser for `abt 1842`,
  `bef 1900`, `aft 1850`, `1840–1850`, `Q1 1871`, ISO dates, day-month-year,
  month-year. Name-variant table (aka/maiden/married/spelling/birth).
  Cosmetic place normalisation, no external gazetteer. Round-trip
  preserves raw text.
- Sources, citations, evidence vault (D3): `sources`, `citations`
  (fact → source → evidence), `evidence` (file path, SHA-256, MIME,
  extracted text). Originals are only ever read, never modified. Stored
  files are content-addressed by hash and verified on every read.
- Provenance: `research_tasks`, `hypotheses`, `findings`, `proposals`,
  `audit_log`, `runs`. Every tree change writes an audit-log row with
  before/after JSON.
- Hybrid sync (D1): `data/tree.json` (full canonical copy) and
  `data/tree.ged` (GEDCOM 7 export view, preferred claims only) written
  after every store mutation and on export/backup. Atomic temp+rename
  writes. Divergence resolves by newer approved-change timestamp, then
  revision, then content hash; both-sides-changed resolves to SQLite,
  always logged. A file-only rebuild reproduces identical
  persons/claims/citations (tested).
- Privacy: born under 110 years ago with no death date counts as possibly
  living and is private. GEDCOM export and reports exclude living persons
  unless `--include-living` is passed. Adapter guard blocks living-person
  data from source adapters.
- New commands: `genealogy backup`, `genealogy export --format gedcom|json
  [--include-living]`; `genealogy status` reports tree stats and sync status.
- Verification: 151 pytest tests passed (42 from Sprint 0 + 109 new);
  ruff clean; mypy --strict clean (21 source files). Fresh-extract smoke
  test passed.
- Fix after delivery: two tests assumed the model would always be the
  `change-me` placeholder and failed once the owner set a real model.
  Both now pin their own config and pass with either a placeholder or a
  real model (verified 151 passed both ways).

## Sprint 2 — Seed & GEDCOM (GEN-020–024, GEN-140)

Built and verified 2026-12-07.

- Seed: `genealogy seed --interactive` / `--file seed.json`. Pydantic
  seed schema; creates the root person plus parents/grandparents as
  claims with status `approved`, confidence 100, cited to a
  `User-supplied facts` source. Families derived from the stated links.
  Logged as run 0. Seeding into a non-empty tree is refused. Blank
  fields stay unknown — the agent never invents seed facts.
- GEDCOM 7 import: in-house parser (`gedcom_parse.py`, `gedcom_import.py`),
  `genealogy import-gedcom`. Creates persons/families/claims with
  citations where present. Imported claims start `proposed`, confidence 50.
  GEDCOM 5.5.1 imports best-effort with warning logs for lossy fields.
  Unparseable dates are kept verbatim with an empty norm, never guessed.
  Re-import is idempotent. `genealogy undo-import <run_id>` reverses an
  import run (vault files are never deleted by undo — only rows).
- Ancestry path: auto-detected from the file header (`SOUR Ancestry.com`
  or `_APID` tags). Ancestry facts are claims with source `Ancestry`, never
  verified on import. `_APID`/`_UID` kept as external ids. No Ancestry
  login or scraping. Download steps documented in the README. Tested with
  a synthetic Ancestry-style GEDCOM.
- GEDCOM 7 export: all event types (including `EVEN`+`TYPE`), person/family/
  source notes, name variants, citation quotes. Export → import round-trip
  on the golden fixture loses nothing: 30 persons, 10 families, 115 claims,
  115 citations.
- Local file import: `genealogy import-files` for
  `.ged/.csv/.pdf/.jpg/.png/.tiff/.txt/.md`. `.ged` routes to the GEDCOM
  import; other files are hashed and vaulted (original never modified).
  Transcriptions table (migration 002): verbatim text + normalised
  extraction, method labelled (`verbatim` / `none` for binary — no OCR or
  PDF extraction in v1, nothing invented). Reversible via the same undo
  mechanism.
- Golden fixture (GEN-140): 30 synthetic people (29 Hawthornes of
  fictional Millbrook, Alder County, plus 1 distractor), 10 families,
  115 claims, 115 citations, 7 sources; 4 generations from root Elias;
  census (1850/1880/1900) and birth records cited. Distractor: a second
  Thomas Hawthorne, b. 1845 in Cedar County, vs the real Thomas, b. 1842
  in Millbrook — tests assert the two stay separate persons with no
  family link, including after GEDCOM import. No real living-person data.
- New commands: `seed`, `import-gedcom`, `undo-import`, `import-files`.
- Verification: 200 pytest tests passed (158 from Sprints 0–1 + 42 new);
  ruff clean; mypy --strict clean (26 source files). Fresh-extract smoke
  test passed. CLI end-to-end checked: seed → status → import-files →
  import-gedcom (fixture) → undo-import, with undo restoring the
  seeded-only tree.
- Bugs found and fixed during verification: export dropped multi-valued
  facts (a second residence was lost in round-trip) — single-valued facts
  still export preferred-only; multi-valued facts (residence, occupation,
  immigration, military, relationship) now export every approved/preferred
  claim, oldest first. A name claim in GEDCOM form exported with a double
  slash. Citation children (`PAGE`/`DATA`/`TEXT` under `SOUR`) were
  wrongly flagged as unmapped tags.

## Sprint 3 — Evidence, citations & web UI review (GEN-030–032, GEN-110–114)

Built and verified 2026-12-07.

- Citation workflow (GEN-030): a claim may have any number of
  citations (source + evidence + page + quote); claims with 0
  citations are listed as unsourced (`genealogy unsourced`,
  `genealogy citations --claim <id>`). Rejected claims are not
  listed as unsourced — a rejected fact is judged wrong, not a gap.
- Research log (GEN-031): per-person and per-fact log views (CLI +
  web UI) built on the Sprint 1 provenance tables
  (`research_tasks` → `hypotheses` → `findings`), no duplicate log
  tables. `log_search` records one search as task + hypothesis +
  finding; a negative search is a finding with outcome `no_result`
  carrying the exact query and date range (FR-R5). Markdown export
  (`genealogy log --person <id> | --claim <id> [--out FILE]`,
  `/log?format=md`).
- Conflict display (GEN-032): direct contradictions are two
  approved/preferred claims about the same subject and single-valued
  fact (birth, death, burial, baptism, marriage, divorce) with
  different values. Multi-valued facts (residence, occupation, …)
  never conflict; `name` claims never conflict (variants, not
  contradictions). Any finding touching a contradicted fact is
  forced to Propose regardless of score, and a pending proposal is
  opened (`force_propose_on_conflict`). Each conflict syncs to an
  open `conflict` research task (`genealogy conflicts`,
  `genealogy queue`, conflicts section on the queue page).
- Evidence distance (D10): BFS over the person/family graph to the
  nearest person with approved evidence (an approved/preferred claim
  with ≥1 citation). Proposed claims do not count. Distance `None`
  (no approved evidence anywhere reachable) parks the hypothesis
  (decayed priority 0.0). Priority decays as
  `base * (decay ^ distance)`.
- Web UI skeleton (GEN-110): FastAPI + uvicorn (chosen because it is
  Pydantic-native like the rest of the codebase, and its TestClient
  runs on httpx, already a dependency; `python-multipart` is required
  for form posts). `genealogy webui` starts it; it binds 127.0.0.1
  only — the host is a constant, not a setting, so no config value
  can expose it; `--host` other than 127.0.0.1/localhost is refused.
  No auth in v1, documented on every page and in the README. Port is
  `webui.port` in `config.yaml` (default 8000).
- Review queue (GEN-111): `/queue` lists proposals with person,
  proposed change (diff), evidence links, confidence + score
  breakdown, conflicts, and distance from approved evidence (D10);
  filters by status / person / minimum confidence.
- Review actions (GEN-112): `approve`, `reject`, `approve_with_edit`,
  `merge_duplicate`, `keep_separate`, `defer` — each with a reason,
  kept on the proposal row; every action is audit-logged. All six
  actions are implemented once in `tree/review.py` and shared by the
  CLI and the web UI. Rejected proposals are never re-proposed:
  `propose_change` refuses a change identical to a rejected one,
  naming the earlier reason. `merge_duplicate` re-points the removed
  person's claims, memberships, external ids, and name variants at
  the kept person, keeps the removed name as an `aka` variant, and
  deletes the removed person in one transaction. `keep_separate`
  records the decision on the proposal; no tree change.
- Undo from the UI (GEN-113): any single-row agent change can be
  reverted from the audit log (`/audit` Undo buttons,
  `genealogy undo-audit <audit_id>`, `TreeStore.revert_audit_entry`).
  A creation is undone by deleting the row, a deletion by restoring
  the before snapshot, an update by restoring before values;
  preferred claims are re-selected afterwards. The revert itself is
  audit-logged. Imports, merges, backups, exports, and seed have
  their own undo paths and raise here.
- Tree & person view (GEN-114): `/person/<id>` lists claims with
  status, source, confidence, and evidence links; `/tree` is a
  read-only overview. No fact editing in the UI — edits go through
  proposals. Evidence files download from `/evidence/<id>`
  (hash-verified).
- Living-person privacy applies in the UI exactly as in exports:
  possibly living persons are hidden in queue, person, tree, and
  conflict views unless `?include_living=1` is passed explicitly.
- New CLI commands: `webui`, `review` (+ `approve`/`reject`/`defer`/
  `merge`/`keep-separate`/`edit` subcommands, `--note` required),
  `person`, `queue`, `citations`, `unsourced`, `log`, `conflicts`,
  `undo-audit`.
- Verification: 263 pytest tests passed (200 from Sprints 0–2 + 63
  new); ruff clean; mypy --strict clean (35 source files).
  Fresh-extract smoke test passed, including starting the web UI on
  localhost and serving the queue page. Test files carry the same
  pre-existing mypy gaps as in earlier sprints (mypy is run on the
  package only, as before).
- Bugs found and fixed during verification: `merge_persons` never
  added the removed person's name as an `aka` variant (the name was
  in the set it was checked against); FastAPI form posts need
  `python-multipart` (added as a dependency); the queue page showed
  no proposal id for reviewed proposals (a Proposal column was
  added).

## Sprint 4a — Research engine: planner, decay & worker (GEN-040–050)

Built and verified 2026-12-08. Sprint 4 split into 4a (planner +
decay), 4b (scoring), 4c (duplicates); only 4a was built here. No
real source adapters (Sprint 5) and no real LLM research (Sprint 7
D7): the worker runs against mock adapters and the FakeLLMClient,
with the same bounds the real worker will use.

- Task queue (GEN-040): `genealogy_agent/research/queue.py`. Task
  types are `missing_event`, `unsourced_fact`, `brick_wall`,
  `conflict`, `duplicate_review`, `place_standardise`,
  `source_check`; statuses are open / in_progress / done / parked /
  blocked. Reuses the Sprint 1 `research_tasks` table (a
  `priority` column was added — the table had no priority field).
  `scan_gaps` opens tasks for missing vital events, unsourced
  claims, conflicts, and duplicates; it is idempotent and skips
  any person that already has a live (non-done) task of the same
  type. `genealogy queue` was extended with a `--status` filter
  instead of a second queue command.
- Hypothesis generation (GEN-041):
  `genealogy_agent/research/hypotheses.py`. 1–3 testable
  hypotheses per task, generated and logged BEFORE any search.
  Statuses open / supported / contradicted / inconclusive. A
  contradicted hypothesis is marked and its reason kept, so it is
  not re-searched blindly. Hypothesis templates are deterministic
  and built from the person's name, relatives' birth years, and
  known places; no LLM call is used to generate them.
- Name-variant & search-variant generation (GEN-042):
  `genealogy_agent/research/variants.py`. Spelling, initial,
  maiden/married, and phonetic (Soundex) variants; bounded by
  `research.max_variants_per_task` (default 8). The variant list
  for each search is logged (`variants_log_line`, one log line per
  hypothesis round). Maiden/married variants come from marriage
  claims and the stored `aka` name variants; Soundex is the classic
  algorithm (retains the first letter, collapses H/W, drops
  vowels).
- Planners (GEN-043/044/045/046):
  `genealogy_agent/research/planner.py`. All three strategies
  implement the same `Planner` protocol and return the same
  `Plan` (ordered tasks + parked tasks with reasons). BFS visits
  generation by generation; priority scores gaps by configurable
  weights (conflicts first, closest generations, easiest wins)
  and sorts ties by (strategy visit index, priority, created);
  DFS follows one line down then the next, visiting parents
  before spouses/children/siblings at each step. The strategy is
  read at runtime from `research.strategy` (`bfs | priority |
  dfs`); an invalid value fails fast with a clear error. Default
  is `priority` (GEN-046 decision, recorded below).
- Evidence-distance gradual decay (GEN-047, D10):
  `genealogy_agent/research/planner.py` reuses the Sprint 3
  `tree/distance.py` BFS (no second distance calculator). A
  hypothesis beyond `research.max_steps_from_approved_evidence`
  (default 3) is parked, not deleted; approving closer evidence
  re-prioritises it (`reprioritise`, tested: approving a close
  fact lifts a parked task back into the order). Every planner
  log line includes distance and decayed priority
  (`priority = base * (decay ^ distance)`, decay 0.85).
- Worker (GEN-048): `genealogy_agent/research/worker.py`. Picks
  tasks via the configured planner, generates hypotheses, runs
  bounded mock searches, writes findings incrementally, and
  proposes through the Sprint 3 review/proposal path — it never
  auto-adds and never approves its own findings. Bounds:
  `max_searches_per_task` 5, `max_llm_calls_per_task` 10,
  `max_task_minutes` 10; exceeding a bound parks the task. A
  cached search hit does NOT consume the search budget (the
  budget limits external calls; a cached answer costs none).
  Re-running a task creates no duplicate persons, facts, or
  proposals (per-hypothesis query dedup + pending-proposal check);
  a crash mid-task leaves it `in_progress` with its findings, and
  a re-run resumes it without duplicating anything. Living-person
  privacy applies: the worker skips tasks for possibly-living
  persons (Sprint 1 adapter guard).
- Search cache & rate limiting (GEN-049):
  `genealogy_agent/research/cache.py`. Cache key is query +
  adapter + date (migration 003 adds the `search_cache` table
  and the `hypotheses.attempts` column). Default at most 1 request / 2 s per adapter
  (`research.rate_limit_seconds`); exponential back-off on
  429/5xx (0.5 s × 2^n, max 3 attempts); a 429/5xx that survives
  back-off, or a `BlockedError`, is logged and the adapter is
  skipped, not retried aggressively.
- Stopping rules & parking (GEN-050): `max_attempts_per_hypothesis`
  (default 3) parks the task with a "next try when…" note naming
  the source type and the next retry date (attempts + 3 days).
- New CLI: `genealogy scan-gaps`, `genealogy plan`,
  `genealogy run-once [--max-tasks N]`, and `genealogy queue
  --status <status>`. `run_once` scans gaps, plans, works the top
  tasks, and prints a summary (attempted / done / parked /
  blocked / findings / proposals / errors).
- New config keys (all in `config.yaml` / `config.example.yaml`,
  with defaults): `research.max_llm_calls_per_task` (10),
  `research.max_task_minutes` (10), `research.max_variants_per_task`
  (8), `research.rate_limit_seconds` (2.0).
- Verification: full suite 263 → 321 tests passed (58 new),
  ruff clean, mypy --strict clean on the package (43 source
  files). Zip `genealogy-agent-sprint4a.zip`, fresh-extract
  smoke-tested (fresh venv, `pip install -e ".[dev]"`,
  `genealogy status`, full pytest, `ms-validator.sh` default
  run).
- Bugs found and fixed during verification: (1) the worker's
  search budget counted cache hits, so a task with two hypotheses
  parked at the 5-search default before finishing — cache hits
  are now free; (2) DFS visited a spouse before the parent line
  because neighbours were sorted alphabetically — DFS now visits
  parents first; (3) `genealogy plan` printed `Planner
  [priority]` but Rich ate the brackets as markup, showing an
  empty name — the header now uses parentheses; (4) the
  `run_once` test tree gave Elias a missing-death task that
  outranked Samuel's missing-birth task — test setup now gives
  Elias a cited death claim.

## Sprint 4b — Evidence scoring (GEN-060–063)

Built and verified 2026-12-08. Sprint 4 split into 4a (planner +
decay), 4b (scoring), 4c (duplicates); only 4b was built here.
No LLM-assigned scoring (D6): the scorers are deterministic
rules and Bayesian math only. The LLM judge (Sprint 4a) decides
*whether* a record supports a hypothesis; the scorer decides
*how much* that support is worth.

- Weighted scorer (GEN-060):
  `genealogy_agent/research/scoring.py`. Six factors, each
  normalised to a 0–100 sub-score and combined by config weights
  (`scoring.weights`): source type (primary 100 / derivative 60 /
  authored 35), independence (1 source → 40, 2 → 75, 3+ → 100),
  directness (direct 100 / indirect 40), consistency (agree 100 /
  disagree 30 / contradiction 0), informant quality (0–1), and
  corroboration (0–3 matching signals, each worth a third).
  Default weights: source_type 25, independence 20, directness
  20, consistency 15, informant_quality 10, corroboration 10.
  Hand-computed checks: strong evidence (primary, 3 sources,
  direct, consistent, informant 0.9, 3 corroborations) scores 99;
  weak evidence (authored, 1 source, indirect, inconsistent,
  informant 0.35, no corroboration) scores 33.
- Bayesian scorer (GEN-061): prior from config
  (`bayesian_prior`, default 0.5), one likelihood-ratio update
  per independent source. Ratios from source type (primary 4.0,
  derivative 2.0, authored 1.5) times a directness multiplier
  (direct 1.5, indirect 0.75); a contradicting item uses
  `bayesian_contradiction_lr` (0.25). Posterior computed in odds
  space. Checks: one primary direct update from a 0.5 prior
  scores 86; two composed updates score 89; a contradiction
  scores 20. Every finding stores prior, updates, and posterior.
- Scoring config switch + both-mode (GEN-062):
  `scoring.method: weighted | bayesian | both`. Both-mode is
  defined as: the weighted score is the auditable base and the
  Bayesian posterior is the corroboration update — the final
  score is the weighted score, *unless* the Bayesian score is
  lower by more than `both_mode_divergence` (default 20 points),
  in which case the finding is capped at the Bayesian score and
  the breakdown records `bayesian_cap: true` (and
  `capped_from`). Corroboration can only temper the base when
  the evidence does not cohere; it never silently inflates it.
  Both-mode stores both breakdowns. The definition is documented
  in the scorer's module docstring, the README, and the
  `config.example.yaml` comments. Switching `scoring.method` to
  `bayesian` changes scores (tested: the standard mock
  birth-register result scores 79 weighted / 86 Bayesian).
- Confidence bands & thresholds (GEN-063): `high` ≥ auto-add
  threshold (85), `medium` ≥ propose threshold (60), `lead` ≥
  lead threshold (40, new `research.lead_threshold`), `discard`
  below 40. All three thresholds are config; `load_config`
  validates lead ≤ propose ≤ auto-add. The worker acts on the
  band: high and medium findings become proposals through the
  Sprint 3 review path; high auto-adds ONLY when auto-add is
  explicitly enabled in config (OFF by default and unchanged);
  lead findings are kept as leads; discard findings are recorded
  and logged, never proposed. `run_once` summary gained an
  `auto_added` count.
- Storage (GEN-060): reuses the Sprint 1 `findings` table — no
  parallel scoring table. Every scored finding keeps its full
  breakdown in `finding.score_breakdown_json` under `"scoring"`
  (weighted factors, or Bayesian prior/updates/posterior, or
  both in both-mode), so a score can be recomputed from what is
  stored (tested). `FindingOutcome` gained `"discarded"`.
- Worker wiring: `_judge` now returns `(verdict, reason)`; the
  LLM's confidence number is no longer used — the score comes
  from the deterministic D6 scorer. Each judged result is scored
  via `score_for_config`; `_decide_outcome` maps verdict + band
  to outcome (contradicts → disproven; supports + high +
  auto-add enabled → auto_add; supports + high/medium →
  propose; supports + lead → lead; supports + discard →
  discarded + logged; neither → lead). `_maybe_auto_add`
  applies high-scoring claims directly (approved), skips
  human-rejected changes, skips already-approved claims, and
  closes any pending proposal for the same change as redundant
  (marked approved by "worker"). `_maybe_propose` skips changes
  already approved in the tree. Hypothesis marking treats
  `auto_add` like `propose` (supported).
- Review identity fix: `review.py` `_canonical` now ignores
  claim `confidence` and normalises missing text fields to `""`,
  and both sides of the comparison are canonicalised — otherwise
  a fact proposed at score 79 and re-proposed at 83 counted as
  different changes.
- Web UI: queue rows carry the band; `finding_info` flattens the
  nested scoring breakdown into readable lines (older flat
  breakdowns pass through unchanged); templates show
  `confidence (band)`. `create_app`/`run_webui` accept band
  thresholds (defaults 85/60/40).
- New CLI: `genealogy score --finding <id>` reads the stored
  breakdown back and shows method/score/band. The `webui`
  command passes the config thresholds.
- New config keys (all in `config.yaml` /
  `config.example.yaml`, with defaults): `scoring.weights`,
  `scoring.bayesian_prior` (0.5), `scoring.bayesian_lr_primary`
  (4.0), `scoring.bayesian_lr_derivative` (2.0),
  `scoring.bayesian_lr_authored` (1.5),
  `scoring.bayesian_direct_multiplier` (1.5),
  `scoring.bayesian_indirect_multiplier` (0.75),
  `scoring.bayesian_contradiction_lr` (0.25),
  `scoring.both_mode_divergence` (20),
  `research.lead_threshold` (40). The config validator
  requires all six factor names in `weights`, no unknown or
  negative weights, and a sum above 0. Factor names live in
  `config.py` as `SCORING_FACTOR_NAMES` (not in `scoring.py`)
  to avoid a circular import.
- `derive_factors` infers the six factors from a `SearchResult`
  (source type from record-kind keywords, directness from the
  person name in the record, consistency from date/place vs the
  hypothesis, corroboration from date/place/relative signals);
  unknowns default to the middle.
- Verification: full suite 321 → 366 tests passed (45 new:
  `tests/test_scoring.py` and `tests/test_scoring_worker.py`),
  1 warning; ruff clean; mypy --strict clean on the package
  (44 source files). The 1 warning is a third-party
  `StarletteDeprecationWarning` from FastAPI's TestClient
  (httpx vs httpx2), not from project code. Zip
  `genealogy-agent-sprint4b.zip`, fresh-extract smoke-tested
  (fresh venv, `pip install -e ".[dev]"`, `genealogy status`,
  full pytest, `ms-validator.sh` default run).
- Bugs found and fixed during verification: (1) the year
  regex `1[678]` silently missed every 19xx year — in both the
  scorer's `_years_in` and the worker's `_date_range_from` —
  now `((?:1[6789]|20)\d{2})`, with a regression test; (2) the
  review-identity issue above (confidence in the change JSON
  made re-proposals look like different changes); (3) ruff
  import sorting in `cli.py` and a mypy `dict[str, Any]`
  annotation on the both-mode breakdown in `scoring.py`.

## Sprint 4c — Duplicate detection / entity resolution (GEN-070–073)

Built and verified 2026-12-08. Sprint 4 split into 4a (planner +
decay), 4b (scoring), 4c (duplicates); only 4c was built here.
No LLM-assigned scoring (D6) and no real source adapters
(Sprint 5): the duplicate judge is an LLM call, but the fuzzy
score is deterministic rules only, and every merge decision is
either a human review action or the auto-add rule below.

- Blocking + fuzzy scoring (GEN-070):
  `genealogy_agent/research/duplicates.py`. Blocking groups
  people by normalised surname or Soundex code (surnames from
  `variants.soundex`, reused) and requires birth-year ranges
  within `duplicates.birth_year_window` (new config, default 10);
  a missing birth year never blocks a comparison. Similarity is
  Jaro-Winkler on the full name (best across stored name
  variants; implemented in-module, no new dependency), date
  ranges from the Sprint 1 uncertain-date parser (so `abt 1842`
  spans 1840–1844), token overlap on places, and shared
  family-member names for relatives. Four factors, each 0–100,
  combined by weights name 40 / dates 30 / places 15 /
  relatives 15. A factor with no data on one side is neutral
  (50); relatives on one side only score 30. Every pair keeps
  its full breakdown (factor scores + weights + what was
  compared), so a score can be recomputed from what is stored
  (tested). The planted distractor scores 67: identical name
  (100), 3-year birth gap, different counties (places 25), no
  shared relatives — above the review threshold (60), below the
  merge threshold (85), so it is listed for review and never
  auto-merged.
- LLM judge (GEN-071): `judge_pair` sends both records (names,
  dates, places, relatives, name variants, cited sources) plus
  the fuzzy breakdown to the LLM, which returns
  `{"verdict": "same" | "different", "justification": ...}` as
  JSON, validated by the Pydantic model `DuplicateVerdict`. The
  prompt is versioned (`DUPLICATE_JUDGE_PROMPT_VERSION = "v1"`);
  the verdict, justification, and prompt version are stored
  with the pair. A judge failure (endpoint error, bad JSON, bad
  verdict) never raises and never drops the pair — it is kept on
  its fuzzy score with the failure recorded as the
  justification. Tests use FakeLLMClient only.
- Config switch + both-mode (GEN-072): `duplicates.method:
  fuzzy | llm | both` (already defaulted to `both` in Sprint 0;
  verified). One interface, `detect_duplicates`: blocking +
  fuzzy always run; `fuzzy` lists every pair at or above the
  review threshold; `both` also runs the judge and a
  `different` verdict drops the pair; `llm` makes the judge the
  decision-maker (the fuzzy score is recorded but does not gate
  which pairs reach the judge). With no LLM client (gap scan,
  placeholder model) every mode degrades to fuzzy candidates and
  the worker judges them later. Merge/review thresholds and the
  birth-year window are config.
- Gap scan + worker wiring: `scan_gaps` runs fuzzy detection and
  opens one `duplicate_review` task per pair (due note
  `duplicate <other id> (score N)`; `scan_gaps` returns a new
  `duplicates_created` count). The worker handles
  `duplicate_review` tasks directly: re-scores the pair from the
  live tree, judges when the method and a client allow it, then
  a `different` verdict records a `disproven` finding and closes
  the task with no proposal; otherwise it proposes a
  `merge_persons` change, or auto-merges (see below). A task
  whose pair is already resolved (one side merged away) closes
  as done. New CLI: `genealogy duplicates [--judge]` lists
  candidate pairs with scores (refuses the placeholder model
  with `--judge`, like `llm-smoke`).
- Merge / keep-separate workflow (GEN-073): built on the Sprint 3
  review actions. `keep_separate` records the pair + reason +
  decider in a new `duplicate_decisions` table (migration 004);
  the gap scan, `detect_duplicates`, and `propose_change` all
  refuse that pair afterwards, so it is never re-proposed.
  `merge_duplicate` applies the Sprint 3 `merge_persons` (both
  claim sets kept, memberships / external ids / name variants
  re-pointed, removed name kept as `aka`). Merge undo:
  `merge_persons` now snapshots every touched row into its
  audit row, and `undo_merge` / `revert_audit_entry` on the merge
  audit row restores the removed person, re-points the moved
  rows, re-inserts clash-deleted rows, and removes the `aka`
  variant the merge created. The web UI queue flattens the
  `duplicates` breakdown (factor scores, LLM verdict +
  justification, prompt version) next to the merge diff.
- Auto-merge rule (owner-correctable judgment call, mirroring
  Sprint 4b): no auto-merge by default; a pair auto-merges only
  when its score is at or above `merge_threshold` AND auto-add
  is explicitly enabled in config (`research.auto_add_enabled`,
  OFF by default). Otherwise the pair becomes a proposal for
  human review. A pending proposal for the same merge is closed
  as redundant when the merge is applied.
- New config key (in `config.yaml` / `config.example.yaml`):
  `duplicates.birth_year_window` (10).
- Verification: full suite 366 → 399 tests passed (33 new:
  `tests/test_duplicates.py`), 1 warning (the pre-existing
  third-party Starlette deprecation from FastAPI's TestClient);
  ruff clean; mypy --strict clean on the package (45 source
  files). Zip `genealogy-agent-sprint4c.zip`, fresh-extract
  smoke-tested (fresh venv, `pip install -e ".[dev]"`,
  `genealogy status`, full pytest, `ms-validator.sh` default
  run).
- Bugs found and fixed during verification: (1) the plan output
  and the queue command printed task types in square brackets,
  which Rich eats as markup — `explain_pick` and the queue
  listing now use parentheses (same remedy as the Sprint 4a
  header fix); the `test_plan_command` test now passes
  `--limit 30` because the gap scan legitimately opens 21
  duplicate tasks on the golden fixture and the default limit
  of 10 hid Zed's distance-1 task. (2) Pair order follows
  `Person.id` order (the store's list order), not creation
  order — the tests now compare pairs as unordered sets.
  (3) A merge audit row predating the GEN-073 snapshot cannot
  be undone (`undo_merge` raises, naming the missing snapshot).

## Sprint 4d — Halftime hardening (GEN-153–162)

Built and verified 2026-12-08. Closes every blocker and
should-fix-soon finding in `HALFTIME_EVALUATION.md` before
Sprint 5 puts real adapters on the foundation. The defer list
stayed deferred: no `store.py`/`worker.py` decomposition, no
Alembic, no write coalescing (measured only, GEN-161), no cache
TTL.

- **GEN-153 LLM-boundary privacy guard.** The possibly-living
  guard now lives at the boundary itself: `judge_pair` refuses
  before building a prompt when either side — or any relative
  named in either record — is possibly living; the worker judge
  refuses when the hypothesis or record names a possibly-living
  relative; adapter queries carry only not-possibly-living
  relatives and event-term keywords, never hypothesis text.
  Refusal is recorded (`judge_refused` on the pair, `judge`
  breakdown on findings), the fuzzy score stands, no LLM call is
  made and no LLM bound is consumed. Tests assert
  `FakeLLMClient.calls == []` for a living pair side, a living
  relative, the `detect_duplicates` (CLI `--judge`) path, and a
  worker hypothesis naming a living wife.
- **GEN-154 adapter interface reshape (GEN-080 pulled forward).**
  `SourceAdapter` protocol in SPEC §11 shape: structured
  `SearchQuery` (names+variants, date range, place, event type,
  relatives, keywords), typed `SearchResult` with a typed
  `ClaimCandidate` (the untyped `fields` dict is gone as the
  claim source), `fetch()` returning `FetchedEvidence`,
  `rate_limit_seconds()` honoured by the worker's limiter
  (larger of adapter/config). Worker, cache, and scoring adapted;
  `derive_factors` consumes typed `source_type`/`direct`/place/
  relatives where they exist and keyword-sniffs only as fallback.
  Mock adapter on the new interface; no real adapters. Pre-4d
  cache rows (with `fields`) still read. Judgment call: the
  cache key excludes `date_range` (derived per hypothesis;
  keying on it would re-search every variant per hypothesis and
  burn the search bound — pre-4d behaviour preserved; Sprint 5
  may revisit).
- **GEN-155 duplicate-task starvation tuning.** Duplicate tasks
  are score-scaled: planner base priority =
  `duplicates.task_priority_base + duplicates.task_priority_per_point
  * fuzzy_score` (new config, defaults 10 + 0.6·score:
  review-threshold 60 → 46, distractor 67 → 50.2, merge-threshold
  85 → 61), before closeness/attempt bonuses and D10 decay.
  Owner-correctable in config. Fixture test: after `scan_gaps`
  opens 21 duplicate tasks on the golden fixture, a missing-event
  task plans first, ahead of every duplicate pair — so the
  Sprint 7 D7 test cannot silently measure duplicate-judging.
- **GEN-156 SQLite pragmas + indexes.** Every store connection
  sets `PRAGMA foreign_keys=ON`, `journal_mode=WAL`,
  `busy_timeout=5000`. Migration 005 adds 21 secondary indexes
  on FK/lookup columns (claims subject/type/status, citations
  claim/source/evidence, hypotheses task, findings
  hypothesis/evidence, proposals finding/status, audit_log
  entity/run, research_tasks person/status+type, person_family
  family, name_variants person, events person/family, evidence
  source, transcriptions evidence), derived from model metadata
  so migration and models cannot drift. Backup checkpoints the
  WAL before copying `tree.db`. FK enforcement exposed two real
  bugs, both fixed: merge left events/research tasks dangling
  (now re-pointed, snapshotted, and restored on undo-merge),
  and canonical rebuild relied on unit-of-work insert order
  (now flushes per table).
- **GEN-157 old-database migration test.** A test rolls a DB
  back to Sprint-1 schema (drops transcriptions/search_cache/
  duplicate_decisions, the `hypotheses.attempts` column, all
  `ix_*` indexes, and migration rows 002–005), reopens it, and
  asserts data survives, migrations 002–005 apply, and current
  code works. Alembic trigger recorded in Decisions below.
- **GEN-158 web UI CSRF.** Per-session token rendered into the
  review and undo forms; every state-changing POST requires it
  (`secrets.compare_digest`), and cross-site `Origin` /
  `Sec-Fetch-Site: cross-site` POSTs are rejected outright.
  Tokenless/wrong-token/cross-site POSTs get 403 and change
  nothing; normal flow unchanged. Existing web UI tests updated
  to fetch and submit the token (legitimate interface change).
- **GEN-159 config honesty + hygiene.** `privacy.private_by_default`
  deleted (it was dead; possibly-living is always private, no
  off-switch — older local configs containing the key now fail
  fast and must remove it). `genealogy status` distinguishes
  configured vs implemented sources (only the mock adapter is
  implemented until Sprint 5). `.gitignore` covers `config.yaml`,
  `*.zip`, `.validator-work/` (plus `.kanbn/`). Relative
  `paths.*` resolve against the config file's directory, not
  cwd. Hand-rolled `.env` parser deleted in favour of
  python-dotenv. The two audit systems are resolved:
  `audit_log` table is authoritative, `logs/audit.jsonl` and
  `genealogy_agent/audit.py` are deleted, CLI backup/export/
  seed/import actions record into the table (backup's entry is
  inside the backup). `paths.evidence_dir` is now actually wired
  through CLI and web UI. README Development mypy command
  matches the real gate (`mypy --strict genealogy_agent`).
- **GEN-160 versioned prompts everywhere (GEN-091 done).**
  Worker judge prompt is versioned `v1`
  (`WORKER_JUDGE_PROMPT_VERSION`), response Pydantic-validated
  with strict booleans (a sloppy `"yes"` is a judge failure
  recorded as a lead, never coerced); prompt version + model
  recorded with each judged finding, duplicate pairs record
  their model too. GEN-091 marked done in `SCRUM_TODO.md`
  (prompts are versioned code constants; a `prompts/` file
  loader remains a Sprint 7 D7 option).
- **GEN-161 scale/perf smoke test.** `tests/test_perf_scale.py`
  (marked `perf`, skipped unless `GENEALOGY_RUN_PERF=1`) builds
  a synthetic 2,000-person / 500-family / 3,999-claim tree and
  measures. Results on this machine (2026-12-08): build 0.30 s;
  `scan_gaps` 30.5 s (created 2,001 gap tasks + 3,085 duplicate
  tasks on this dense synthetic shape); `plan_tasks` 30.0 s for
  5,086 tasks; one worker task 0.19 s (auto-sync off, mock
  adapter); canonical-file rewrite 3.16 s (`tree.json` 15.2 MB,
  `tree.ged` 159 KB); `detect_duplicates` 12.3 s (3,085 pairs
  at/above review threshold). Profiling during the sprint found
  and fixed three quadratic hot spots the measurement exposed:
  duplicate pair scoring re-queried per pair (~9.5 ms/pair →
  per-run cache, detect 57 s → 12 s), D10 evidence check listed
  every citation per call (now indexed per-claim lookup), and
  gap-scan live-task checks re-listed every task per gap (now
  one key set per scan). **Write-coalescing verdict: needed
  before Sprint 6.** A 3.2 s canonical rewrite per mutation at
  2,000 persons means a worker task with auto-sync on (dozens of
  writes) would spend minutes rewriting files; coalescing (or
  write-once-per-task) should land with the Sprint 6 runner,
  before unattended daemon runs on a large tree. Not implemented
  here, per the defer list.
- **GEN-162 SPEC v0.3 light refresh.** §15 config example is
  `config.example.yaml` verbatim; §16 layout matches the built
  flat layout; §20 Q1/Q2/Q5 marked answered, Q6 partly, Q3/Q4
  still open Sprint 5 blockers; GEN-046/062/072 and the 4d
  hardening decisions recorded in §21; changelog entry. No code
  changed to match the old spec.
- Existing tests adjusted only where interfaces legitimately
  changed: typed `ClaimCandidate` instead of `fields=` dicts
  (cache/worker/scoring tests), mock adapter calls are
  structured queries, web UI POSTs carry the CSRF token, backup
  audit asserted in the `audit_log` table instead of
  `audit.jsonl`.
- Verification: 421 pytest tests passed + 1 skipped (the
  GEN-161 perf test, skipped by default; run separately above)
  — up from 399 before Sprint 4d — with 1 third-party Starlette
  deprecation warning; ruff clean; mypy --strict clean on the
  package (44 source files; `audit.py` deleted). Zip
  `genealogy-agent-sprint4d.zip` fresh-extract smoke-tested
  (fresh venv, `pip install -e ".[dev]"`, `genealogy status`,
  full pytest, `ms-validator.sh` default run).
- Bug found in post-delivery verification (2026-12-08): a
  duplicate task whose pair the owner had already merged by
  hand could crash the worker ("cannot score a person against
  themselves", task left `in_progress`) when the merge had
  re-pointed the task at the surviving person, so both sides
  resolved to them. Whether it triggered depended on random
  person-id pair orientation, so the covering test was a coin
  flip (~3 failures in 8 runs) and two full-suite runs passed
  by luck. Fixed: the worker treats same-person resolution as
  already-resolved (done); the test now forces the crashing
  orientation deterministically and passes 8/8 repeat runs.


## Sprint 5a — Real source adapters (GEN-081/083/084/130/132/163)

Delivered 2026-12-08. Owner direction recorded in
`SPRINT5_DECISION_PACKET.md`: FamilySearch GEN-082 deferred
(compatibility review for a registered business, no historical
-record search in the API, content may not be used with AI);
WikiTree confirmed in; family focus primarily US, past ~120
years, so Chronicling America included; providers are to be
aggregated over time, each enable/disable/configurable.

- **GEN-084 many-provider registry** (`research/registry.py`):
  `sources.*` config is now dict-backed for N providers. Each
  provider block carries `enabled`, `rate_limit_seconds`,
  `timeout_seconds`, `cache_ttl_days`, `credential_env` (the NAME
  of the env var holding its secret, validated as an env-var
  name, never a value), and provider `options`. Known providers
  missing from the file keep defaults; a partial block merges
  field-by-field over defaults; unknown/future provider blocks
  parse. The registry builds enabled providers in search order
  (local files, WikiTree, public archives, others, mock last);
  disabled providers are never constructed or queried; enabled
  providers with no adapter (familysearch, future names) are
  logged and skipped; unknown option keys fail fast. Adding a
  provider is an adapter class + registry entry + config block —
  no worker changes. The worker and `genealogy run-once` now use
  registry adapters by default (mock only when explicitly
  enabled); `genealogy status` reports configured vs implemented
  for every provider.
- **GEN-081 local-files adapter** (`research/local_files.py`):
  searches the evidence vault / imported documents (source
  title/type, filename, extracted text, transcriptions) by
  name/date/place/relatives, ranked, snippet around the match,
  no network. Results carry the exact `evidence_id`/`source_id`;
  findings point at the vault evidence; an approved proposal
  lands cited to the stored, hash-verified file. A claim
  candidate is inferred only when the query event type and a
  year both appear in the matched snippet (heuristic — judge,
  scoring, and human review remain the gates).
- **GEN-163 WikiTree adapter** (`research/wikitree.py`):
  read-only `searchPerson` by name/dates/locations plus labelled
  father/mother names (worker populates them from non-living
  parents only), `getProfile` fetch, `getAncestors` /
  `getRelatives` traversal. Public profiles only: Id-only
  (non-public) matches and living profiles are skipped, never
  fetched. Partial dates (`1853-11-00`) normalise to `1853-11`,
  never to January 1. Results are typed secondary evidence
  (`source_type=authored`, `direct=False`, relevance note says
  contributor tree) so scoring and the review UI label them.
  `appId` is a self-chosen identifier, not a secret: config
  option, overridable via `GENEALOGY_WIKITREE_APP_ID` or a
  configured `credential_env`; ≥2 s pacing, 7-day cache,
  `Retry-After` honoured.
- **GEN-083 public-archives adapter** (`research/chronicling.py`):
  Chronicling America via the loc.gov JSON API
  (`/collections/chronicling-america/?fo=json`, `qs=` phrase,
  `ops=PHRASE`, `dl=page`, `at=results,pagination` payload trim,
  date range capped at the collection end 1963, `location_state`
  only when a US state actually parses from the place). A search
  entirely after 1963 never queries. Results are typed
  secondary/newspaper evidence (`source_type=derivative`,
  `direct=False`) and carry **no claim candidate** — a newspaper
  mention corroborates, it does not prove a birth/death. ≥3 s
  pacing (reported 20 requests/minute JSON limit), 7-day cache.
- **Shared HTTP discipline** (`research/http_adapter.py`, the
  only module besides `llm/client.py` allowed to import httpx —
  guardrail test updated): per-call timeout (default 20 s),
  `trust_env=False`, 8 MiB response cap, 429 → rate-limited with
  `Retry-After`, other ≥400 → typed error, transport failure →
  503, non-JSON → 502. Errors and logs carry adapter + status
  only, never the query string (names/credentials cannot leak).
  The worker logs and skips a provider that errors
  non-retryably for the rest of the run instead of crashing the
  task; other providers still search.
- **GEN-132 terms & pacing**: per-provider terms/rate-limit
  checklist in the registry metadata and the README provider
  table; pacing and cache TTL enforced in code. Cache decision:
  remote providers reuse a cached answer for `cache_ttl_days`
  (default 7, the halftime report's same-week TTL); local files
  stay same-day (imports change the vault). The persistent cache
  key now includes the date range (real adapters narrow by it);
  within one task, hypotheses share results ignoring date range
  via an in-task memo, so the 5-search bound is not burned
  re-asking the same names/place under a different framing.
- **GEN-130 secrets**: credentials env-only via `credential_env`
  references; `.env.example` documents `GENEALOGY_WIKITREE_APP_ID`
  and the future-provider pattern (stale FamilySearch
  username/password placeholders removed). Log redaction now
  covers the value of ANY env var whose name looks like a
  credential (`*API_KEY*`, `*PASSWORD*`, `*SECRET*`, `*TOKEN*`,
  `*CREDENTIAL*`), so a future provider is covered without a
  code change. A test scans package code + example configs for
  secret-shaped literals.
- **Citations land with facts**: a worker proposal carries its
  citation (source title/type/URL/external id, vault evidence
  id, quote); approval (or auto-add) attaches it, find-or-create
  source. Citation identity is not change identity — the same
  fact from another source is the same change, and a human
  rejection blocks it regardless of source. The review diff
  shows `[source: …]`.
- Tests 421 → **449 passed + 1 skipped** (28 new in
  `tests/test_adapters_5a.py`, recorded-shape `httpx`
  MockTransport only — the suite never touches the live
  network; no real family data). Ruff clean; mypy --strict
  clean on 49 source files. Existing tests adjusted only where
  behaviour legitimately changed: dict-backed `sources` access,
  cache-key date-range identity, status implemented flags, the
  httpx guardrail allowlist, and the CLI run-once test config
  (network providers disabled, mock only).
- Bugs found and fixed during the sprint: (1) date-range cache
  identity made each hypothesis re-search every variant,
  parking tasks on the 5-search bound — fixed with the in-task
  memo above; (2) the memo key initially omitted `variants`
  (the variant is not in `names`), which swallowed the
  crash-resume test's crashing variant — caught by that test.
- **Live verification + Sprint 5a.1 hotfix (2026-12-08):** a
  read-only live check (generic historical queries only:
  WikiTree Clemens-1; Chronicling phrase "Abraham Lincoln",
  1860–1865) found two bugs the mock-based tests could not:
  (1) the Chronicling adapter was unfiltered as shipped —
  without `searchType=advanced`, loc.gov silently ignores
  `qs`/`ops`/dates (live pagination total 6,645,837 unrelated
  pages vs 830 filtered, correctly dated, phrase in OCR
  `description`); the rest of the parser verified against the
  live shape. Fixed: `searchType=advanced` + full
  `YYYY-MM-DD` dates. (2) WikiTree `relatives()` sent singular
  `key=` (returns empty items) and parsed the wrong nesting;
  live shape is plural `keys=` with relatives in
  `items[].person.{Parents,Children,Siblings,Spouses}` as
  dicts keyed by numeric user-id strings. Fixed: `keys=` +
  live-shape parsing, starting profile excluded. Both test
  mocks replaced with the live shapes. Still unverified: the
  reported loc.gov 20/minute limit (pacing is conservative
  regardless); bare-year dates with `searchType=advanced` in
  isolation (full dates are the documented form either way).
  Owner `run-once` smoke test now confirms rather than debugs.
  Zip rebuilt as `genealogy-agent-sprint5a.1.zip`.

## Sprint 5a.2 — Terminal logging verbosity (GEN-164–166)

Built and verified 2026-12-08. Owner request: file logging
stays exactly as is; add terminal logging at a config-set
verbosity.

- **GEN-164 config + console handler.** New `logging:` config
  section, `console_level` accepting DEBUG / INFO / WARNING /
  ERROR / CRITICAL / OFF, case-insensitive; invalid values fail
  fast naming `logging.console_level`. Unquoted `OFF` in YAML
  (which parses as boolean `False`) is accepted as OFF — that
  is how an owner will naturally write it, and a test caught
  the trap. `setup_logging` adds a console handler on
  **stderr** (stdout — `status --json`, exports — is never
  polluted; the handler resolves the current `sys.stderr` at
  emit time), OFF = no console handler. Same run-id and
  secret-redaction filters as the file handlers. Console
  format is compact (`HH:MM:SS LEVEL logger: message`); the
  file format is unchanged. File handlers now carry their
  level explicitly, so console DEBUG never leaks into the
  files and console WARNING never suppresses file INFO.
  Repeated `setup_logging` calls reuse the one console handler
  (marked, never stacked); a level change between calls takes
  effect; OFF removes it. Default `console_level: INFO` —
  owner asked to see logs in the terminal; owner-correctable
  (set OFF for the old file-only behaviour).
- **GEN-165 CLI wiring + overrides.** All 23 `setup_logging`
  call sites in `cli.py` go through one helper honouring the
  configured level, so no command is silently file-only.
  App-level `-v/--verbose` (DEBUG) and `-q/--quiet` (WARNING)
  override config for that run only; using both together is
  an error (exit 2). `genealogy status` shows the effective
  console level in both human and `--json` output
  (`console_log_level`). Web UI/uvicorn logging untouched.
- **GEN-166 docs.** `config.yaml` / `config.example.yaml`
  carry the commented `logging:` section (kept identical);
  README gained a "Terminal logging verbosity" section.
- Tests 449 → **471 passed + 1 skipped** (22 new in
  `tests/test_logging.py`: handler present/absent per level
  incl. OFF, filtering actually filters, console redaction,
  file handlers/format unchanged, no duplicate handlers,
  level change takes effect, invalid level fails fast,
  case-insensitivity incl. YAML-boolean OFF, `-v`/`-q`
  overrides, both-flags error, status shows level, and
  `status --json` stdout pure JSON with logs on stderr).
  Ruff clean; mypy --strict clean on 49 source files.
  Existing tests adjusted only where behaviour legitimately
  changed: five `status --json` tests now parse
  `result.stdout` instead of the runner's mixed
  `result.output` (console logs correctly go to stderr now),
  and the example-config key-set test gained `logging`.


## Sprint 6 — Execution modes, reports & backup (GEN-100–104/120–122)

Built and verified 2026-12-08.

- **GEN-100 shared runner.** `genealogy_agent/runner/` — one
  `SharedRunner.run_sprint(mode=...)` for daemon/cron/manual:
  opens a `runs` row, works up to the sprint caps, writes the
  report, finishes the row even when the worker raises.
  Idempotency verified across modes (second sprint opens no
  duplicate proposals).
- **Write coalescing (GEN-161 verdict, now built).**
  `TreeStore.coalesce_canonical_writes()`: divergence resolved
  once on entry, mutations only set a dirty flag, one canonical
  flush at the end (also on exception). Crash mid-sprint leaves
  SQLite current and files stale; next sync resolves DB-newer
  and rewrites — tested by simulating the crash. Canonical
  snapshot+write also holds a cross-process file lock
  (fcntl/msvcrt) so concurrent flushes cannot rename an older
  snapshot over a newer one.
- **SQLite concurrency.** Two processes writing persons
  concurrently and two threads on one store both pass (WAL +
  busy_timeout from GEN-156, canonical lock above).
- **Shared rate limiting.** Provider slots are reserved
  atomically in SQLite (`provider_rate_limits`, migration 006,
  `BEGIN IMMEDIATE`), so daemon + manual + cron share one pacing
  state; retries take a slot too. Two stores at the same instant
  get slots one interval apart (tested). The table is
  operational state, excluded from canonical files.
- **GEN-101 daemon.** `genealogy daemon start|stop|status`,
  cross-platform, no systemd: detached
  `python -m genealogy_agent daemon run`
  (start_new_session / DETACHED_PROCESS), lifetime lockfile
  (single instance even if starts race), pidfile JSON, graceful
  stop-file with signal escalation, stale-pidfile detection.
  Interval/quiet-hours/caps from `execution.*` config
  (defaults 6 h, 22:00–06:00 local, 10 tasks, 60 min; legacy
  `research.sprint_*` keys still honoured as fallbacks,
  execution wins). Sprint exceptions are reported and the loop
  continues; in-progress tasks resume next sprint. No
  auto-restart after reboot (documented; scheduler examples
  provided). Real start/status/stop smoke-tested; Windows paths
  are code-reviewed + unit-tested via fakes, not run on Windows.
- **GEN-102/103 cron + manual.** `run-once [--max-tasks]
  [--task ID] [--json]` (default cap is now the sprint cap, was
  1) and `manual` (same runner/report), web UI `/runs` manual
  trigger (CSRF-protected, synchronous). README cron/systemd/
  Task Scheduler examples.
- **GEN-104 run reports.** `logs/runs/<run_id>/report.md` every
  sprint: tasks attempted/done/parked/blocked, findings,
  proposals, auto-adds, errors, next tasks; living names
  redacted. Listed/viewable in the web UI (`/runs`,
  `/runs/<id>`).
- **GEN-120 family report.** `genealogy report [--out FILE]
  [--include-living]`: Markdown people + approved facts,
  families, research-log summary, source list; living excluded
  by default. Markdown only — no PDF dependency added
  (judgment call; story said Markdown and/or PDF).
- **GEN-121 backup.** Copies the whole data dir (except prior
  backups/WAL/lock) + external evidence dir, writes
  `manifest.json` with per-file SHA-256, verifies hashes,
  prints restore instructions (also in README). Never deletes.
- **GEN-122 CLI.** `queue --json`, `person <id> --json`
  (living-private honoured), new local `search "Name"
  [--born Y|Y-Y] [--place P] [--json]` (never queries
  providers). `status` shows execution config + daemon state.
- Tests 471 → **492 passed + 1 skipped** (21 new in
  `tests/test_sprint6.py`). Ruff clean; mypy --strict clean on
  53 source files. Existing test adjusted: the 4d old-DB
  migration test now expects migration 006 (and drops
  `provider_rate_limits` in its rollback) — behaviour change is
  the new table, nothing else.

## Sprint 7a — D7 seam, skills, tools, pipeline, verifier (GEN-092/093/094/098)

Built and verified 2026-12-08. D7 decided by the owner
2026-12-08 (supersedes test-first): implement all three LLM
architectures behind one shared interface, selected at runtime
via `llm.architecture` (same pattern as D4/D5/D6); the Sprint
7b experiment picks the default. Sprint 7 split 7a/7b; this is
7a only (24 of 55 points). Tool-calling, hybrid, and the
harness are not built.

- **Architecture seam** (`genealogy_agent/architectures/base.py`):
  `ResearchArchitecture.run_task(task, context)` returns the
  legacy worker result dict, so runner/reports/bounds cannot
  drift. `ArchitectureContext` carries store/config/adapters/
  LLM/skills/per-task `TaskBudget`/guarded tools/deterministic
  task-lifecycle services (park/finish/finding/query building,
  supplied by the worker). `llm.architecture: test` — the
  shipped default, unchanged until 7b — is the pre-D7 legacy
  worker, not the harness. `tool-calling`/`hybrid` fail with a
  clear not-yet-implemented (Sprint 7b) error at worker
  construction; the shared runner records it in the run report
  instead of crashing the mode. No silent fallback.
- **GEN-092 skills file**: `skills/genealogy-research/SKILL.md`
  (v1; research loop, tool list, evidence/conflict/stopping
  rules), frontmatter-versioned with a content hash, loaded by
  `architectures/skills.py` and injected as the system prompt
  for extraction and duplicate judging. Skill version + hash
  are recorded with findings and tool audit rows. A test proves
  editing the file changes the prompt (custom version + rule
  marker reach the LLM call and the task result).
- **GEN-093 tools** (`genealogy_agent/tools/registry.py`): all
  eight tools — `search_source`, `fetch_evidence`,
  `extract_fields`, `score_evidence`, `propose_claim`,
  `check_duplicate`, `get_person`, `get_evidence_state` — one
  shared implementation, strict Pydantic in/out, JSON schemas
  exposed for the 7b tool-calling loop. Guardrails in the
  shared layer: possibly-living people redacted/refused (search
  queries naming them are refused before any provider call;
  records naming them return blocked); per-task search/LLM/
  wall-clock budgets enforced (cache hits free; fetch is paced
  but does not consume the search budget — judgment call);
  `propose_claim` is the only claim-writing tool and only opens
  a human-review proposal, requiring a registry-issued score
  (caller-invented scores refused) and a citation to a document
  `fetch_evidence` returned this task (caller-invented
  citations refused); every call writes a sanitised
  `audit_log` row (`tool:<name>`, ids/counts/scores only).
- **GEN-094 pipeline** (`architectures/pipeline.py`), wired
  through worker + shared runner when
  `llm.architecture: pipeline`: get_person/evidence_state →
  hypotheses logged before searching → variants/queries →
  search per provider → fetch → extract (skills system prompt,
  source document in prompt, versioned `v1` prompt,
  Pydantic-validated JSON, invalid → retry once → lead, never
  guessed) → deterministic D6 score → code band decision →
  propose. Duplicate tasks go through `check_duplicate`
  (judge "different" → no merge proposed; otherwise a merge
  proposal). Without an LLM, typed candidates are recorded as
  leads and nothing is proposed.
- **GEN-098 verifier** (`architectures/verifier.py`), enforced
  in both `extract_fields` and `propose_claim`: citation with
  exact quote required, quote must appear in the source
  document, every extracted date/place/value token must appear
  in the document. Hallucinated-date, uncited, and misquoted
  claims fail in unit tests and end-to-end through the pipeline
  (supports=true with an invented year proposes nothing).
- **Judgment calls**: (1) D7 architectures are propose-only —
  the pipeline never auto-adds or auto-merges even when
  `research.auto_add_enabled` is on; the legacy `test` worker
  keeps the old auto-add behaviour. (2) `test` means legacy
  worker until 7b picks a default; shipped default unchanged.
  (3) Fetch does not consume the search budget (paced +
  registry-cached; wall-clock still bounds it). (4) Extraction
  and judging are one structured step (`extract_fields`
  returns supports/contradicts + fields + quote), so pipeline
  LLM-call counts stay comparable to the legacy judge.
  (5) Skills file lives at the project root per the D7 test
  plan; the loader also checks cwd and a package-relative
  fallback, and `MANIFEST.in` ships it in sdists.
- Tests 494 → **517 passed + 1 skipped** (23 new in
  `tests/test_sprint7a.py`: skills load/version/edit-changes-
  prompt, verifier accept/hallucinated/uncited/misquoted, tool
  schemas, full search→fetch→extract→score→propose flow with
  audit rows, invented score/source refusal, living guards
  incl. audit non-leakage, search/LLM/wall-clock budgets,
  evidence state, pipeline propose-never-auto-add, invalid-JSON
  retry-then-lead and retry-recovers, hallucinated date
  end-to-end, no-LLM leads, duplicate judge-different,
  legacy-default unchanged, unimplemented architectures fail
  clearly in worker and runner report). Ruff clean; mypy
  --strict clean on 60 source files (was 53). No existing tests
  adjusted.

## Sprint 7b — Tool-calling, hybrid, D7 harness (GEN-095/096/097/141/142/143)

Built and verified 2026-12-08. All three D7 architectures are
now implemented behind the 7a seam and selectable via
`llm.architecture`. **The default is not yet chosen**: the
shipped default stays `test` (legacy worker) until the owner
runs the harness against their configured model; no
fake-model numbers were used to pick anything.

- **LLM tool calls**: `LLMClient.complete_with_tools`
  (OpenAI-compatible `tools`/`tool_calls`; malformed or
  non-object arguments return as an error on the call, never
  guessed). `FakeLLMClient` gained scripted tool turns
  (queue or handler) and a JSON handler for tests/harness.
- **GEN-095 tool-calling** (`architectures/tool_calling.py` +
  shared bounded `agent_loop.py`): skills file as system
  prompt, model decides each call among the eight guarded
  tools. Every planning turn consumes LLM budget up front;
  tool-internal LLM calls consume further budget in the tool
  layer. Malformed/unknown/invalid calls are reported back
  to the model as tool errors (failure modes recorded);
  termination is explicit — model replies without a call
  (done), budget bound (park), repeated identical call
  (stop + park), 30 executed-tool-call cap (stop + park),
  endpoint failure (park). Hypotheses logged before
  searching; no-result searches and verified-but-not-proposed
  claims become lead findings; a `check_duplicate`
  recommendation becomes a merge *proposal* in code (no
  merge tool exists). Propose-only, never auto-add/merge.
- **GEN-096 hybrid** (`architectures/hybrid.py`): planner
  may only inspect/search/duplicate-check; every search
  result is immediately worked by the pipeline's fixed
  fetch → extract → score → decide → propose steps. If the
  planner never searches that is a recorded failure mode,
  not a silent pipeline fallback. With no LLM configured it
  records pipeline typed-candidate leads (documented
  exception).
- **GEN-097 harness** (`genealogy d7-harness`,
  `architectures/harness.py`): T1–T8 from `D7_TEST_PLAN.md`
  on the golden fixture (missing birth/marriage, conflicting
  birth years, distractor duplicate, variant duplicate,
  unsourced fact, D10 far branch, dead end), mock adapters,
  fresh seed per task run, D4 `priority`, auto-add OFF,
  bounds 5/10/10, architecture order randomised per repeat,
  1-repeat smoke (unscored) + scored repeats (default 3).
  Mechanical scoring: correct facts (T1/T2/T6), false facts,
  hallucinated facts, false/missed merges, auditability
  (citation + score breakdown + prompt/model/skill on every
  proposal), LLM calls/searches/wall-clock per task, failure
  modes. Markdown report + JSON sidecar apply the
  pre-registered decision rule (eliminate ≥1 false merge or
  hallucinated fact; rank correct facts → auditability →
  LLM calls; ≥2-fact lead or tie). The harness never changes
  config; `--apply-default` writes the recommendation into
  `llm.architecture` only when explicitly passed after a
  real-model run and is refused for `--fake`. Placeholder
  model without `--fake` fails with instructions.
  `FakeD7LLM` is a scripted smoke model (extraction reads
  the document, judge compares birth facts, agent walks the
  tools batching independent calls); fake reports are
  labelled not-evidence. Fake smoke (1 repeat, no smoke
  repeat): all three architectures 8/8 tasks, 3.00 correct
  facts, 0 false merges/hallucinations, 100% auditability;
  LLM calls/task tool-calling 4.38, pipeline 3.25, hybrid
  2.38 — recorded as a smoke result only.
- **Judgment calls**: (1) `test` retained as a fourth
  selectable architecture (legacy worker) and shipped
  default until the owner's harness run; owner-correctable.
  (2) Planning turns consume LLM budget, so tool-calling
  pays for its own decisions — that cost is part of what the
  harness measures. (3) T7 is scored at planner level (D10
  parking is architecture-independent by design). (4) Fresh
  fixture seed per task run (isolation over sequential
  state). (5) Extraction provenance is remembered by the
  tool registry so proposals stay auditable even when a
  tool-calling model does not repeat judge metadata.
- Tests 517 → **541 passed + 1 skipped** (24 new in
  `tests/test_sprint7b.py`: client tool-call parsing +
  malformed arguments, fake scripted turns, tool-calling
  propose-never-auto-add / error-back / repeated-call /
  budget park / living block / duplicate-different / no-LLM
  park, hybrid planning-tools-only + no-search failure +
  merge proposal, architecture switch for all three +
  implemented/status + default still `test`, decision-rule
  elimination/winner/tie, fake harness end-to-end 8/8×3,
  CLI fake-apply-default and placeholder refusals). Two 7a
  tests that asserted tool-calling/hybrid were unimplemented
  were replaced with implemented-behaviour tests. Ruff
  clean; mypy --strict clean.

## GitHub repository

- Public repo `nckrdgrs/genealogy-agent`, branch `main`,
  https://github.com/nckrdgrs/genealogy-agent — created by the owner
  on github.com 2026-12-08 (the Muse GitHub App cannot create a
  user-account repo via API: `POST /user/repos` returns 403
  "Resource not accessible by integration" even with All
  repositories selected; reads work fine). Standing workflow: push
  the code after each completed sprint.
- First push 2026-12-08: Sprint 4b state, 98 files, commit
  `8463f1e3e35acc0f2aa91ebdb326ff127653943b` ("Initial commit:
  genealogy agent through Sprint 4b (evidence scoring)"), verified
  by reading the repo root, `genealogy_agent/`, and `tests/` back
  from GitHub. Sync record at
  `~/workspace/genealogy-agent.muse-github-snapshot-sync.json`.
  Excluded from pushes: `.venv/`, `.kanbn/`, `logs/`, `data/`,
  `*.zip`, `.validator-work/`, caches, `__pycache__`, any real
  `.env` (only `.env.example` is pushed).

## Validator script (historical — removed Sprint 9)

- `ms-validator.sh` (2026-12-07, removed 2026-12-13 at owner
  direction; was his building convenience only): quick real-use-case checks
  for the project, replacing the owner's earlier one-off script. No
  hard-coded paths — it runs from its own directory, or `--dir PATH`.
  Default run: venv setup + install, `genealogy status`, pytest,
  `llm-smoke` (reported SKIP while the model is the placeholder, not a
  failure). `--with-seed` seeds a synthetic demo tree, imports the
  golden fixture, and exports GEDCOM + JSON in an isolated temp dir
  that is deleted afterwards — the real tree is never touched.
  `--with-webui` starts the UI on 127.0.0.1:8469, checks
  `/queue`, `/tree`, `/conflicts`, then stops it. `--all` runs
  everything; `--fresh`, `--no-install`, `--skip-tests`, `--skip-llm`,
  `--setup-env`, `--port N` adjust the run. Every step reports
  PASS / FAIL / SKIP with a summary; exit code is 1 on any failure.
  The venv location is hardcoded as `VENV_DIR` near the top of the
  script (owner's machine path, Milestones folder) — update that one
  line when moving to a new milestone folder. Run artifacts are kept
  in `.validator-work/` next to the script (step log, demo tree,
  exports, web UI log) — never in /tmp, never deleted on exit; the
  demo tree is rebuilt at the start of each `--with-seed` run so
  re-runs still work. Verified 2026-12-07: default run 3 pass +
  1 skip; `--all` 13 pass + 1 skip; after the work-dir change,
  `--all` run twice in a row gave 14 pass + 1 skip each time with
  the artifacts still on disk after both runs.

## LLM configuration

- Model and endpoint are configured by environment variables, documented
  in `.env.example`: `GENEALOGY_LLM_PROVIDER`, `GENEALOGY_LLM_BASE_URL`,
  `GENEALOGY_LLM_MODEL`, `GENEALOGY_LLM_TEMPERATURE`,
  `GENEALOGY_LLM_MAX_TOKENS`, `GENEALOGY_LLM_TIMEOUT_SECONDS`,
  `GENEALOGY_LLM_MAX_RETRIES` (implemented 2026-12-07, before Sprint 2).
  Loaded from the real environment and from a `.env` file (python-dotenv).
  Precedence: explicitly passed config, then env vars, then the code
  default `DEFAULT_LLM_CONFIG` in `genealogy_agent/llm/config.py`.
  Real env beats `.env`; a bad numeric value fails fast naming the var.
  API key from env only, never logged. `.env` is git-ignored and is not
  in any delivered zip.
- First model chosen by the owner, 2026-12-07 (in their local copy only,
  not in the repo): Ollama `hf.co/LiquidAI/LFM2.5-2.6B-GGUF:Q8_0`
  (LFM2.5 2.6B, Q8_0). `genealogy llm-smoke` succeeded against their local
  Ollama: 555 ms, reply "ok". The repo zip keeps the `change-me`
  placeholder so the project stays generic.
- D7 (LLM architecture) is undecided and test-first. The test plan is
  `D7_TEST_PLAN.md`; its §9 settings were agreed 2026-12-07 and folded
  into SPEC §21 and GEN-097: 3 repeats after a 1-repeat smoke run, D4
  fixed to `priority` for the test, no added task (second distractor
  deferred). The test itself runs in Sprint 7.

## Sprint 8 — Hardening & v1.0 prep (GEN-131/150/151/152)

Built and verified 2026-12-08.

- **Default architecture = hybrid.** Owner chose it directly
  2026-12-08, not from harness evidence and without a
  real-model harness run; recorded that way in config
  comments, README, SPEC §9.2/§15/§21, status strings, and
  code docstrings. `test` (legacy worker) remains selectable;
  harness `--apply-default` behaviour unchanged. Tests
  asserting the old default updated (test_config,
  test_sprint7b default test renamed); legacy-judge and
  Sprint 6 runner tests now pin `architecture: test`
  explicitly, since they exercise the legacy path with a
  JSON-only fake.
- **GEN-131 privacy audit.** Systematic trace + synthetic
  canary probes of every living-person path: LLM endpoint
  (all architectures + legacy + duplicate judge), adapter
  queries, reports, exports, logs, audit rows, web UI, CLI,
  backup. Core guards were real but name-exact and
  subject-centric; indirect leaks were found and fixed:
  (1) hybrid/tool-calling planner prompt carried due_note +
  hypothesis statements verbatim — now redacted (this was
  the shipped-default path; a 4d test caught it);
  (2) expanded living name forms (maiden/birth surname,
  reversed, first-given, name variants, diacritic/punct
  normalised) shared by privacy/tools/reports/web/CLI;
  (3) search guard joins all fields incl. place/date_range
  (split-field evasion refused); tool outputs swept at one
  choke point; full search-result dict checked;
  (4) legacy + duplicate judges sweep against ALL living
  persons (obituary survivors), failure errors sanitised;
  (5) JSON export refuses without `--include-living` (it is
  unfiltered canonical); GEDCOM exports only sources cited
  by included subjects, suppresses family events/notes when
  a spouse is hidden, redaction sweep, RESN import/export;
  (6) web `/log` gated, queue checks both merge sides,
  evidence text/filename checked, private person name hidden;
  (7) CLI queue/duplicates/unsourced/conflicts/citations/
  log/review/score/person/run-once-JSON redacted;
  (8) run/family reports post-render sweep;
  (9) tool audit/log errors carry category only, never input
  echo; search-cache retention purge >30 days;
  (10) `living_cutoff_years` floor 90 (not an off-switch),
  deceased status no longer overrides a recent birth year,
  birth year is max across approved/preferred claims;
  backup prints a sensitivity warning and chmods dest 0700.
  Audit script `scripts/privacy_audit.py` (canary tree,
  checks exports/reports/log) + `tests/test_sprint8.py`.
  Known residual: canonical `tree.json`/backup are full
  copies by design (documented, warned); log lines can still
  contain deceased subjects' names (local files, by design).
- **GEDCOM tag warnings** (deferred 547-warning item).
  Synthetic Ancestry-style 5.5.1 file: 67 warnings for 3
  people before. Now: warnings aggregated by tag/record type
  with counts + examples; no cascade into dropped/metadata
  subtrees; metadata (CHAN/RIN/_TREE/_ENCR/_COLOR/AGE/MAP/
  GIVN/SURN/SPFX/SUBM/SUBN) counted in one summary line;
  data-bearing unmapped tags (OBJE/FILE/ASSO/SSN, unknown
  custom) warn as dropped, aggregated; shared NOTE records
  no longer falsely warned; false "imported best-effort"
  wording removed. Newly supported: `_FSFTID`/`REFN`
  external ids, `ALIA`/`NICK` aka variants, `_MILT` and
  `EVEN`/`FACT` TYPE synonyms (reviewed list; unmapped TYPE
  still warns), `RESN` privacy flag. Manifest keeps the
  (now aggregated) warning list; summary carries count.
- **GEN-150 README/first-run:** status, Windows activation,
  hybrid default, GEDCOM warning behaviour, docs links,
  JSON-export flag; first-run steps followed in the
  fresh-extract smoke.
- **GEN-151 docs:** `docs/SOURCE_GUIDE.md` (per-provider
  capability/pacing/evidence/terms + adding a provider),
  `docs/RESEARCH_LOG_TEMPLATE.md`.
- **GEN-152 v1.0 checklist:** SPEC §19 run and annotated.
  Passing here: GEDCOM round-trip, no uncited agent facts,
  review queue, shared runner/reports, D4/D5/D6/D7 switches,
  D10 decay, pytest/ruff/mypy/no-secrets, README. **Pending
  owner (not claimed):** G1–G7 on a real seeded tree with
  their model, daemon first run on Windows, unattended-week
  soak. Version bumped to **1.0.0** on that basis; SPEC is
  v1.0 draft pending the owner gate. No git tag (snapshot
  push cannot tag; owner tags manually after validation).
- Tests 541 → **552 passed + 1 skipped** (9 canary/audit in
  test_sprint8, 2 GEDCOM), ruff clean, mypy --strict clean
  (64 files), privacy audit script passes.

## Sprint 9 — Validation fixes (GEN-167–171)

Built and verified 2026-12-13, from owner validation feedback
2026-12-13. All five items owner-directed.

- **GEN-167 daemon service commands.** `genealogy daemon
  install|uninstall|enable|disable` added alongside
  start/stop/status. **Linux/systemd user service only**
  (owner: "im not going to be using this on windows and i dont
  care if anyone wants to do so" — no Task Scheduler, no
  launchd; non-Linux gets a clear unsupported-platform message
  pointing at `daemon start|stop|status` / scheduled
  `run-once`). Install writes
  `~/.config/systemd/user/genealogy-agent.service`
  (idempotent, daemon-reload, does not enable or start);
  enable/disable toggle login autostart without
  starting/stopping now; uninstall stops, disables, removes
  the unit (idempotent). `daemon status` also reports service
  installed/enabled/active (human + `--json`). Tests mock
  systemctl; no real service changes. `loginctl enable-linger`
  for boot-without-login is documented, not done for the user.
- **GEN-168 ms-validator.sh removed.** Owner: it was only his
  building convenience; tests/further use do not apply. File
  deleted; references removed from README/SPEC/checklist.
  Historical PROGRESS entries mentioning it stay as history;
  the Validator script section below is historical as of
  Sprint 9.
- **GEN-169 seed refusal bug.** Root cause: the CLI prompted
  for every interactive answer (and parsed `--file`) *before*
  opening the store and checking for existing persons, so the
  refusal only arrived after all questions were answered —
  reads as "fails to refuse". The library refusal itself was
  correct. Fix: CLI checks the existing tree first and refuses
  immediately (exit 1, clear message) in both modes;
  regression test covers second seed via `--file` and
  `--interactive` with no input consumed.
- **GEN-170 living guardrails → `privacy.include_living`.**
  Owner decision 2026-12-13: default **true** — no
  living-person redaction/blocking anywhere (person, search,
  claims, queue, reports, GEDCOM/JSON exports, web UI,
  adapter queries, LLM prompts/tool layer, duplicate judge);
  `--include-living` flags kept working (redundant). False
  restores Sprint 8 behaviour exactly. Invalid value fails
  fast. Flag threaded through privacy module, store/canonical
  files, worker, duplicates, tool registry, architectures,
  reports, web UI, CLI. `scripts/privacy_audit.py` now tests
  the false mode and asserts the true default. Existing
  guardrail tests (11) pin `include_living: false`; Sprint 9
  tests cover both modes across CLI, export, report, web UI,
  and tool layer.
- **GEN-171 `genealogy claims`.** Lists claims (id, person,
  type, value, date, place, status, confidence, citation
  count) with `--person/--status/--type/--limit/--json`,
  respecting include_living — the discovery step for
  `genealogy citations --claim <id>`.
- Tests 552 → **564 passed + 1 skipped** (12 new in
  test_sprint9), ruff clean, mypy --strict clean (65 files),
  privacy audit script passes (false mode). Note:
  `test_concurrent_processes_write_safely` failed in 2 of 3
  full-suite runs this sprint (the previously reported
  flake/race, still unresolved; not touched by Sprint 9);
  isolated re-runs pass.

## Sprint 10 — Narration + parked/blocked view (GEN-172–173)

Built 2026-12-14, from owner validation feedback 2026-12-14.
Verification per the owner's new turnaround pipeline
(2026-12-14): quick smoke only before push (ruff, mypy
--strict, new + directly affected tests), pushed marked
unverified so the owner can pull/test in parallel; full suite
+ fresh-extract run after. Full verification landed
2026-12-14 (below).

- **GEN-172 terminal narration everywhere.** Owner: "the
  scan-gaps should output to the terminal exactly what its
  doing according to the verbosity level. realistically
  everything should". Every CLI command (status, llm-smoke,
  backup, export, seed, import-gedcom, undo-import,
  import-files, webui, person, queue, search, scan-gaps,
  duplicates, plan, run-once/manual, d7-harness, daemon
  start/stop/status/install/enable/disable/uninstall/run,
  report, claims, citations, unsourced, log, conflicts,
  undo-audit, review list/actions, score) and the long-running
  internals (gap scan, planner, worker sprint/task loop,
  runner, daemon loop) now narrate to stderr via the existing
  `logging.console_level` / `-v` / `-q` system: INFO =
  meaningful steps with counts as they happen (scan-gaps:
  persons examined, gaps by type, tasks created/updated,
  conflict/duplicate phases), DEBUG = per-item detail (per
  person scanned, per task planned, per claim/task/pair
  listed, per file copied/verified), WARNING = warnings/errors
  plus the final result line on stdout. stdout stays clean;
  `--json` purity tested. Planner per-task decision lines
  moved INFO→DEBUG (summary stays INFO) to avoid per-row spam
  at scale. Web UI startup banner moved print→logger (stderr).
  One existing test file updated for the renamed status
  narration line (`status checked` → `status: done`).
- **GEN-173 parked/blocked task view.** Owner: "need a way to
  view parked/blocked tasks". `genealogy queue --parked` /
  `--blocked` (both together = both; `--status parked|blocked`
  same detail; `--json` rows) list id, type, person, reason,
  since, attempts, next retry/eligible time, hypothesis, due
  note, oldest first. Reason/since/next-retry are now recorded
  on the task at every park/block site (planner distance park,
  worker budget/attempts/hypotheses-resolved parks with
  next-try date, living-guard blocks, duplicate-check block,
  architecture parks via the shared service) — additive
  migration 007 (`status_reason`, `status_since`,
  `next_retry_at`); re-opening clears them; audit undo restores
  them. Pre-007 rows fall back to parsing the `[parked: ...]` /
  `[blocked: ...]` due-note suffix, since falls back to
  `updated_at`. `genealogy status` (human + `--json`) shows
  parked/blocked counts; web UI `/queue` lists them with
  reasons (living-filtered when include_living is false).
- Smoke: 15 new tests in test_sprint10 (narration at
  INFO/DEBUG/WARNING + config level, `--json` purity,
  representative commands, run-once sprint narration,
  parked/blocked views + JSON + legacy fallback + status
  counts + planner reason + web UI + migration 007 on a
  simulated old DB); directly affected files green
  (test_logging, test_cli_sprint4, test_queue, test_planner,
  test_webui, test_cli, test_sprint9, test_sync, test_store:
  130 passed with test_sprint10; test_worker, test_sprint7a,
  test_sprint7b, test_sprint6, test_duplicates: 112 passed).
  Ruff clean, mypy --strict clean (65 files). Expected suite
  total 579 + 1 skipped once the full run lands.
- Full verification 2026-12-14: project-dir suite first run
  578 passed + 1 skipped + 1 failed —
  `test_old_database_migrates_with_data_intact` hardcoded
  migrations 001–006 and didn't know Sprint 10's 007; test
  updated to expect 001–007 (fix-forward). Ruff clean, mypy
  --strict clean (65 files), privacy audit passed
  (include_living=false canary absent). Fresh-extract smoke
  from genealogy-agent-sprint10.zip (137 entries): fresh
  venv, `pip install -e ".[dev]"`, `genealogy status`,
  `genealogy queue --parked`, `genealogy scan-gaps --help`
  OK; full suite in extract **579 passed + 1 skipped**.
  Concurrency intermittent did not occur in either run.

## Decisions recorded (conventions the owner may correct)

- Preferred-claim rule: highest confidence, then most recently created,
  then smallest id. Uses `created_at`, not `updated_at`, because the
  selector's own demotion would otherwise flip the next selection.
- `abt` means ±2 years (v1 convention).
- Living-person test uses the latest possible birth year, so a person
  with no birth or death fact counts as possibly living, and a name-only
  tree exports an empty GEDCOM until vital facts exist.
- Imported-claim confidence is 50 ("imported, unverified"); seed
  confidence is 100 ("owner stated it").
- GEDCOM parser is in-house, no library: `gedcom7` 1.4.0 is GEDCOM 7-only
  and strict (raises on non-compliant files, which Ancestry 5.5.1 exports
  are); `python-gedcom` 1.1.0 is 5.5.1-only with no GEDCOM 7 citation
  support. No single library covered both, and the mapping into the
  fact-centric store is project-specific.
- Migrations are `create_all` + a `schema_migrations` row (no Alembic).
  Alembic adoption trigger (GEN-157, Sprint 4d): the first
  *non-additive* schema change (column drop, rename, or type
  change). Additive tables/columns/indexes stay small idempotent
  migration functions until then.
- Seed prints the root person id and asks the owner to set
  `tree.root_person_id` in `config.yaml`; it does not edit the config
  file itself.
- Import runs in bulk mode (files written once at the end) and does not
  resolve a pre-existing divergence; the next normal write does.
- Date parser extended for GEDCOM round-tripping: `BET JAN 1871 AND MAR
  1871`, `BET 12 MAR 1842 AND 3 JUN 1850`, and ISO year-month (`1842-03`).
- Quarter norm is `1871-Q1`; GEDCOM renders quarters as
  `BET JAN 1871 AND MAR 1871`.
- Proposal change schema (Sprint 3): `add_claim` / `update_claim` /
  `merge_persons` / `keep_separate`, each as one JSON object in
  `change_json`. Review actions are implemented once in
  `tree/review.py` and shared by the CLI and the web UI.
- A direct contradiction (Sprint 3) is two approved/preferred claims
  about the same subject and single-valued fact (birth, death,
  burial, baptism, marriage, divorce) with different values.
  Multi-valued facts and `name` claims can never contradict.
- "Approved evidence" for D10 distance (Sprint 3) is an
  approved/preferred claim with at least one citation. Proposed
  claims do not count.
- Rejected-not-re-proposed (Sprint 3) is enforced by comparing the
  canonical JSON of a new proposal's change against rejected
  proposals' `change_json`.
- Web UI framework (Sprint 3): FastAPI + uvicorn (+ python-multipart
  for forms). Host is fixed to 127.0.0.1 in code, not configurable;
  port is `webui.port` in `config.yaml`.
- Planner default strategy is `priority` (GEN-046, Sprint 4a):
  SPEC §10.1 already defines the priority order (conflicts first,
  closest generations, easiest wins); the D7 test plan fixes
  `priority` for the architecture experiment; the goal "all lines
  equally" is served by the priority scorer's generation-closeness
  weighting plus D10 decay, while plain BFS would work conflicts
  and brick walls last. `bfs` stays available in config.
- Both-mode scoring (GEN-062, Sprint 4b): the weighted score is
  the auditable base; the Bayesian posterior is the corroboration
  update. Final score is the weighted score unless the Bayesian
  score is lower by more than `both_mode_divergence` (default
  20), in which case the finding is capped at the Bayesian score
  with `bayesian_cap: true` in the breakdown. Corroboration can
  only temper the base, never inflate it.
- Scoring bands (GEN-063, Sprint 4b): high ≥ 85, medium ≥ 60,
  lead ≥ 40, discard below 40. Auto-add at ≥ 85 only when
  explicitly enabled (OFF by default); otherwise high findings
  propose. A re-proposed fact at a different score is the same
  change: review change identity ignores claim confidence.
- Duplicate fuzzy weights (GEN-070, Sprint 4c): name 40, dates
  30, places 15, relatives 15 (code constants; only the
  thresholds and the birth-year window are config). A factor
  with no data on one side scores a neutral 50; relatives on
  one side only score 30. Date-gap sub-scores: 0 years → 100,
  1 → 85, 2 → 70, 3 → 55, 4 → 40, 5 → 25, 6 → 15, 7 → 8, 8+ → 0.
- Duplicate modes (GEN-072, Sprint 4c): in `both` mode a pair
  must pass the fuzzy review threshold AND the judge; in `llm`
  mode the judge alone decides (the fuzzy score is recorded but
  does not gate). With no LLM client every mode degrades to
  fuzzy candidates and the worker judges later.
- Duplicate auto-merge rule (GEN-073, Sprint 4c, mirroring
  Sprint 4b): no auto-merge by default; auto-merge only when
  the pair score is at or above `merge_threshold` AND auto-add
  is explicitly enabled in config. Otherwise the pair becomes a
  proposal for human review.
- Merge keep/remove choice (GEN-073, Sprint 4c): the person
  with more live claims is kept; tie goes to the
  earlier-created person, then the smaller id.
- Duplicate-task priority (GEN-155, Sprint 4d): score-scaled,
  `task_priority_base + task_priority_per_point * score`
  (defaults 10 + 0.6·score), owner-correctable in config. The
  flat SPEC §10.1 duplicate weight (90) remains only as the
  fallback for a task whose score cannot be recovered.
- Possibly-living privacy (GEN-159, Sprint 4d; revised Sprint
  9): originally no off-switch. Owner decision 2026-12-13
  added `privacy.include_living`, default true (no guardrails);
  false restores the Sprint 8 guardrails, cutoff years apply.
- Search cache identity (GEN-154, Sprint 4d): structured query
  minus `date_range` (see Sprint 4d section); revisit with real
  adapters if a source's results truly differ by range.
- Write coalescing (GEN-161, Sprint 4d): measured 3.16 s
  canonical rewrite per mutation at 2,000 persons; verdict is
  coalescing needed before Sprint 6 unattended runs, not built
  in 4d.

# Genealogy AI Agent — Scrum Product Backlog & TODO List

**Project:** Autonomous Genealogy Researcher & Family Tree Builder
**Spec:** `SPEC.md` v0.2 (2026-12-07) — this backlog builds that spec, nothing else
**Status:** PLAN ONLY — do NOT start coding until the owner asks for a
specific aspect / sprint. The owner copies artefacts here into their
own local workspace and may make local changes.
**Language:** Python 3.12+, local-first
**First win (G1):** Verified tree to 4 generations
(to great-great-grandparents, up to 30 direct ancestors + spouses),
all lines equally, for the owner's family first, reusable later
(clone → set starting person → run).

---

## How to use this backlog

- **Product Owner:** FigureItOut. Only the owner reorders the backlog,
  changes scope, or accepts a sprint.
- **How work is picked up:** One sprint at a time, only when the owner
  asks for that sprint / story. A sprint is not started by the backlog
  existing.
- **Story format:** `As a [role], I want [capability], so that [outcome].`
  Every story has acceptance criteria. A story is done only when its
  acceptance criteria pass *and* the Definition of Done below passes.
- **Estimates:** Story points, Fibonacci-ish (1, 2, 3, 5, 8, 13).
  1 = < half a day, 3 = ~1 day, 5 = 2–3 days, 8 = ~a week, 13 = split it.
  Estimates are for one developer working in this repo; they are
  planning aids, not commitments.
- **Traceability:** Every story lists the spec section and the
  D-decision it implements (D1–D10). If a story has no D or spec
  reference, it does not belong in v1.
- **Config-selectable rule:** Where the spec says “implement all,
  config-selectable” (D4, D5, D6, D8), the story must deliver *all*
  options behind one interface + a config switch, with a test that
  switching the config actually switches behaviour. Delivering one
  option does not close the story.

### Definition of Ready (a story can enter a sprint)

- [ ] Acceptance criteria are written and testable
- [ ] Dependencies are done or explicitly in the same sprint
- [ ] Fixture / test data needed is named (synthetic only, no real
  living-person data, no real credentials)
- [ ] Config keys it introduces are named

### Definition of Done (every story, every sprint)

- [ ] Code + tests merged, `pytest` passes, `ruff` clean
- [ ] `mypy --strict` passes on core modules, or a documented exception
- [ ] No secrets in code, logs, or fixtures; `.env.example` updated if needed
- [ ] Config example + README updated for the new capability
- [ ] Golden-fixture test passes (or a new fixture is added and passes)
- [ ] Audit / research-log entry is written for any tree change the
  story enables
- [ ] Spec updated if the story changed a decision (with date + reason)

### Sprint cadence (proposed, not a commitment)

- 1–2 week sprints, sprint review = demo on the synthetic 4-generation
  fixture + a short written note. Retrospective = one thing to keep,
  one thing to change. Backlog refinement happens between sprints,
  not during them.

---

## Decision traceability — D1–D10

| Decision | What was decided | Backlog epics |
|----------|------------------|---------------|
| D1 | Hybrid SQLite + files as source of truth | E2, E3, E12 |
| D2 | Fact-centric — every fact is a claim row with source | E2 |
| D3 | Full provenance stored | E2, E4, E5 |
| D4 | All 3 traversals (BFS / priority / DFS), config-selectable | E5 |
| D5 | Fuzzy scoring + LLM judge, config-selectable (fuzzy / llm / both) | E7 |
| D6 | Weighted rules + Bayesian update, config-selectable | E6 |
| D7 | LLM architecture TEST FIRST — skills file + tools, test tool-calling vs pipeline vs hybrid | E9 |
| D8 | All execution modes — daemon + cron/run-once + manual, shared runner | E10 |
| D9 | Local web UI review queue (localhost-only) | E11 |
| D10 | Evidence-distance gradual decay, config step limit + decay rate | E5 |

---

## Product Backlog — Epics & Stories

### Epic E1 — Repo, skeleton & config
*Goal: a clone-able repo a stranger can run. Spec §15, §16, §2 ¶9–11.*

- **GEN-001 — Create the clone-able repo skeleton [3]**
  As a new user, I want to clone the repo and see a clear layout,
  so that I can find code, config, and docs without guessing.
  Acceptance: `README.md` (clone → configure model in code →
  set starting person → run), `pyproject.toml` (Python 3.12+),
  `LICENSE`, `.gitignore` (data/, .env, *.db), `config.example.yaml`,
  `.env.example` with dummy values only. No family data, no paths,
  no secrets in the repo.
  Tasks: create layout per SPEC §16; add README first-run steps;
  add gitignore; verify a fresh clone has no secrets (`grep` check).

- **GEN-002 — Config loader: `config.yaml` + `.env` [3]**
  As a user, I want all behaviour in one config file, so that I can
  change strategy, thresholds, and schedules without editing code.
  Acceptance: `config.py` loads `config.yaml`, validates with
  Pydantic, fails fast with a clear error on a bad key, and
  `config.example.yaml` documents every key in SPEC §15 v0.2
  (including `research.strategy`, `scoring.method`,
  `duplicates.method`, `execution.mode`,
  `research.max_steps_from_approved_evidence`,
  `research.evidence_decay_per_step`, `generations_target: 4`).
  Tasks: Pydantic config models; loader + validation; example file;
  unit tests for bad/missing keys.

- **GEN-003 — Logging & run IDs [2]**
  As a researcher, I want every run logged with a run ID, so that
  any finding can be traced to its run.
  Acceptance: rotating `logs/agent.log`, per-run `logs/runs/<id>/`,
  log lines include run_id, module, and (never) secrets or PII
  beyond a person UUID.
  Tasks: logging setup; run-id context; log-rotation test.

- **GEN-004 — CLI entry point [3]**
  As a user, I want a `genealogy` CLI, so that I can run status,
  import, export, and manual runs from a terminal.
  Acceptance: `genealogy status`, `genealogy --help`, and
  `genealogy --json` work with no tree yet; every CLI action that
  changes the tree writes to the audit log.
  Tasks: Typer/Click app; `status` command; JSON output flag.

### Epic E2 — Data model, storage & sync (D1, D2, D3)
*Spec §8. This epic is the foundation — nothing else can be trusted
until it is right.*

- **GEN-010 — Person / family entities (identity only) [3]**
  As the system, I want persons and families stored with stable
  UUIDs, so that external IDs never become the primary key.
  Acceptance: `persons` (UUID, names, sex, living/deceased/unknown,
  privacy flag), `families`, `person_family` (role child/spouse);
  FamilySearch / Ancestry IDs are external identifiers only.
  Tasks: SQLAlchemy models; Pydantic models; migration 001.

- **GEN-011 — Fact-centric claims table (D2) [8]**
  As a researcher, I want every fact to be its own claim row with
  source and confidence, so that conflicting facts can coexist.
  Acceptance: `claims` table per SPEC §8 v0.2 (subject, claim_type,
  value_raw, value_norm, date_raw, date_norm, date_qualifier,
  place_raw, place_norm, status proposed/approved/rejected/
  preferred, confidence); a person row holds *no* birth/death
  dates; two conflicting birth-year claims can both exist and
  be listed.
  Tasks: claims model + migration; claim CRUD; preferred-claim
  selector (explicit rule, logged); tests with conflicting claims.

- **GEN-012 — Uncertain dates, name variants & places [5]**
  As a researcher, I want `abt / bef / aft / range` dates, alternate
  names, and raw + normalised places stored, so that the original
  wording is never lost.
  Acceptance: date parser for `abt 1842`, `bef 1900`, `1840–1850`,
  `Q1 1871`; name-variant table (aka, maiden/married, spelling);
  place raw + normalised; round-trip preserves the raw text.
  Tasks: date normaliser + tests (edge cases); name-variant model;
  place normaliser (no external gazetteer in v1).

- **GEN-013 — Sources, citations & evidence vault (D3) [5]**
  As a researcher, I want every source and citation to be a
  first-class record, so that a fact can be traced to a page/image.
  Acceptance: `sources`, `citations` (fact → source → evidence),
  `evidence` (file path, SHA-256, MIME, extracted text);
  files under `data/evidence/` are never modified; original file
  hash is stored and verified on read.
  Tasks: vault module; hash + store; citation linking; tests.

- **GEN-014 — Full provenance tables: hypotheses, findings, proposals, audit, runs (D3) [5]**
  As a researcher, I want hypotheses, scores, search logs,
  proposals, and audit kept, so that any finding is reproducible.
  Acceptance: `research_tasks`, `hypotheses`, `findings`,
  `proposals`, `audit_log`, `runs` per SPEC §8; every agent
  tree change has a before/after JSON in `audit_log`.
  Tasks: provenance models + migrations; audit writer; tests.

- **GEN-015 — Hybrid SQLite + files sync (D1) [8]**
  As a user, I want SQLite as the working store and files as the
  portable canonical copy, so that I can back up, diff, and clone
  the tree.
  Acceptance: after every approved change *and* on export/backup,
  GEDCOM/JSON files are written; on divergence, the newer
  approved-change timestamp wins and the divergence is logged;
  never silently overwritten; a file-only rebuild of SQLite
  produces the same persons/claims/citations (test).
  Tasks: sync module; export-on-approve hook; import-from-files;
  divergence test; backup command (`genealogy backup`).

- **GEN-016 — Privacy: living persons [3]**
  As a user, I want living people private by default, so that
  exports and reports never leak them.
  Acceptance: born <110 years ago with no death date = possibly
  living → private; GEDCOM export and reports exclude living
  persons unless `--include-living` is passed explicitly;
  no living-person data is sent to a source adapter.
  Tasks: privacy module; export filter; tests.

### Epic E3 — Seed & GEDCOM import/export
*Spec §6.1, §7.5. Seed for the owner: known parents/grandparents +
Ancestry GEDCOM export.*

- **GEN-020 — Seed from user-supplied facts [3]**
  As a new user, I want to set my starting person, so that the
  agent has a root to work from.
  Acceptance: `genealogy seed --interactive` (or `seed.json`)
  creates the root person + known parents/grandparents as claims
  with status `approved` and source `user-supplied`; the agent
  never invents seed facts; seed is logged as run 0.
  Tasks: seed schema; interactive prompt; validation.

- **GEN-021 — GEDCOM 7 import [8]**
  As a user, I want to import a GEDCOM file, so that an existing
  tree becomes the starting tree.
  Acceptance: GEDCOM 7 import creates persons/families/claims
  with citations where present; GEDCOM 5.5.1 imports best-effort
  with a warning log for lossy fields; import is logged and
  reversible (import run can be undone).
  Tasks: GEDCOM parser (maintained library if it supports GEDCOM 7
  citations, otherwise focused in-house parser + tests); import
  runner; lossy-field warnings.

- **GEN-022 — Ancestry GEDCOM export import path [3]**
  As the owner, I want to import my Ancestry.com tree, so that
  it becomes the seed.
  Acceptance: documented steps (Ancestry → tree settings →
  download GEDCOM) in README; imported Ancestry facts are claims
  with source `Ancestry`, not treated as verified until they pass
  the same evidence check; no Ancestry login/scraping in v1.
  Tasks: README steps; import test with a synthetic Ancestry-style
  GEDCOM; source labelling.

- **GEN-023 — GEDCOM 7 export [5]**
  As a user, I want to export the tree to GEDCOM 7, so that I can
  use it in other tools.
  Acceptance: export writes persons, families, events, citations,
  and notes; living-person filter applies; export → import
  round-trip loses no persons, families, events, or citations
  (golden-fixture test).
  Tasks: GEDCOM writer; preferred-claim selection for export;
  round-trip test.

- **GEN-024 — Local file import (docs / photos / CSV / notes) [5]**
  As a user, I want to import scans, PDFs, images, CSVs, and notes,
  so that local evidence enters the vault.
  Acceptance: `.ged/.csv/.pdf/.jpg/.png/.tiff/.txt/.md` import,
  each file hashed and logged, reversible; transcriptions stored
  verbatim + normalised extraction (extraction labelled as such).
  Tasks: file importer; MIME handling; import log.

### Epic E4 — Evidence, citations & research log
*Spec §7.2.*

- **GEN-030 — Citation workflow [3]**
  As a researcher, I want to cite a fact to a specific source
  page/image, so that the citation is checkable.
  Acceptance: a claim can have ≥1 citation (source + evidence +
  quote/page); a claim with 0 citations is listed as unsourced.
  Tasks: citation API; unsourced-facts query; tests.

- **GEN-031 — Research log per person / per fact [3]**
  As a researcher, I want a written research log, so that I can
  see what was searched, found, and rejected, and why.
  Acceptance: per-person and per-fact log views (CLI + web UI);
  negative searches are logged with exact query + date range.
  Tasks: log writer/reader; log export (Markdown).

- **GEN-032 — Conflict display [5]**
  As a researcher, I want conflicting claims shown side by side,
  so that I can resolve them.
  Acceptance: any direct contradiction forces the finding to
  Propose (regardless of score), with both sources shown;
  conflict list is a first-class queue item.
  Tasks: conflict detector; conflict view in web UI; tests.

### Epic E5 — Research engine: planner, worker, decay (D4, D10)
*Spec §6.2, §10. This is the autonomous loop.*

- **GEN-040 — Task queue & task types [5]**
  As the agent, I want a prioritised task queue, so that I work
  the highest-value gap first.
  Acceptance: queue with types `missing_event`, `unsourced_fact`,
  `brick_wall`, `conflict`, `duplicate_review`,
  `place_standardise`, `source_check`; tasks are persisted in
  SQLite (no in-memory-only queue); a task can be open /
  in_progress / done / parked / blocked.
  Tasks: queue model; queue CLI (`genealogy queue`); tests.

- **GEN-041 — Hypothesis generation (explicit, testable, logged) [5]**
  As the agent, I want to form 1–3 testable hypotheses per task,
  so that research is falsifiable.
  Acceptance: hypotheses are logged *before* searching, with
  status open/supported/contradicted/inconclusive; a hypothesis
  that is contradicted is logged so it is not re-searched blindly.
  Tasks: hypothesis module; logging; tests.

- **GEN-042 — Name-variant & search-variant generation [3]**
  As the agent, I want spelling, initial, maiden/married, and
  phonetic variants generated and logged, so that searches are
  not silently narrow.
  Acceptance: variant list per search is logged; variants are
  bounded (config max per task).
  Tasks: variant generator; phonetic helper; tests.

- **GEN-043 — Planner: BFS strategy (D4) [5]**
  As the agent, I want a breadth-first strategy, so that all
  4 generations fill evenly.
  Acceptance: BFS implements the planner interface; given the
  fixture, it visits generation by generation; unit test with
  a small synthetic tree.
  Tasks: planner interface; BFS implementation; tests.

- **GEN-044 — Planner: priority-queue strategy (D4) [5]**
  As the agent, I want a priority-queue strategy, so that the
  highest-value gap is picked each time.
  Acceptance: priority strategy implements the same interface;
  it scores gaps by configurable weights (conflicts first,
  closest generations, easiest wins); switching
  `research.strategy` to `priority` actually changes the order
  (test).
  Tasks: priority scorer; strategy implementation; tests.

- **GEN-045 — Planner: DFS strategy (D4) [5]**
  As the agent, I want a depth-first strategy, so that one line
  can be followed down until it hits a wall.
  Acceptance: DFS implements the same interface; it follows one
  line down, then the next; switching config changes behaviour.
  Tasks: DFS implementation; tests.

- **GEN-046 — Planner config switch (D4) [2]**
  As a user, I want to pick the traversal in config, so that I
  can change strategy without editing code.
  Acceptance: `research.strategy: bfs | priority | dfs` is read
  at runtime; an invalid value fails fast with a clear error;
  default is documented (default TBD — decide in Sprint 4).
  Tasks: config wiring; validation; test for each value.

- **GEN-047 — Evidence-distance gradual decay (D10) [8]**
  As the agent, I want priority to decay with distance from
  user-approved evidence, so that I do not spend time on a
  false-positive line.
  Acceptance: distance = tree steps (person/family edges) from
  the hypothesis person to the nearest person/fact with
  user-approved evidence; `priority = base * (decay ^ distance)`,
  with `research.max_steps_from_approved_evidence` and
  `research.evidence_decay_per_step` from config; a hypothesis
  beyond the limit is parked, not deleted; approving closer
  evidence re-prioritises it (test: approve a close fact, watch
  the parked hypothesis rise).
  Tasks: distance calculator (shortest path in the tree);
  decay in planner; planner log line includes distance +
  decayed priority; tests with synthetic chains.

- **GEN-048 — Worker: bounded, resumable, idempotent [5]**
  As the agent, I want each task bounded and resumable, so that
  a crash never corrupts the tree or loses work.
  Acceptance: max searches/task (default 5), max LLM calls/task
  (default 10), max wall-clock/task (default 10 min); exceeding
  a bound parks the task; findings are written incrementally;
  re-running the same job creates no duplicate persons, facts,
  or proposals.
  Tasks: worker runner; bounds; idempotency tests; crash-resume test.

- **GEN-049 — Search cache & rate limiting [3]**
  As the agent, I want search results cached and rate-limited,
  so that I do not re-query or get blocked.
  Acceptance: cache key = query + adapter + date; default
  ≤1 request / 2 s per adapter; exponential back-off on 429/5xx;
  a blocked source is logged and skipped, not retried aggressively.
  Tasks: cache table; rate limiter; back-off; tests.

- **GEN-050 — Stopping rules & parking [2]**
  As the agent, I want to stop re-searching a hypothesis after
  N attempts with no new information, so that I do not loop.
  Acceptance: `max_attempts_per_hypothesis` (default 3) parks the
  task with a “next try when…” note.
  Tasks: attempt counter; parking logic; tests.

### Epic E6 — Evidence scoring (D6)
*Spec §10.3.*

- **GEN-060 — Weighted-rules scorer (D6) [5]**
  As a researcher, I want a deterministic weighted score, so that
  I can audit why a finding scored 82 and not 64.
  Acceptance: factors = source type, independence, directness,
  consistency, informant quality, corroboration; weights are
  config; every finding stores its factor breakdown.
  Tasks: weighted scorer; config weights; breakdown storage; tests.

- **GEN-061 — Bayesian scorer (D6) [5]**
  As a researcher, I want a Bayesian update score, so that
  corroboration updates confidence coherently.
  Acceptance: prior + per-source update; every finding stores
  prior, updates, and posterior; switching
  `scoring.method` to `bayesian` changes scores (test).
  Tasks: Bayesian scorer; prior config; tests.

- **GEN-062 — Scoring config switch + both-mode (D6) [3]**
  As a user, I want to pick the scoring method in config, so that
  I can compare them.
  Acceptance: `scoring.method: weighted | bayesian | both`;
  both-mode is defined (e.g. weighted as auditable base,
  Bayesian as corroboration update) and documented; both-mode
  stores both breakdowns.
  Tasks: scorer interface; both-mode combiner; tests.

- **GEN-063 — Confidence bands & thresholds [2]**
  As a user, I want confidence bands to drive action, so that
  high scores can auto-add and medium scores go to review.
  Acceptance: bands 85–100 high, 60–84 medium, 40–59 lead,
  0–39 discard; auto-add ≥85 (OFF by default), propose ≥60;
  thresholds are config.
  Tasks: band logic; threshold config; tests.

### Epic E7 — Duplicate detection / entity resolution (D5)
*Spec §10.4.*

- **GEN-070 — Blocking + fuzzy scoring (D5) [8]**
  As the agent, I want fuzzy candidate detection, so that
  spelling variants and “abt” dates do not create duplicates.
  Acceptance: blocking (surname / soundex / birth-year window)
  + similarity (name, dates, places, relatives) with a weighted
  score; candidates above review threshold are listed, never
  auto-merged below merge threshold.
  Tasks: blocking; similarity functions (Jaro-Winkler /
  Levenshtein, date tolerance); score breakdown; tests with
  planted distractors.

- **GEN-071 — LLM judge for candidate pairs (D5) [5]**
  As the agent, I want an LLM judge for tricky pairs, so that
  context (relatives, places) can decide a match.
  Acceptance: LLM judge receives both candidate records +
  evidence, returns same/different + justification (JSON,
  Pydantic-validated); justification is stored with the pair.
  Tasks: judge prompt (versioned); JSON validation; tests with
  mock LLM.

- **GEN-072 — Duplicate config switch + both-mode (D5) [3]**
  As a user, I want to pick duplicate detection in config.
  Acceptance: `duplicates.method: fuzzy | llm | both`; in
  both-mode fuzzy is the filter and LLM is the judge;
  merge/review thresholds are config.
  Tasks: duplicate interface; both-mode pipeline; tests.

- **GEN-073 — Merge / keep-separate workflow [5]**
  As a researcher, I want to merge or keep separate with a reason,
  so that a decision is reversible and logged.
  Acceptance: merge creates one person, keeps both claim sets,
  logs before/after; keep-separate records the reason so the
  pair is not re-proposed; undo restores the pre-merge state.
  Tasks: merge service; undo; web UI actions; tests.

### Epic E8 — Source adapters
*Spec §11. Read-first, rate-limited, no scraping of forbidden sites.*

- **GEN-080 — Source adapter interface [3]**
  As a developer, I want one adapter interface, so that a new
  source can be added without changing the research loop.
  Acceptance: `SourceAdapter` protocol (`search`, `fetch`,
  `rate_limit_seconds`); `SearchQuery`, `SearchResult`,
  `Evidence` types; mock adapter for tests.
  Tasks: base protocol; types; mock adapter.

- **GEN-081 — Local-files adapter [3]**
  As a user, I want local documents to be searchable, so that
  my own evidence is used first.
  Acceptance: local-files adapter searches the evidence vault
  by name/date/place; always available, no network.
  Tasks: local adapter; tests.

- **GEN-082 — FamilySearch adapter (official API, read-first) [8]**
  As a researcher, I want FamilySearch records, so that census
  and vital records can be found.
  Acceptance: person search + record search via official API,
  OAuth / user credentials from `.env` only; source attachment
  is a citation only (no auto-attach to FamilySearch in v1);
  rate limits respected; errors logged.
  Tasks: API client; search/fetch; credential handling; tests
  with mock API. *Blocked on: owner confirms FamilySearch
  account / API use (SPEC §20 Q3).*

- **GEN-083 — Public-archives adapter [5]**
  As a researcher, I want one or two no-login public sources,
  so that newspapers / archives can corroborate.
  Acceptance: e.g. Chronicling America, behind the same
  interface, labelled secondary/newspaper evidence; rate-limited.
  Tasks: public adapter(s); tests.

- **GEN-084 — Adapter registry & enable/disable in config [2]**
  As a user, I want to enable/disable sources in config.
  Acceptance: `sources.<name>.enabled` works; a disabled source
  is never queried; an enabled source that blocks is logged
  and skipped.
  Tasks: registry; config wiring; tests.

### Epic E9 — LLM layer, skills file, tools & D7 test (D7)
*Spec §9. D7 is test-first — do not lock the architecture on paper.*

- **GEN-090 — LLM client: model + endpoint in Python code [5]**
  As the owner, I want model and endpoint configured in Python
  code, so that swapping Ollama for a remote endpoint is one
  change in one place.
  Acceptance: `genealogy_agent/llm/config.py` (`LLMConfig`:
  provider, base_url, model, temperature, max_tokens, timeout,
  retries); no other module imports an LLM SDK directly;
  API key from env/secrets only, never hard-coded or logged;
  local OpenAI-compatible endpoint + one remote OpenAI-compatible
  endpoint supported.
  Tasks: LLMClient protocol (`complete`, `complete_json`);
  Ollama/LM-Studio adapter; remote adapter; tests with mock.

- **GEN-091 — Versioned prompts [2]**
  As a researcher, I want prompts versioned, so that a finding
  can be traced to the prompt that produced it.
  Acceptance: prompts under `prompts/` (e.g.
  `extract_census_v1.txt`); every LLM call logs model +
  prompt version + tokens/latency (no PII/secrets).
  Tasks: prompt loader; logging; tests.

- **GEN-092 — Skills file (D7 hypothesis) [5]**
  As the agent, I want a skills file, so that procedures, tool
  descriptions, and research rules are loaded, not hard-coded.
  Acceptance: `skills/genealogy-research/SKILL.md` with:
  research loop, tool list, evidence rules, conflict rules,
  and stopping rules; the agent loads it at start; changing
  the skills file changes agent behaviour without code changes
  (test).
  Tasks: skills file; loader; tests.

- **GEN-093 — Tools the agent can call (D7) [8]**
  As the agent, I want Python tools, so that I can search, fetch,
  extract, score, propose, and check duplicates.
  Acceptance: tools `search_source`, `fetch_evidence`,
  `extract_fields`, `score_evidence`, `propose_claim`,
  `check_duplicate`, `get_person`, `get_evidence_state`;
  each tool has a schema, validates input/output with Pydantic,
  and logs its calls; a tool failure is logged, not guessed.
  Tasks: tool registry; each tool + tests (mock LLM/adapters).

- **GEN-094 — Structured-output pipeline implementation [8]**
  As a tester, I want a pipeline implementation, so that D7 can
  be compared fairly.
  Acceptance: fixed steps, LLM returns JSON at each step,
  code controls flow; invalid JSON → retry once → log failure,
  do not guess.
  Tasks: pipeline runner; JSON validation; tests.

- **GEN-095 — Tool-calling agent implementation [8]**
  As a tester, I want a tool-calling implementation, so that D7
  can be compared fairly.
  Acceptance: LLM decides next tool call in a loop, bounded
  (max tool calls per task, max wall-clock); every call is
  logged; the loop cannot write to the tree directly — it must
  go through `propose_claim`.
  Tasks: agent loop; tool-calling adapter; bounds; tests.

- **GEN-096 — Hybrid implementation [5]**
  As a tester, I want a hybrid implementation, so that D7 can
  be compared fairly.
  Acceptance: pipeline for extraction/scoring, tool-calling
  only for planning the next research step; same bounds and
  logging as GEN-094/095.
  Tasks: hybrid runner; tests.

- **GEN-097 — D7 test harness & decision [5]**
  As the owner, I want D7 decided from test results, so that
  the choice is evidence, not opinion.
  Acceptance: same fixture family + same tasks run through
  all three architectures; report compares correct facts,
  false merges, auditability, LLM calls/cost, failure modes;
  owner picks the winner (or config-selectable set) from the
  report; decision is recorded in SPEC §21 with date.
  Test design is `D7_TEST_PLAN.md` (§9 resolved 2026-12-07:
  3 repeats after a 1-repeat smoke run; D4 fixed to
  `priority`; no added task unless the owner adds one before
  the fixture freezes).
  Tasks: harness; fixture tasks; comparison report; decision log.

- **GEN-098 — LLM never invents facts (guardrail) [3]**
  As a researcher, I want the LLM never to be a source of fact.
  Acceptance: the LLM is never asked for a date/name without a
  source document in the prompt; any LLM output without a
  citation is rejected by the verifier; a test with a
  hallucinated date fails verification.
  Tasks: verifier guard; hallucination test.

### Epic E10 — Background execution (D8)
*Spec §12.*

- **GEN-100 — Shared runner (D8) [5]**
  As a developer, I want one runner for all execution modes,
  so that daemon, cron, and manual behave the same.
  Acceptance: `runner/` runs one sprint (pick tasks → work →
  report); all modes call the same runner; idempotency holds
  in all modes.
  Tasks: runner module; sprint logic; tests.

- **GEN-101 — Daemon mode [3]**
  As a user, I want a long-running daemon, so that research
  continues in the background.
  Acceptance: `genealogy daemon start|stop|status`; picks tasks,
  sleeps between sprints (config interval, default 6 h, max
  60 min/sprint, max 10 tasks/sprint, quiet hours 22:00–06:00);
  a crash restarts cleanly and resumes.
  Tasks: daemon process; start/stop/status; tests.

- **GEN-102 — Cron / scheduled run-once mode [3]**
  As a user, I want cron/systemd/Task Scheduler to trigger a
  batch, so that I do not need a daemon.
  Acceptance: `genealogy run-once [--task <id>]` does one batch
  and exits; documented cron/systemd examples in README.
  Tasks: run-once command; scheduler examples; tests.

- **GEN-103 — Manual run mode [2]**
  As a user, I want to trigger a batch manually, so that I can
  test or run on demand.
  Acceptance: manual run from CLI and from web UI; same runner,
  same report.
  Tasks: manual trigger; tests.

- **GEN-104 — Run reports [3]**
  As a user, I want a report after each run, so that I know what
  was checked, found, and proposed.
  Acceptance: per-run report (tasks attempted, findings,
  proposals, auto-adds, errors, next tasks) in Markdown, in
  `logs/runs/<id>/` and in the web UI.
  Tasks: report generator; tests.

### Epic E11 — Local web UI review queue (D9)
*Spec §13. Primary interface in v1.*

- **GEN-110 — Web UI skeleton (localhost-only) [5]**
  As a user, I want a local web UI, so that I can review
  proposals in a browser.
  Acceptance: FastAPI/Flask app, binds localhost only, no auth
  needed locally (documented), no public exposure; `genealogy
  webui` starts it.
  Tasks: web framework choice; app skeleton; localhost binding test.

- **GEN-111 — Review queue page [8]**
  As a researcher, I want a review queue page, so that I can
  scan proposals quickly.
  Acceptance: list shows person, proposed change (diff),
  evidence summary, confidence + score breakdown, conflicts,
  links to full evidence, distance from approved evidence (D10);
  filter by status / person / confidence.
  Tasks: queue page; filters; tests.

- **GEN-112 — Approve / reject / edit / defer / merge [5]**
  As a researcher, I want to approve, reject, edit, defer, or
  merge from the UI, so that I am the final authority.
  Acceptance: actions `approve`, `reject`, `approve_with_edit`,
  `merge_duplicate`, `keep_separate`, `defer`, each with a
  reason kept; rejected proposals are not re-proposed;
  every action is audit-logged.
  Tasks: action endpoints; UI controls; tests.

- **GEN-113 — Undo from the UI [3]**
  As a researcher, I want to undo an agent change, so that a
  mistake can be reversed.
  Acceptance: any agent change can be reverted from the audit
  log via the UI; revert is itself logged.
  Tasks: undo endpoint; UI button; tests.

- **GEN-114 — Tree & person view (read-only in v1) [5]**
  As a researcher, I want to see a person with their facts and
  sources, so that I can check context before approving.
  Acceptance: person page lists claims with status, source,
  confidence, and evidence links; no editing of facts directly
  in v1 (edits go through proposals).
  Tasks: person page; claim list; tests.

### Epic E12 — Reports, export & backup
*Spec §7.5, §14.*

- **GEN-120 — Family report (Markdown / PDF) [5]**
  As a user, I want a readable family report, so that I can
  share or print the tree.
  Acceptance: Markdown (and/or PDF) report: family, research
  log, source list; living-person filter applies.
  Tasks: report generator; tests.

- **GEN-121 — Backup [2]**
  As a user, I want a backup, so that I never lose the only
  copy of the tree.
  Acceptance: `genealogy backup` copies SQLite + `data/` to a
  timestamped folder; the agent never deletes the only copy.
  Tasks: backup command; tests.

- **GEN-122 — Status / queue / search CLI [3]**
  As a user, I want CLI status, queue, and search, so that I
  can check progress without the web UI.
  Acceptance: `genealogy status`, `genealogy queue`,
  `genealogy search "Name" --born … --place …`,
  `genealogy person <id>` work and are JSON-capable.
  Tasks: CLI commands; tests.

### Epic E13 — Privacy, security & compliance
*Spec §14. Cross-cutting — check in every sprint.*

- **GEN-130 — Secrets handling [2]**
  As a user, I want secrets never in code or logs.
  Acceptance: API keys / FamilySearch credentials in `.env`
  or OS keyring only; `grep` / CI check for secrets in repo;
  no secret values in logs.
  Tasks: secret scan; `.env.example`; tests.

- **GEN-131 — Privacy audit [3]**
  As a user, I want a privacy audit, so that living persons
  are not leaked.
  Acceptance: audit script checks exports, reports, and
  adapter queries for living-person data; audit passes before
  v1.0.
  Tasks: audit script; tests; audit report.

- **GEN-132 — Source terms & rate limits [2]**
  As a user, I want source terms respected, so that the agent
  is not blocked.
  Acceptance: no scraping of a site that forbids it; rate
  limits in §11 are enforced and tested.
  Tasks: terms checklist per adapter; tests.

### Epic E14 — Testing, fixtures & QA
*Spec §17. Cross-cutting.*

- **GEN-140 — Golden fixture family (4 generations) [5]**
  As a tester, I want a synthetic 4-generation fixture, so
  that the agent can be tested end-to-end without real data.
  Acceptance: ~30 people, known census/birth records, one
  planted distractor (same name, wrong county) that must
  *not* be merged; no real living-person data.
  Tasks: fixture GEDCOM + census records; distractor; tests.

- **GEN-141 — Unit & mock-adapter test suite [5]**
  As a developer, I want fast unit tests, so that changes do
  not break scoring, dates, or duplicates.
  Acceptance: unit tests for date/place normalisation,
  name variants, scoring, duplicate detection, GEDCOM
  round-trip; mock-adapter + fake-LLM tests for the worker
  (no network, no real LLM).
  Tasks: test suite; CI (local) `pytest`, `ruff`, `mypy`.

- **GEN-142 — End-to-end test on the fixture [5]**
  As a tester, I want an end-to-end run on the fixture.
  Acceptance: seed → research → propose → review → approve
  → export, with mocked sources, passes; scores are auditable.
  Tasks: E2E test; test report.

- **GEN-143 — D7 / D4 / D5 / D6 switch tests [3]**
  As a tester, I want config switches tested, so that a
  config change actually changes behaviour.
  Acceptance: for each config-selectable choice, a test
  flips the config and asserts a different outcome.
  Tasks: switch tests for D4, D5, D6, D8.

### Epic E15 — Docs & release v1.0
*Spec §19.*

- **GEN-150 — README & first-run guide [3]**
  As a new user, I want a README that gets me running.
  Acceptance: install, seed (starting person), configure
  model in code, run the daemon/cron/manual, review in the
  web UI, back up, export — all documented and tested on a
  fresh clone.
  Tasks: README; fresh-clone test.

- **GEN-151 — Source guide & research-log template [2]**
  As a researcher, I want a source guide, so that I know
  what each adapter can and cannot do.
  Acceptance: `docs/SOURCE_GUIDE.md`,
  `docs/RESEARCH_LOG_TEMPLATE.md`.
  Tasks: docs; review.

- **GEN-152 — v1.0 release checklist [3]**
  As the owner, I want a v1.0 checklist, so that release is
  a decision, not an accident.
  Acceptance: SPEC §19 acceptance criteria all pass on a
  real (owner-seeded) tree; no secrets; README complete;
  spec updated to v1.0.
  Tasks: checklist run; release notes; tag v1.0.

---

## Sprint plan (proposed — owner picks the sprint to start)

Sprints are 1–2 weeks. Do not start a sprint until the owner asks
for it by name. Points are the story points above.

### Sprint 0 — Setup & skeleton
*Goal: a clone-able repo that runs `genealogy status`.*
Stories: GEN-001 (3), GEN-002 (3), GEN-003 (2), GEN-004 (3),
GEN-090 (5) — LLM client stub with a mock, model in code.
Total: 16 points.
Done when: fresh clone → `genealogy status` runs, LLM call works
against the configured endpoint, no tree yet. (SPEC P0)

### Sprint 1 — Core store: fact-centric + hybrid sync
*Goal: claims, provenance, and SQLite/files sync work.*
Stories: GEN-010 (3), GEN-011 (8), GEN-012 (5), GEN-013 (5),
GEN-014 (5), GEN-015 (8), GEN-016 (3).
Total: 37 points — split into Sprint 1a (GEN-010/011/012) and
Sprint 1b (GEN-013/014/015/016) if needed.
Done when: conflicting claims coexist, files sync, privacy filter
works. (SPEC P1, part 1)

### Sprint 2 — Seed & GEDCOM
*Goal: seed from known family + Ancestry GEDCOM, export round-trips.*
Stories: GEN-020 (3), GEN-021 (8), GEN-022 (3), GEN-023 (5),
GEN-024 (5), GEN-140 (5) — golden fixture, started here.
Total: 29 points.
Done when: a GEDCOM imports, exports, and re-imports with no
loss; seed flow works. (SPEC P1, part 2)

### Sprint 3 — Evidence, citations & web UI review
*Goal: a human can review a proposal in the local web UI.*
Stories: GEN-030 (3), GEN-031 (3), GEN-032 (5), GEN-110 (5),
GEN-111 (8), GEN-112 (5), GEN-113 (3), GEN-114 (5).
Total: 37 points — split 3a (evidence) / 3b (web UI) if needed.
Done when: add a document, cite a fact, approve/reject it in
the web UI. (SPEC P2)

### Sprint 4 — Research loop: planner, scoring, duplicates
*Goal: the agent researches the fixture end-to-end, auditable.*
Stories: GEN-040 (5), GEN-041 (5), GEN-042 (3), GEN-043 (5),
GEN-044 (5), GEN-045 (5), GEN-046 (2), GEN-047 (8), GEN-048 (5),
GEN-049 (3), GEN-050 (2), GEN-060 (5), GEN-061 (5), GEN-062 (3),
GEN-063 (2), GEN-070 (8), GEN-071 (5), GEN-072 (3), GEN-073 (5).
Total: 89 points — this is *not* one sprint. Split into:
4a Planner + decay (GEN-040–050, 48 pts),
4b Scoring (GEN-060–063, 15 pts),
4c Duplicates (GEN-070–073, 21 pts).
Done when: golden-fixture family is researched end-to-end with
mocked sources; scores, decay, and duplicate decisions are
auditable. (SPEC P3)

### Sprint 5 — Real source adapters
*Goal: real searches return real evidence, cached, cited.*
Stories: GEN-080 (3), GEN-081 (3), GEN-082 (8), GEN-083 (5),
GEN-084 (2), GEN-130 (2), GEN-132 (2).
Total: 25 points. *Blocked on: FamilySearch account (SPEC §20 Q3).*
Done when: real searches work, rate limits respected. (SPEC P4)

### Sprint 6 — Execution modes, reports & backup
*Goal: daemon, cron, and manual all work from one runner.*
Stories: GEN-100 (5), GEN-101 (3), GEN-102 (3), GEN-103 (2),
GEN-104 (3), GEN-120 (5), GEN-121 (2), GEN-122 (3).
Total: 26 points.
Done when: agent runs unattended for a week, report per sprint,
no duplicates, backup works. (SPEC P5)

### Sprint 7 — D7 experiment: LLM architecture
*Goal: D7 decided from test results, not on paper.*
Stories: GEN-092 (5), GEN-093 (8), GEN-094 (8), GEN-095 (8),
GEN-096 (5), GEN-097 (5), GEN-098 (3), GEN-141 (5), GEN-142 (5),
GEN-143 (3).
Total: 55 points — split 7a (skills + tools + pipeline) /
7b (tool-calling + hybrid + harness).
Done when: same fixture/tasks run through all three
architectures, comparison report delivered, owner picks the
winner. (SPEC P6)

### Sprint 8 — Hardening & v1.0 release
*Goal: G1–G7 pass on a real owner-seeded tree.*
Stories: GEN-131 (3), GEN-150 (3), GEN-151 (2), GEN-152 (3),
plus any hardening from Sprint Reviews (undo, conflict UI,
privacy audit).
Total: 11 points + hardening backlog.
Done when: SPEC §19 acceptance criteria pass, spec is v1.0,
release is tagged. (SPEC P7)

**Backlog total (counted stories): ~285 points, excluding
hardening found during sprints. That is a planning total, not
a schedule — re-estimate at each Sprint Review.**

---

## Open sub-decisions (do not block Sprint 0)

- D1 sync: exact file-write timing (after every approve vs
  export/backup only) — decide in Sprint 1, GEN-015.
- D2 claim schema: exact fields for uncertain dates / name
  variants, preferred-fact rule — decide in Sprint 1, GEN-011/012.
- D3: what *not* to store (raw LLM output as fact — no;
  living-person data in exports — no) — confirm in Sprint 1.
- D4 default strategy (`bfs | priority | dfs`) — decide in
  Sprint 4, GEN-046.
- D5/D6 both-mode exact combination — decide in Sprint 4,
  GEN-062/072.
- D7: architecture — decided by testing in Sprint 7, GEN-097.
- D10 decay rate / formula — decide in Sprint 4, GEN-047
  (default in spec: `0.85 ^ distance`, limit 3 steps).
- Q1–Q8 in SPEC §20: seed (A+B, owner), model/endpoint (owner,
  at build start), FamilySearch account, geography/period,
  autonomy (auto-add OFF by default), host machine, budget.
  Geography/period and FamilySearch account block Sprint 5 only.

## Risks (from SPEC §20, mapped to backlog)

- Hallucinated ancestor → mitigated by GEN-098, GEN-060/061,
  GEN-030, and review (GEN-111/112).
- Bad merge of same-name people → mitigated by GEN-070–073.
- Source rate limit / block → mitigated by GEN-049, GEN-084.
- Scope creep (DNA, contacting relatives, public trees) →
  out of scope in SPEC §3.2; do not add stories for it in v1.
- D7 decision by opinion instead of testing → mitigated by
  GEN-097 harness; do not lock D7 before Sprint 7.

---

*End of Scrum TODO v1.0 (2026-12-07). Companion: `SPEC.md` v0.2.
Next step: owner asks for a specific sprint / story to start.*

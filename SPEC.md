# Genealogy AI Agent — Detailed Specification Sheet

**Project:** Autonomous Genealogy Researcher & Family Tree Builder
**Version:** v1.0 draft — Sprint 8 hardening; final v1.0 acceptance pending owner validation on a real seeded tree (see §19)
**Date:** 2026-12-08
**Changelog v1.0 draft (Sprint 8, 2026-12-08):** default LLM architecture is `hybrid` (owner chose it directly, not from harness evidence); privacy audit (GEN-131); GEDCOM import warnings aggregated with metadata counted and more tags supported; README first-run guide + `docs/SOURCE_GUIDE.md` + `docs/RESEARCH_LOG_TEMPLATE.md`; §19 checklist run — criteria verifiable without a real tree/model pass, real-tree criteria explicitly pending owner validation. No git tag (snapshot push cannot tag).
**Changelog v0.3 (GEN-162):** §15 config example synced with the built config; §16 layout replaced with the built flat layout; §20 answered questions marked answered; GEN-046 (planner default), GEN-062 (scoring both-mode), and GEN-072 (duplicate modes) recorded in §21, along with the Sprint 4d hardening decisions (GEN-153–160). No code was changed to match the old spec — the spec was corrected to match the built, verified code.
**Changelog v0.2:** D1–D10 decided (see §21). G1 is now exactly 4 generations, all lines equally. Review is a local web UI, not CLI-first. Research, duplicate detection, scoring, and execution are all pluggable and config-selectable. D7 (LLM architecture) is test-first, not decided. D10 evidence-distance gradual decay added.
**Owner:** FigureItOut
**Status:** Sprints 0–9 built and verified (see `PROGRESS.md`). Remaining for v1.0: owner validation on a real seeded tree with their configured model (§19 pending items), incl. the unattended-week soak. Daemon service management is Linux/systemd-only (owner decision 2026-12-13).
**Workflow (owner instruction, superseded 2026-12-07/08):** Build one sprint at a time in the workspace, verify it, deliver the whole project as a zip for owner validation, and push the sprint to GitHub. (The original "do not start coding until asked" instruction was superseded by the owner's build instruction.)
**Distribution:** Clone-able from a GitHub-type repo. A new user clones the repo, sets their starting person, then runs the agent. No owner-specific family data, paths, or credentials in the repo.
**Priority (owner answer 2026-12-07):** For the owner's family first, reusable later. Build for the owner's use first; keep it generic/clone-able, but do not over-engineer for strangers yet.
**First win (owner answer 2026-12-07):** Build a verified tree back a few generations — 4 generations, to great-great-grandparents (up to 30 direct ancestors from the starting person, plus spouses), all lines equally. Seed: owner knows their parents and grandparents, and has an existing tree built on Ancestry.com (import path is Ancestry GEDCOM export — Ancestry has no official API for direct sync). How sourced/verified that Ancestry tree already is still to be decided.
**Language / runtime:** Python, run locally
**AI:** Model selection and endpoint configured in Python code (see §9)

---

## 1. Purpose

Build a local-first, autonomous AI agent that continuously researches a
user's family history in the background, builds and verifies a family
tree, and surfaces only well-evidenced findings for human review.

It is *not* a general-purpose assistant. It does one job, slowly and
carefully: hypothesize → search → extract evidence → verify →
update the tree or log a conflict → pick the next gap.

Success is not "many people added." Success is "every person and fact
in the tree can be traced to a cited source, with a confidence score,
and nothing uncertain was silently merged."

---

## 2. Design Principles

1. **Local-first.** All tree data, evidence files, logs, and config
   live on the user's machine by default. No cloud upload, no
   publishing, no telemetry unless the user explicitly enables a
   specific source that requires it.
2. **Evidence before assertion.** No fact enters the tree without a
   source citation. An LLM inference is a hypothesis, never evidence.
3. **Human is the final authority.** The agent proposes; the user
   approves, rejects, or corrects. Autonomy is bounded by confidence
   thresholds the user can change.
4. **Reproducible research.** Every research step is logged: what was
   searched, where, when, what was found, what was rejected and why.
   A finding can be re-run and re-checked.
5. **Conservative merging.** When in doubt, do not merge. Create a
   lead, a conflict, or a duplicate-candidate instead.
6. **Living people are the owner's to operate on.** Owner
   decision 2026-12-13: `privacy.include_living` defaults to true
   (no redaction/blocking anywhere). Setting it false restores
   privacy-by-default: living persons private, excluded from
   exports/reports, never sent to an external service or LLM.
7. **Small, testable, resumable.** Work is done in small idempotent
   jobs. A crash, reboot, or killed run must not corrupt the tree
   or lose work. The agent can resume where it stopped.
8. **Config over code for behaviour, code over config for the model.**
   Research scope, thresholds, schedules, and sources are config.
   Model + endpoint are configured *in Python code* (see §9), so
   swapping a local Ollama model for an OpenAI-compatible endpoint
   is a code change in one place, not a hidden env hack.
9. **Clone-able, not bespoke.** The repo must work for a stranger
   on first clone: no hard-coded family, no hard-coded paths,
   no secrets, a documented first run (`clone → configure model
   in code → set starting person → run`), and sample / synthetic
   data only in tests and examples.

---

## 3. Scope

### 3.1 In scope — v1

- One root tree, seeded by the user (see §6.1).
- Persons, families, and vital events: birth, baptism, marriage,
  divorce, death, burial, residence, immigration, military service,
  occupation (where sourced).
- GEDCOM 7 import and export.
- Local document/photo import: user-supplied scans, PDFs, images,
  transcriptions, and notes.
- FamilySearch as the first online source adapter (official API,
  user credentials, read-first).
- Other public, no-login sources in v1 where feasible without
  scraping: e.g. US Census via FamilySearch, Chronicling America,
  Find a Grave (read-only, rate-limited — see §12).
- Research queue, hypothesis generation, evidence extraction,
  confidence scoring, conflict detection.
- Background daemon / scheduled runs + a daily/weekly research
  report.
- Local web UI review queue (primary interface in v1, D9) +
  a CLI for status / import / export / manual runs. No public
  web UI in v1 — the web UI is localhost-only.
- Full audit log and research log per person / per fact.

### 3.2 Out of scope — v1 (deferred)

- Ancestry / MyHeritage / Findmypast automated login or scraping.
  These may be added later as *user-export importers* (user exports
  a GEDCOM / CSV from those services and the agent imports it).
- DNA analysis, triangulation, or ethnicity inference.
- Contacting living relatives, messaging, or social-media research.
- Auto-publishing to any public tree.
- Automatic merging of other users' trees.
- OCR as a core dependency (may be an optional local tool later).
- A hosted / multi-user web app.

### 3.3 Future — v2+ (not to be built now)

- Additional source adapters (archives, newspapers, military,
  immigration, parish registers by country).
- DNA hint ingestion (with explicit consent, local only).
- Narrative family-history report generation (book-style chapters).
- Local web UI for tree visualisation (review queue is v1; full
  tree visualisation is v2).
- Place standardisation / historical gazetteer.
- Photo face / document clustering (local only).

---

## 4. Goals & Success Criteria

These are the goals the spec must fulfil. They will become tracked
goals / milestones during the build.

| # | Goal | Measurable success criterion |
|---|------|------------------------------|
| G1 | Verified core tree — 4 generations, all lines | A seeded tree can be built to exactly 4 generations (to great-great-grandparents, up to 30 direct ancestors + spouses), all lines equally, with every vital fact cited, or explicitly marked unsourced / unknown |
| G2 | Evidence discipline | 100% of tree facts added by the agent carry ≥1 source citation + confidence score; 0 facts added from LLM memory alone |
| G3 | Autonomous background research | Agent runs unattended on a schedule, picks the next task from a prioritised queue, and produces a readable run report each run |
| G4 | Safe autonomy | No auto-merge above the user-set confidence threshold; all medium/low-confidence findings go to a review queue; user can undo any agent change |
| G5 | Portability | Tree exports cleanly to GEDCOM 7 and re-imports without loss of persons, families, events, or citations |
| G6 | Local & private | Default run uses only local data + user-approved sources; living-person handling follows `privacy.include_living` (default true, owner decision 2026-12-13); no secrets in code or logs |
| G7 | Reproducibility | Any agent finding can be traced to a research log entry: query, source, date, raw evidence, extraction, score |

---

## 5. Users & Actors

- **FigureItOut (owner / researcher):** seeds the tree, sets scope
  and thresholds, reviews the queue, approves/rejects findings,
  supplies documents, decides on source accounts.
- **The Agent (autonomous worker):** runs scheduled research jobs,
  proposes changes, never contacts people, never publishes.
- **Sources (external systems):** FamilySearch, public archives,
  local files. All are read-first; writes to external systems are
  out of scope in v1.

---

## 6. System Overview

```
                    ┌─────────────────────┐
                    │  CLI / Review Queue │
                    │  (human in the loop)│
                    └─────────┬───────────┘
                              │
┌──────────────┐    ┌─────────┴───────────┐    ┌──────────────┐
│  Seed /      │    │   Research Engine   │    │  Tree Store  │
│  Import      ├────►  Planner → Worker  ├────►  SQLite +    │
│  GEDCOM,     │    │   Hypothesis →      │    │  GEDCOM      │
│  docs, photos│    │   Search → Extract  │    │  export      │
└──────────────┘    │   → Score → Propose │    └──────┬───────┘
                    └─────────┬───────────┘           │
                              │                       │
                    ┌─────────┴───────────┐    ┌──────┴───────┐
                    │  Source Adapters    │    │ Evidence Vault│
                    │  FamilySearch,      │    │ files, images,│
                    │  local files,       │    │ citations,    │
                    │  public archives    │    │ research log  │
                    └─────────────────────┘    └──────────────┘
                              │
                    ┌─────────┴───────────┐
                    │  LLM Layer (§9)     │
                    │  model + endpoint   │
                    │  configured in code │
                    └─────────────────────┘
```

### 6.1 Seeding (the starting point)

The agent cannot start from nothing. For the owner, the seed is
both:

- **A.** User-supplied facts — the owner knows their parents and
grandparents (names, dates/places where known).
- **B.** GEDCOM import — an existing tree built on Ancestry.com,
  imported via an Ancestry GEDCOM export. Ancestry has no official
  API for direct sync, so GEDCOM export is the import path.

For a clone-able repo, the seed is generic: a new user sets their
starting person (method A and/or B above) and then runs the agent.
A brick-wall ancestor (method C) is a later mode, not the v1 seed.

The seed is stored as `seed.json` + an initial research log entry.
The agent must never invent seed facts. Imported Ancestry facts
are stored as claims with their Ancestry source, at the same
confidence as any other imported claim — they are not treated as
verified until they pass the same evidence check (how sourced
that Ancestry tree already is, is still open).

### 6.2 The research loop (one job = one gap)

1. Planner picks the highest-priority open task (see §10).
2. Worker forms 1–3 testable hypotheses for that task.
3. Worker searches the enabled adapters for each hypothesis,
   with name/date/place variants.
4. Worker extracts candidate evidence (transcription + fields).
5. Verifier scores each candidate, checks for conflicts with
   existing tree facts, and checks for duplicate persons.
6. Outcome is exactly one of:
   - **Auto-add** — score ≥ auto threshold AND no conflict.
   - **Propose** — score in review band, or a conflict exists.
   - **Lead** — interesting but below review band; keep as a lead.
   - **Disproven** — evidence contradicts the hypothesis; log it
     so it is not re-searched blindly.
   - **No result** — log the search (negative search is evidence
     of effort, and prevents repeat work).
7. Tree / queue / log are updated atomically. Next task is picked.

---

## 7. Functional Requirements

### 7.1 Tree & people — FR-TREE

- FR-T1: Create / read / update / delete persons, families, events.
- FR-T2: Every person has a stable local UUID, separate from any
  external ID (e.g. FamilySearch ID is an external identifier,
  not the primary key).
- FR-T3: Every fact (name, event date/place, relationship) has:
  `value, date/place as stated, normalised date/place, source(s),
  confidence, added_by, added_at, status`.
- FR-T4: Support name variants, aka / alternate names, and
  uncertain dates (`abt`, `bef`, `aft`, date ranges).
- FR-T5: Support duplicate-candidate detection: same / similar
  name + overlapping dates/places + same relatives = candidate,
  never auto-merged below the merge threshold.
- FR-T6: Living / deceased / unknown status. A person with no
  death date and born <110 years ago is *possibly living*; whether
  that restricts anything is governed by `privacy.include_living`
  (default true = no restriction; false = private).
- FR-T7: Undo: any agent change can be reverted from the audit log.

### 7.2 Evidence & citations — FR-EVID

- FR-E1: Every source is a first-class record: title, type,
  repository, URL / file path, accessed date, author / publisher
  where known.
- FR-E2: Every citation links fact → source → specific evidence
  (page, image, line, transcription).
- FR-E3: Evidence files are stored under `data/evidence/` with a
  content hash; the original file is never modified.
- FR-E4: Transcriptions are stored verbatim + a normalised
  extraction. The LLM extraction is labelled as extraction, not
  as the source itself.
- FR-E5: Follow the Genealogical Proof Standard in spirit:
  reasonably exhaustive search, complete citations, analysis /
  correlation, resolution of conflicts, written conclusion in
  the research log.

### 7.3 Research — FR-RES

- FR-R1: A prioritised task queue with types: `missing_event`,
  `unsourced_fact`, `brick_wall`, `conflict`, `duplicate_review`,
  `place_standardise`, `source_check`.
- FR-R2: Hypotheses are explicit, testable, and logged before
  searching.
- FR-R3: Name-variant generation: spelling variants, initials,
  married / maiden names, phonetic variants — logged, not silent.
- FR-R4: Search results are cached (query + adapter + date) to
  avoid re-querying the same thing and to respect rate limits.
- FR-R5: Negative searches are logged with the exact query and
  date range searched.
- FR-R6: The agent must not search the same hypothesis more than
  `N` times without new information (configurable, default 3),
  then it parks the task with a "next try when…" note.

### 7.4 Review — FR-REV

- FR-V1: A review queue listing proposals with: person, proposed
  change, evidence summary, confidence, conflicts, and links to
  full evidence.
- FR-V2: User actions: `approve`, `reject`, `approve_with_edit`,
  `merge_duplicate`, `keep_separate`, `defer`.
- FR-V3: Rejected proposals are kept (with reason) so the agent
  does not re-propose the same thing.
- FR-V4: A run report after each background run: tasks attempted,
  findings, proposals, auto-adds, errors, next tasks.

### 7.5 Import / export — FR-IO

- FR-I1: Import GEDCOM 7 (and GEDCOM 5.5.1 best-effort, with a
  warning log for lossy fields).
- FR-I2: Export GEDCOM 7, with citations, notes, and privacy
  filtering for living persons.
- FR-I3: Import local files: `.ged`, `.csv` (user-provided
  transcriptions), `.pdf`, images (`.jpg/.png/.tiff`), `.txt/.md`
  notes. Each import is logged and reversible.
- FR-I4: Export a human-readable report: Markdown and/or PDF
  (family report, research log, source list).

---

## 8. Data Model (v1) — D1, D2, D3 decided

**D1 — Hybrid source of truth:** SQLite AND files. SQLite is the
working / query store (single file, local, backup-friendly).
Files (GEDCOM 7 / JSON) are the portable canonical form
(human-readable, git-friendly, clone-able). Sync rule (open
sub-decision): SQLite is authoritative during a run; files are
written after every approved change *and* on export/backup.
When they diverge, the file with the newer approved-change
timestamp wins, and the divergence is logged — never silently
overwritten.

**D2 — Fact-centric:** every fact is a claim row, not a field on
a person row. A person row holds identity only. Conflicting
facts coexist as separate claims, each with source, confidence,
and status (`proposed / approved / rejected / preferred`).

**D3 — Full provenance:** store the tree, evidence files and
transcriptions, *and* hypotheses, scores, search log, proposals,
and audit trail.

Use SQLAlchemy + Pydantic models in code; the DB schema is derived
from the models, not hand-written SQL in business logic.

Core tables (names are indicative; exact schema is a build decision,
but these entities must exist):

- `persons` — id (UUID), given_names, surname, birth_surname,
  sex, status (living/deceased/unknown), privacy_flag, notes,
  created_at, updated_at. Identity only — no birth/death dates here.
- `families` — id, husband_id, wife_id, marriage event link,
  type (married / partners / unknown).
- `person_family` — person_id, family_id, role (child / spouse).
- `claims` — id, subject_id (person/family/event), claim_type
  (name / birth / marriage / death / residence / relationship…),
  value_raw, value_norm, date_raw, date_norm, date_qualifier
  (`exact / abt / bef / aft / range`), place_raw, place_norm,
  status (`proposed / approved / rejected / preferred`),
  confidence, created_at. **This is the fact-centric core (D2).**
- `events` — id, person_id, type, date_raw, date_norm (ISO / range),
  place_raw, place_norm, notes. (Events are the subject of claims;
  a claim may also point directly at a person or family.)
- `sources` — id, title, type, repository, url_or_path,
  accessed_at, external_id.
- `citations` — id, fact_id (person/event/family + field),
  source_id, evidence_id, quote / transcription excerpt, page.
- `evidence` — id, source_id, file_path, sha256, mime, extracted_text.
- `research_tasks` — id, type, person_id, priority, status
  (open / in_progress / done / parked / blocked), created_at,
  due_note, attempts.
- `hypotheses` — id, task_id, statement, status
  (open / supported / contradicted / inconclusive).
- `findings` — id, hypothesis_id, evidence_id, confidence,
  outcome (auto_add / propose / lead / disproven / no_result),
  summary, created_at.
- `proposals` — id, finding_id, change_json (exact diff),
  status (pending / approved / rejected / deferred), reviewed_by,
  reviewed_at, review_note.
- `audit_log` — id, actor (agent / user / import), action,
  entity, before_json, after_json, timestamp, run_id.
- `runs` — id, started_at, ended_at, tasks_attempted,
  findings_count, errors, report_path.

Confidence is a 0–100 integer + a band:

| Band | Range | Meaning / action |
|------|-------|------------------|
| High | 85–100 | Strong, triangulated — eligible for auto-add (if enabled) |
| Medium | 60–84 | Plausible — goes to review queue |
| Low | 40–59 | Lead only — do not propose as a fact |
| Very low | 0–39 | Discard / log only |

Default thresholds (configurable): auto-add ≥85, propose ≥60.
Auto-add is OFF by default in the first build; it is enabled only
after the user has reviewed at least one batch of proposals and
explicitly turns it on.

Conflict rule: any direct contradiction with an existing sourced
fact (e.g. two different birth years from primary sources) forces
the finding to **Propose**, regardless of score, with both sources
shown side by side.

---

## 9. AI / LLM Layer — Model & Endpoint Configured in Python Code

This is a hard requirement from the owner: **the model and the
endpoint are configured in Python code, not hidden in env vars or
a UI.**

### 9.1 Design

- One module owns all LLM access: `genealogy_agent/llm/client.py`
  (or equivalent). No other module imports an LLM SDK directly.
- A single config object in code, e.g. `LLMConfig` in
  `genealogy_agent/llm/config.py`, holds:
  - `provider` — e.g. `"ollama"`, `"lm_studio"`,
    `"openai_compatible"`, `"anthropic"`, `"openai"`.
  - `base_url` — e.g. `http://localhost:11434/v1`
  - `model` — e.g. `"llama3.1:8b"`, `"qwen2.5:14b"`, or a remote
    model name.
  - `api_key` — read from environment / a local secrets file at
    runtime, never hard-coded, never logged. Local providers use
    a dummy / empty key.
  - `temperature`, `max_tokens`, `timeout_seconds`,
    `max_retries`.
  - `structured_output` — whether the provider supports JSON
    mode / tool calling; the code must degrade gracefully if not.
- The owner edits `LLMConfig` (or a clearly-marked
  `llm_settings.py`) to change model / endpoint. Changing the
  model must not require changing research logic.
- Support at minimum: a local OpenAI-compatible endpoint
  (Ollama / LM Studio / llama.cpp server) and one remote
  OpenAI-compatible endpoint. Other providers are adapters on
  the same interface.

### 9.2 LLM architecture — D7: ALL THREE, CONFIG-SELECTABLE

Decided 2026-12-08 (supersedes test-first; see §21 D7): the
tool-calling agent, the structured-output pipeline, and the
hybrid are **all implemented behind one shared interface** and
selected at runtime via `llm.architecture` — the same pattern as
D4/D5/D6. The experiment (`D7_TEST_PLAN.md`, Sprint 7b) picks
the **default** and documents trade-offs; it does not eliminate
the others. Architecture quality is model-dependent, so the
choice follows the configured model.

As built in Sprint 7a:

- `skills/genealogy-research/SKILL.md` — versioned skills file
  (research loop, tool descriptions, evidence/conflict/stopping
  rules), loaded as the system prompt (GEN-092). Changing the
  file changes behaviour without code changes.
- `genealogy_agent/tools/` — the eight shared tools
  (`search_source`, `fetch_evidence`, `extract_fields`,
  `score_evidence`, `propose_claim`, `check_duplicate`,
  `get_person`, `get_evidence_state`) with Pydantic schemas and
  guardrails in the shared layer: living-person block (when
  `privacy.include_living` is false), per-task
  budgets, propose-only writes, audit logging of every call
  (GEN-093). No architecture may bypass them.
- `genealogy_agent/architectures/` — the seam
  (`ResearchArchitecture.run_task(task, context)` → the legacy
  result dict), the skills loader, the GEN-098 verifier, and
  the structured pipeline (GEN-094: fixed steps, JSON per step,
  invalid → retry once → log failure, never guess).
- `llm.architecture: hybrid` is the shipped default (owner
  chose it directly 2026-12-08, Sprint 8 — not from harness
  evidence). `llm.architecture: test` is the pre-D7 legacy
  worker, unchanged — it is not the harness — retained as a
  fourth selectable option.

As built in Sprint 7b:

- `tool-calling` (GEN-095): the LLM decides each tool call in
  a bounded loop (skills file as system prompt; every planning
  turn consumes LLM budget; malformed/unknown/invalid calls
  are reported back to the model; repeated identical calls
  and the tool-call cap stop the loop and park the task).
- `hybrid` (GEN-096): tool-calling only for planning
  (inspect/search/duplicate-check); extraction, scoring, and
  proposing are the pipeline's fixed steps. No silent fallback
  if the planner never searches (recorded failure mode);
  with no LLM configured it records pipeline typed leads.
- `genealogy d7-harness` (GEN-097): T1–T8 on the golden
  fixture, mock adapters, fresh seed per task run, D4
  `priority`, randomised architecture order, 1-repeat smoke
  (unscored) + 3 scored repeats, mechanical scoring, Markdown
  report + JSON sidecar applying the §21 decision rule. The
  harness never changes the default; `--apply-default` is an
  explicit opt-in after a real-model run and is refused for
  `--fake` smoke runs. **Default not yet chosen** — pending
  the owner's run against their configured model.
- D7 architectures are propose-only: they never auto-add or
  auto-merge, even when `research.auto_add_enabled` is on.

### 9.3 LLM interface (to be implemented)

```python
class LLMClient(Protocol):
    def complete(self, prompt: str, *, system: str | None = None,
                 json_mode: bool = False) -> str: ...
    def complete_json(self, prompt: str, *, system: str | None = None,
                      schema: dict | None = None) -> dict: ...
```

- All prompts are versioned. As built (GEN-091 via GEN-160),
  the two judge prompts are versioned constants in code
  (`DUPLICATE_JUDGE_PROMPT_VERSION`, `WORKER_JUDGE_PROMPT_VERSION`,
  both `v1`) with Pydantic-validated responses; prompt version +
  model are recorded with each judged finding. A `prompts/` file
  loader remains an option for the D7 skills-file architecture
  (Sprint 7), not a traceability gap.
- The LLM is used for: hypothesis drafting, name-variant
  generation, evidence extraction (fields from a transcription),
  conflict summarisation, and report drafting.
- The LLM is **never** used as a source of fact. It must not be
  asked "when was X born?" without a source document in the
  prompt. If it hallucinates a date, the verifier must reject
  it for lack of a citation.
- Structured output is preferred: extraction returns JSON
  validated by Pydantic. Invalid JSON → retry once → then log
  a failure, do not guess.
- Every LLM call is logged (model, prompt version, tokens if
  available, latency, cost if remote) in the run log — without
  logging PII / secrets.

### 9.4 Model choice guidance (not a lock-in)

- Local small/medium models are fine for extraction and
  summarisation; a larger model helps for conflict analysis
  and hypothesis generation.
- The code must work with a modest local model first. If a task
  needs a stronger model, that task should be flagged, not
  silently downgraded.
- No model name is assumed in the spec beyond the config example.
  The owner picks the model.

---

## 10. Research Engine

### 10.1 Planner — priority, traversal, and evidence-distance decay

**D4 — Traversal: implement all three, config-selectable.**
Breadth-first, priority queue, and depth-first are pluggable
strategies behind one planner interface:
`research.strategy: bfs | priority | dfs` in `config.yaml`.
Default decided (GEN-046, Sprint 4a): `priority`.

**D10 — Evidence-distance gradual decay (decided).** The planner
must be aware of the evidence state behind every hypothesis.
Priority is lowered based on the number of tree steps away the
closest user-approved evidence is, to limit time on a
false-positive line. Decay is gradual — priority drops each step
away, it does not hit a hard wall. Distance is tree steps
(person/family edges) from the hypothesis person to the nearest
person/fact with user-approved evidence. Config:
`research.max_steps_from_approved_evidence` (step limit) and
`research.evidence_decay_per_step` (decay rate, e.g. 0.85).
Example: `priority = base_priority * (decay ^ distance)`.
A hypothesis with no approved evidence within the limit is
parked, not deleted, and is re-checked if you approve something
closer to it.

Priority (highest first, configurable weights, before decay):

1. Conflicts (they block correctness). Duplicate candidates are
   score-scaled since GEN-155: planner base priority is
   `duplicates.task_priority_base + duplicates.task_priority_per_point
   * fuzzy_score` (defaults 10 + 0.6·score), so a queue of
   sibling/spouse pairs cannot starve missing-event research,
   while a merge-threshold pair still plans early.
2. Brick walls the user flagged.
3. Missing vital events for the closest generations (parents /
   grandparents first, then outward).
4. Unsourced facts already in the tree.
5. Leads / follow-ups from previous findings.
6. Place / name standardisation.

The planner must explain *why* it picked a task, in one line in
the log, including its distance from approved evidence and its
decayed priority.

### 10.2 Worker — one task, bounded

- A worker run is bounded: max searches per task (default 5),
  max LLM calls per task (default 10), max wall-clock per task
  (default 10 minutes). Exceeding a bound parks the task, it does
  not hang the daemon.
- All external calls go through a rate limiter + cache.
  Default: no more than 1 request / 2 seconds per adapter,
  with exponential back-off on 429 / 5xx.
- The worker writes its findings incrementally; a crash mid-task
  leaves a partial log, not a half-merged tree.

### 10.3 Scoring — how confidence is earned (D6: both, config-selectable)

**D6 — Implement BOTH weighted rules AND Bayesian update,
config-selectable** (`scoring.method: weighted | bayesian | both`).
LLM-assigned scoring is not the driver.

Score is *not* just "the LLM feels confident." It is computed
from checkable factors, then the LLM may add a short justification:

- Source type: primary / original (+), derivative, authored.
- Independence: 2+ independent sources agreeing (+).
- Directness: record names the person + event directly (+).
- Consistency: dates/places/names agree within tolerance (+);
  a direct contradiction (−, and forces review).
- Informant / record quality where known.
- Corroboration: same relatives / same place / same household.

The exact weights are config, but the *factors and the score
breakdown* must be stored with every finding, so the user can
audit why something scored 82 and not 64.

Both-mode combination (GEN-062, decided Sprint 4b): the weighted
score is the auditable base; the Bayesian posterior is the
corroboration update. The final score is the weighted score,
unless the Bayesian score is lower by more than
`scoring.both_mode_divergence` (default 20) — then it caps the
result, recorded as `bayesian_cap` in the breakdown. Bayesian
never silently inflates the weighted base. Bands: high ≥85,
medium ≥60, lead ≥40, discard <40 (thresholds are config).

---

## 10.4 Duplicate detection (D5: both, config-selectable)

**D5 — Implement BOTH fuzzy scoring AND LLM judge,
config-selectable** (`duplicates.method: fuzzy | llm | both`).
In both-mode, fuzzy scoring is the candidate filter (blocking +
similarity on name, dates, places, relatives) and the LLM judge
reviews candidate pairs. Every pair keeps its score breakdown +
LLM justification. Merge thresholds are config values.

Mode semantics (GEN-072, decided Sprint 4c): `fuzzy` lists every
pair at/above the review threshold; `both` additionally requires
the judge not to say `different`; `llm` makes the judge the
decision-maker (fuzzy score recorded, not gating). With no LLM
client, detection degrades to fuzzy candidates and the worker
judges later. Privacy (GEN-153): with `privacy.include_living:
false` the judge never sees possibly-living data — refusal
before any prompt is built, fuzzy score standing. With the
default true, living pairs are judged normally.

## 11. Source Adapters

Every adapter implements the same interface:

```python
class SourceAdapter(Protocol):
    name: str
    def search(self, query: SearchQuery) -> list[SearchResult]: ...
    def fetch(self, result_id: str) -> Evidence: ...
    def rate_limit_seconds(self) -> float: ...
```

- `SearchQuery`: names (+ variants), date range, place, event
  type, relatives, keywords.
- `SearchResult`: title, source, date, place, snippet,
  external_id, url, relevance note — plus typed scoring/claim
  fields (`source_type`, `direct`, `person_name`, `relatives`,
  and a typed `ClaimCandidate`). There is no untyped `fields`
  dict: typed adapter data wins over keyword inference in
  scoring wherever it exists (GEN-154).
- `Evidence` (`FetchedEvidence` as built): full transcription /
  image reference, source citation fields.

As built (GEN-154, GEN-080 pulled forward into Sprint 4d): the
typed interface above is real, with a mock adapter on it. No real
adapters yet — Sprint 5 builds them. `genealogy status`
distinguishes configured sources from implemented ones
(GEN-159); only the mock is implemented.

v1 adapters (in build order):
1. `local_files` — user-supplied documents (always available).
2. `gedcom_import` — import, not search.
3. `familysearch` — official API, OAuth / user credentials,
   read-first. Must handle: person search, record search,
   source attachment *as a citation only* (do not auto-attach
   to FamilySearch in v1).
4. `public_archives` — one or two no-login public sources
   (e.g. Chronicling America), behind the same interface,
   clearly labelled as secondary / newspaper evidence.

Adapters that require login, a paid subscription, or scraping
are **not** in v1. If a source blocks the agent, the agent logs
the block and moves on; it does not retry aggressively or
circumvent it.

---

## 12. Background / Autonomous Operation

- **D8 — Background execution: implement ALL methods, sharing
  the same runner and SQLite job queue, config-selectable.**
  - `daemon` — long-running, picks tasks, sleeps between runs.
  - `cron / scheduled run-once` — OS scheduler (cron / systemd
    timer) triggers it, it does a batch, exits.
  - `manual` — user triggers a batch from CLI or web UI.
  - `report` — generate a report without searching.
- **Schedule (default, configurable):** a research sprint every
  6 hours, max 60 minutes per sprint, max 10 tasks per sprint.
  No searching between 22:00–06:00 local time by default.
- **State:** all state in SQLite + files. No in-memory-only queue.
- **Idempotency:** re-running the same job with the same inputs
  must not duplicate persons, facts, or proposals.
- **Failure handling:** a failed adapter / LLM call is logged
  and retried with back-off (max 3). A failed task does not
  block the queue.
- **Logs:** `logs/agent.log` (rotating), `logs/runs/<run_id>/`
  (per-run report + raw search cache).
- **Implemented (Sprint 6, GEN-100–104; service Sprint 9):** one
  shared runner for daemon/cron/manual; daemon is a detached
  process (lockfile + pidfile + stop-file). Service management
  (`daemon install|uninstall|enable|disable`) is **Linux/systemd
  user service only** — owner decision 2026-12-13, no Windows
  Task Scheduler / launchd; other platforms get a clear
  unsupported message. Install is idempotent and does not
  enable/start; enable/disable toggle login autostart without
  starting/stopping now; uninstall stops, disables, removes
  the unit; canonical writes
  coalesce to one flush per sprint; provider pacing is reserved
  in SQLite so concurrent processes share the rate limit.

---

## 13. Human Interface (v1) — D9: local web UI review queue

Primary interface is a **local web UI review queue**
(localhost-only, D9). The CLI is secondary, for status / import /
export / manual runs. No public web UI in v1.

Web UI must show, per proposal: person, proposed change (diff),
evidence summary, confidence + score breakdown, conflicts, links
to full evidence, and distance from approved evidence (D10).
Actions: `approve`, `reject`, `approve_with_edit`,
`merge_duplicate`, `keep_separate`, `defer` — with a reason kept.
Undo is via the audit log / proposal revert.

Required CLI commands (names indicative, secondary interface):

```
genealogy seed --from gedcom tree.ged | --interactive
genealogy import docs/ --type census
genealogy status                 # tree stats, queue depth, last run
genealogy queue                  # list open tasks, by priority
genealogy review                 # list pending proposals
genealogy review approve <id> [--note ...]
genealogy review reject <id> [--note ...]
genealogy run-once [--task <id>]
genealogy daemon start|stop|status|install|uninstall|enable|disable
genealogy claims [--person <id>] [--status S] [--type T] [--json]
genealogy report [--since 7d] [--format md|pdf]
genealogy export --format gedcom --out tree.ged [--include-living]
genealogy person <id>            # show person + facts + sources
genealogy search "John Smith" --born 1840-1850 --place Ohio
```

- Every CLI action that changes the tree is logged to the audit log.
- Output is plain, human-readable text by default; `--json`
  for scripting.

---

## 14. Privacy, Security & Compliance

- **Local by default.** No data leaves the machine except to a
  source adapter the user explicitly enabled, for the exact query
  that adapter needs. The LLM endpoint is the exception the user
  configures in code: if the endpoint is remote, the user accepts
  that prompt text goes to that provider; if it is local
  (Ollama / LM Studio), prompts stay local.
- **Secrets:** API keys / FamilySearch credentials live in a
  local `.env` or OS keyring, never in code, never in git, never
  in logs. A `.env.example` with dummy values is provided.
- **Living persons (owner decision 2026-12-13):**
  `privacy.include_living` defaults to **true** — no living-person
  redaction or blocking anywhere (person views, search, claims,
  queue, reports, exports, web UI, adapter queries, LLM prompts,
  duplicate judge). The owner could not see or operate on living
  relatives under the Sprint 8 guardrails; it is their tree and
  their local model. Setting `privacy.include_living: false`
  restores Sprint 8 behaviour exactly: excluded from GEDCOM
  export, reports, and the web UI unless `--include-living` /
  `?include_living=1` is passed; no possibly-living data sent to
  a source adapter or the LLM endpoint (GEN-153 judges refuse).
  Set it false before using a remote LLM or sharing exports.
- **Web UI:** binds 127.0.0.1 only; every state-changing POST
  requires a per-session CSRF token, and cross-site
  `Origin`/`Sec-Fetch-Site` POSTs are rejected (GEN-158).
- **Audit:** the `audit_log` table is the one authoritative
  audit system (GEN-159); there is no parallel JSONL audit.
- **Backups:** the agent must support `genealogy backup` —
  SQLite + `data/` copied to a timestamped folder. The agent
  must never delete the only copy of the tree.
- **Respect source terms:** respect robots / API terms, rate
  limits, and login requirements. No scraping of a site that
  forbids it, no credential sharing.
- **No contact:** the agent never emails, messages, or contacts
  any person.

---

## 15. Configuration

All behaviour config in one place: `config.yaml` (the tracked
template is `config.example.yaml`; `config.yaml` itself is
git-ignored, GEN-159) + `.env` (secrets only, parsed with
python-dotenv). Model/endpoint is set by environment variables
with a code default (§9), not in `config.yaml` — that separation
is intentional. Relative `paths.*` values resolve against the
config file's directory, not the cwd (GEN-159). The example
below is `config.example.yaml` verbatim (GEN-162).

```yaml
# config.example.yaml — example configuration for the genealogy agent.
# Copy to config.yaml and edit. All behaviour config lives here;
# the model and endpoint are configured in Python code, in
# genealogy_agent/llm/config.py (see SPEC.md §9), NOT here.
# Every key below is validated by genealogy_agent/config.py (Pydantic);
# an unknown key or an out-of-range value fails fast at startup.

tree:
  # UUID of the root (starting) person. Set by the seed step (Sprint 1).
  root_person_id: ""
  # Living persons are excluded from GEDCOM export / reports unless true.
  include_living_in_exports: false
  # G1: verified tree to exactly this many generations
  # (to great-great-grandparents).
  generations_target: 4

research:
  # D4: traversal strategy — bfs | priority | dfs. All three are
  # implemented (Sprint 4); the active one is chosen here at runtime.
  # Default, decided in Sprint 4 (GEN-046): priority. SPEC §10.1
  # already defines the priority order (conflicts first, closest
  # generations, easiest wins); the agreed D7 test plan fixes
  # "priority" for the architecture experiment, so the default
  # matches what that test measures; and G1 "all lines equally" is
  # served by the priority scorer's generation-closeness weighting
  # plus D10 decay, while plain BFS would work conflicts and brick
  # walls last. "bfs" stays available here for an even fill.
  strategy: priority
  # Auto-add is OFF by default (auto_add_enabled: false) until the
  # owner has reviewed at least one batch of proposals and turns it on.
  auto_add_enabled: false
  # Score >= auto_add_threshold may auto-add, but only if enabled above.
  auto_add_threshold: 85
  # Score >= propose_threshold goes to the review queue.
  propose_threshold: 60
  # GEN-063 bands: high >= auto_add_threshold (85), medium >=
  # propose_threshold (60), lead >= lead_threshold (40), discard
  # below it. Leads are kept, discards are recorded and logged.
  lead_threshold: 40
  # Worker bounds (GEN-048): exceeding one parks the task.
  max_searches_per_task: 5
  max_llm_calls_per_task: 10
  max_task_minutes: 10
  # Search variants per task (GEN-042): base + maiden/married +
  # spelling + initial + phonetic, cut to this many.
  max_variants_per_task: 8
  # Rate limit (GEN-049): at most 1 adapter request per this many
  # seconds, per adapter.
  rate_limit_seconds: 2.0
  # Sprint caps/interval/quiet hours live under execution:
  mode: daemon            # daemon | cron | manual (D8, GEN-100)
  interval_hours: 6       # daemon hours between sprints (GEN-101)
  max_tasks_per_sprint: 10
  max_sprint_minutes: 60
  quiet_hours: "22:00-06:00"   # local; "off" disables
  daemon_poll_seconds: 1.0

scoring:
  # D6: weighted | bayesian | both. Both are implemented (Sprint 4);
  # the active method is chosen here at runtime.
  method: weighted
  # GEN-060 weighted factors (must sum to more than 0; defaults sum
  # to 100): source type, independence, directness, consistency,
  # informant quality, corroboration. Each factor is normalised to
  # 0-100, then combined by these weights.
  weights:
    source_type: 25
    independence: 20
    directness: 20
    consistency: 15
    informant_quality: 10
    corroboration: 10
  # GEN-061 Bayesian prior (0-1, exclusive) and likelihood ratios:
  # one update per independent source that agrees. A contradicting
  # item uses bayesian_contradiction_lr instead.
  bayesian_prior: 0.5
  bayesian_lr_primary: 4.0
  bayesian_lr_derivative: 2.0
  bayesian_lr_authored: 1.5
  bayesian_direct_multiplier: 1.5
  bayesian_indirect_multiplier: 0.75
  bayesian_contradiction_lr: 0.25
  # GEN-062 both-mode: the weighted score is the auditable base; the
  # Bayesian posterior is the corroboration update. The final score
  # is the weighted score, unless the Bayesian score is lower by
  # more than this many points — then it caps the result (recorded
  # as bayesian_cap in the breakdown). Both breakdowns are stored.
  both_mode_divergence: 20

duplicates:
  # D5: fuzzy | llm | both. In both-mode fuzzy is the candidate filter
  # and the LLM judge reviews candidate pairs.
  method: both
  merge_threshold: 85
  review_threshold: 60
  # Birth-year window for blocking (GEN-070): same-name people
  # further apart than this in birth year are never compared.
  birth_year_window: 10
  # Duplicate-task priority (GEN-155): planner base priority is
  # task_priority_base + task_priority_per_point * fuzzy score, so
  # sibling/spouse pairs (60-79) no longer starve missing-event
  # research (base 60), while a merge-threshold pair (85) still
  # plans early. Owner-correctable.
  task_priority_base: 10.0
  task_priority_per_point: 0.6

execution:
  mode: daemon            # daemon | cron | manual (D8, GEN-100)
  interval_hours: 6       # daemon hours between sprints (GEN-101)
  max_tasks_per_sprint: 10
  max_sprint_minutes: 60
  quiet_hours: "22:00-06:00"   # local; "off" disables
  daemon_poll_seconds: 1.0

llm:
  # D7 decided 2026-12-08: all three architectures behind one
  # interface, selected here. Default "hybrid" (owner chose it
  # directly 2026-12-08, Sprint 8 — not harness evidence);
  # "test" = legacy worker, still selectable.
  architecture: hybrid

webui:
  # Port for `genealogy webui`. The host is NOT configurable:
  # the UI binds 127.0.0.1 by construction, never 0.0.0.0.
  port: 8000

sources:
  # Configured != implemented (GEN-159): these toggles configure
  # adapters that arrive in Sprint 5. Until then only the mock
  # adapter exists, and `genealogy status` says so.
  familysearch: { enabled: false }
  local_files: { enabled: true }
  public_archives: { enabled: true }

privacy:
  # Owner decision 2026-12-13: true (default) = living persons fully
  # visible/operable everywhere; false = Sprint 8 guardrails.
  include_living: true
  living_cutoff_years: 110

paths:
  # Relative paths resolve against this config file's directory,
  # not the cwd you run the CLI from (GEN-159).
  data_dir: "data"
  evidence_dir: "data/evidence"
  logs_dir: "logs"
```

---

## 16. Project Layout (as built, GEN-162)

```
genealogy-agent/
  SPEC.md / SCRUM_TODO.md / PROGRESS.md     # design, backlog, built record
  D7_TEST_PLAN.md / HALFTIME_EVALUATION.md  # D7 plan, halftime findings
  README.md / pyproject.toml
  config.example.yaml                       # tracked config template
  config.yaml                               # local config (git-ignored)
  .env.example                              # secrets template (dummy values)
  genealogy_agent/
    __init__.py / __main__.py
    cli.py                # `genealogy` entry point
    config.py             # config.yaml loader (Pydantic, fail-fast)
    logging_setup.py      # rotating logs + run ids, secret redaction
    llm/
      config.py           # model + endpoint (env vars, code default)
      client.py           # LLMClient protocol + OpenAI-compatible adapter
    tree/                 # fact-centric store and everything tree-shaped
      models.py           # SQLAlchemy models (+ secondary indexes, GEN-156)
      store.py            # TreeStore: mutations, audit, merge/undo
      migrations.py       # additive migrations 001–005 (Alembic trigger:
                          # first non-additive change, GEN-157)
      sync.py             # hybrid SQLite + canonical files (D1)
      schemas.py          # Pydantic create/update schemas
      gedcom_parse.py / gedcom_io.py / gedcom_import.py
      seed.py / file_import.py / fixture.py   # golden fixture (GEN-140)
      privacy.py          # possibly-living rule + adapter/LLM guards
      citations.py / conflicts.py / research_log.py / review.py
      distance.py         # D10 evidence distance
      dates.py / places.py
    research/             # flat modules, no sub-packages (as built)
      queue.py            # task queue + gap scan
      planner.py          # D4 strategies + D10 decay (one file)
      hypotheses.py / variants.py
      adapters.py         # SourceAdapter protocol + typed query/result
                          # + MockAdapter (real adapters: Sprint 5)
      cache.py            # search cache + rate limiter + back-off
      scoring.py          # D6 weighted + Bayesian (one file)
      duplicates.py       # D5 fuzzy + LLM judge (one file)
      worker.py           # bounded worker, versioned judge (GEN-160)
    evidence/
      vault.py            # hash-verified evidence file store
    webui/                # D9 local review UI (127.0.0.1, CSRF GEN-158)
      app.py / server.py / templates.py   # templates are a module
  tests/                  # pytest suite (mock LLM/adapters only)
  tests/fixtures/         # golden fixture GEDCOM (GEN-140)
  data/ logs/             # runtime data, git-ignored
```

Built in Sprint 7a: `skills/genealogy-research/SKILL.md`,
`genealogy_agent/tools/`, `genealogy_agent/architectures/`
(pipeline). Not built yet: tool-calling + hybrid + harness
(Sprint 7b),
real adapters under `research/` (Sprint 5), runner/scheduler
(D8 execution modes, Sprint 6).

Tech stack (as built):
- Python 3.12+
- SQLite (WAL, foreign_keys=ON, busy_timeout — GEN-156) +
  SQLAlchemy, Pydantic v2
- Typer for CLI, Rich for readable CLI output
- In-house GEDCOM 7 / 5.5.1 parser+writer (no GEDCOM library:
  `gedcom7` is 7-only/strict, `python-gedcom` is 5.5.1-only and
  lacks GEDCOM 7 citations)
- `httpx` for the LLM client; adapters get their own HTTP in
  Sprint 5 (back-off is hand-rolled in `research/cache.py`)
- `pytest`, `ruff`, `mypy --strict genealogy_agent`
- FastAPI + uvicorn web UI, localhost-only (D9)

---

## 17. Testing Strategy

- Unit tests for: date/place normalisation, name-variant
  generation, scoring, duplicate detection, GEDCOM round-trip.
- Mock-adapter tests: the research worker must be testable
  without network or a real LLM (a fake LLM + fake adapter).
- Golden fixtures: a small synthetic family (4 generations,
  matching G1, ~30 people) with known census / birth records;
  the agent must find the expected facts and must *not* find the
  planted distractor (same name, wrong county).
- **D7 test harness:** the same fixture family and same research
  tasks are run through each LLM architecture (tool-calling,
  pipeline, hybrid). Compare: correct facts found, false merges,
  auditability (can every finding be traced?), LLM calls / cost,
  and failure modes. Decision on D7 is made from those results,
  not on paper.
- No test may use real living-person data or real credentials.
- CI (local): `pytest`, `ruff`, `mypy --strict` on the core
  modules (or a documented reason for any exception).

---

## 18. Build Phases (milestones)

| Phase | What is built | Done when |
|-------|---------------|-----------|
| P0 | Skeleton + config + LLM client (local endpoint) + logging + skills file stub | `genealogy status` runs; LLM call works against the configured endpoint; no tree yet |
| P1 | Fact-centric tree store (D2) + hybrid SQLite/files sync (D1) + GEDCOM import/export + seed (known family + Ancestry GEDCOM) | A GEDCOM imports, exports, and re-imports with no loss; claims keep sources; seed flow works |
| P2 | Evidence vault + citations + local web UI review queue (D9, manual) | A user can add a document, cite a fact, and approve/reject a proposal in the web UI |
| P3 | Research loop: planner with D4 strategies + D10 decay, worker, D6 scoring (both), D5 duplicates (both) — mock adapters | Golden-fixture family (4 gen) is researched end-to-end with mocked sources; scores and decay are auditable |
| P4 | FamilySearch + public-archives adapters (real, rate-limited) | Real searches return real evidence, cached, with citations; rate limits respected |
| P5 | All execution modes (D8: daemon + cron + manual) + run reports + backup | Agent runs unattended for a week, produces a report per sprint, no duplicates, backup works |
| P6 | D7 test harness: tool-calling vs pipeline vs hybrid on the same fixture/tasks | D7 decided from test results; winning architecture (or config-selectable set) is locked in |
| P7 | Hardening: undo, conflict UI, privacy audit, docs | All G1–G7 criteria pass on a real (user-seeded) tree; spec updated to v1.0 |

Each phase ends with a demo on the synthetic fixture + a short
written note on what changed in the spec (if anything).

---

## 19. Acceptance Criteria (v1.0)

Checklist run Sprint 8 (2026-12-08). Criteria that can pass
without a real owner-seeded tree / owner's model were run
here; the rest are the owner's final gate and are **not**
claimed as passing.

- [ ] **PENDING OWNER:** G1–G7 in §4 pass on a real seeded
  tree (owner's ~100-person GEDCOM + configured model).
- [x] GEDCOM round-trip: import → export → import loses no
  persons, families, events, or citations (fixture tests).
- [x] No agent-added fact lacks a citation (propose-only tool
  layer requires registry-issued score + fetched-document
  citation; verifier GEN-098; tests).
- [x] Review queue works in the local web UI: approve / reject
  / defer, with reasons kept (tests; owner UI validation on
  their machine still welcome).
- [x] Daemon / cron / manual runs all work from the same
  runner and write a report (tests + daemon smoke;
  **PENDING OWNER:** daemon service first run on Linux and the
  unattended-week soak).
- [x] D4/D5/D6 choices are config-selectable and actually
  switch behaviour (switch tests GEN-143). D7 likewise;
  default `hybrid` owner-chosen 2026-12-08.
- [x] D10 decay is observable: a hypothesis far from approved
  evidence is deprioritised, and is re-prioritised when closer
  evidence is approved (planner tests).
- [x] `pytest` passes; `ruff` + `mypy --strict` clean; no
  secrets in repo or logs (secret scan + redaction tests;
  model stays `change-me`, no real `.env` shipped).
- [x] README explains: install, seed, configure the model
  (env vars / code default), run the daemon, review findings,
  back up, export (fresh-extract first-run smoke, Sprint 8).

Version: bumped to 1.0.0 in Sprint 8 on the basis above —
everything verifiable here passes, and the pending items are
listed as the owner's final gate. No git tag exists (the
snapshot push path cannot create tags); tagging v1.0.0 is a
manual step for the owner after real-tree validation.

---

## 20. Risks & Open Questions

| # | Risk / question | Impact | Decision needed from owner |
|---|-----------------|--------|----------------------------|
| Q1 | Seed method — A, B, or C in §6.1? | Determines P1 work | **ANSWERED 2026-12-07:** known parents/grandparents + existing Ancestry tree via GEDCOM export |
| Q2 | Which model / endpoint first? (Ollama local? LM Studio? remote?) | Determines P0 LLM adapter | **ANSWERED 2026-12-07:** first model is local Ollama (owner's local config; repo keeps the `change-me` placeholder) |
| Q3 | FamilySearch account — does the owner have one, and is API use approved? | Determines P4 scope | **ANSWERED 2026-12-08:** not pursuing. FamilySearch production API access requires a business compatibility review this personal/open-source/read-only project would likely fail, the API does not search historical records, and its content may not be used with AI (see `SPRINT5_DECISION_PACKET.md`). Owner chose Option A: split Sprint 5, GEN-082 deferred, WikiTree (GEN-163) candidate replacement pending decision |
| Q4 | Geography / time period of the family? (US? UK? Europe? 1800s? 1900s?) | Determines which adapters matter | **ANSWERED 2026-12-08:** primarily US, past ~120 years. Chronicling America (US newspapers to 1963) included in Sprint 5a; WikiTree confirmed as GEN-082 replacement. Owner direction: aggregate many data providers over time, each enable/disable/configurable in config |
| Q5 | How much autonomy at first? Auto-add OFF, or ON at 85+? | Determines safety posture | **ANSWERED:** auto-add OFF by default; explicit config enable only |
| Q6 | Existing tree / GEDCOM / documents to import? | Determines seed effort | **PARTLY ANSWERED:** Ancestry tree exists; file not yet supplied, how sourced still to be decided |
| Q7 | Machine it will run on? (same machine as Muse? a home server? laptop?) | Determines daemon / scheduler choice | Owner states host + OS |
| Q8 | Budget for remote LLM / source subscriptions? | Determines whether remote model is viable | Owner states $0 local-only, or a budget |

Risks if unaddressed: hallucinating a plausible-but-wrong
ancestor (mitigated by citations + thresholds), merging two
same-name people (mitigated by duplicate review), hitting a
source rate limit / block (mitigated by cache + back-off),
and scope creep into DNA / contacting relatives (mitigated
by §3.2).

---

## 21. Software Design Decisions — Decided (updated 2026-12-08, v0.3)

Summary: D1 hybrid SQLite+files, D2 fact-centric, D3 full
provenance, D4 all three traversals config-selectable, D5 fuzzy
+ LLM judge config-selectable, D6 weighted + Bayesian
config-selectable, D7 all three config-selectable
(default pending owner harness run), D8 all
execution modes, D9 local web UI review, D10 gradual
evidence-distance decay. Details below.

Correction from owner: focus here is software, not personal
logistics. These decisions are to be worked through one at a time
before building. The spec's earlier SQLite / GEDCOM / CLI choices
in §8, §15–§16 are proposals, not locked decisions, until each
is confirmed here.

- **D1 — Source of truth / storage: DECIDED 2026-12-07 — Hybrid:
  SQLite AND Files.** SQLite is the working / query store
  (citations, audit, queue, fast lookups). Files (GEDCOM / JSON)
  are the portable canonical form (human-readable, git-friendly,
  clone-able, backup). Open sub-decision: sync rule — which wins
  when SQLite and files diverge, and whether files are written
  after every approved change or on export/backup only.
- **D2 — Data model / data structures: DECIDED 2026-12-07 —
  Fact-centric.** Every fact is its own row with its source (and
  confidence), not a field on a person row. Persons / families /
  events are entities; facts are claims about them. Conflicting
  facts coexist as separate claims. Open sub-decisions: exact
  claim schema, how uncertain dates / name variants are stored
  (raw + normalised + range), and how a "preferred" fact is
  chosen for display / GEDCOM export.
- **D3 — What data to store: DECIDED 2026-12-07 — Full
  provenance.** Store persons, events, places, sources,
  transcriptions, images, research log, hypotheses, scores,
  proposals, and audit trail. What *not* to store (e.g. no raw
  LLM output as fact, no living-person data in exports) remains
  a sub-decision for the data-model detail.
- **D4 — Research algorithm: DECIDED 2026-12-07 — Implement all
  three, config-selectable at runtime.** Breadth-first,
  priority queue, and depth-first are all implemented as
  pluggable traversal strategies behind one planner interface,
  with the active strategy chosen in a config file used at
  runtime (e.g. `research.strategy: bfs | priority | dfs`).
  Default decided GEN-046 (Sprint 4a): `priority`. Duplicate
  tasks are score-scaled in the planner (GEN-155, §10.1).
- **D5 — Entity resolution / duplicate detection: DECIDED
  2026-12-07 — Implement BOTH fuzzy scoring AND LLM judge,
  config-selectable at runtime.** Config chooses fuzzy only,
  LLM only, or both. In both-mode, fuzzy scoring is the
  candidate filter (blocking + similarity on name, dates,
  places, relatives) and the LLM judge reviews candidate
  pairs. Deterministic exact-match rules are not the driver.
  Merge threshold(s) are config values, and every candidate
  pair keeps its score breakdown + LLM justification.
- **D6 — Evidence scoring algorithm: DECIDED 2026-12-07 —
  Implement BOTH weighted rules AND Bayesian update,
  config-selectable at runtime.** Config chooses weighted,
  Bayesian, or both (e.g. weighted as the auditable base score,
  Bayesian as the corroboration update — exact combination
  decided GEN-062, §10.3). LLM-assigned scoring is not the
  driver.
  Every finding keeps its score breakdown, so a 0–100 score
  can be audited factor by factor.
- **D7 — LLM architecture: ALL THREE, CONFIG-SELECTABLE
  (decided 2026-12-08, supersedes test-first 2026-12-07).**
  Owner decision: implement tool-calling agent, structured-
  output pipeline, and hybrid behind one shared interface
  (same tools, prompts, bounds, guardrails), selected at
  runtime via `llm.architecture` in config — same pattern
  as D4/D5/D6. Rationale: the experiment requires building
  all three anyway, and architecture quality is model-
  dependent, so the choice should follow the configured
  model. **Default: `hybrid` — the owner chose it directly
  on 2026-12-08 (Sprint 8), not from harness evidence.**
  The D7 harness remains available to compare architectures
  against a configured model and document trade-offs; it
  does not eliminate the others. Initial hypothesis remains
  a skills file + tools.
  Test plan: `D7_TEST_PLAN.md` (2026-12-07, design only, no
  code). Same golden fixture (GEN-140, with the planted
  same-name wrong-county distractor) and same 8 tasks T1–T8
  run through all three architectures (GEN-094 pipeline,
  GEN-095 tool-calling, GEN-096 hybrid), 3 repeats each
  after a 1-repeat smoke run, D4 fixed to `priority` for
  the test (so the D10 decay in T7 is observable; the D4
  default itself is still undecided). Pre-registered
  decision rule: eliminate any architecture with ≥1 false
  merge or ≥1 hallucinated fact; rank survivors by correct
  facts, then auditability, then LLM calls/task; winner
  needs a ≥2-correct-fact lead on average or the result is
  a tie and the architecture stays config-selectable.
  Decision after testing, recorded here with the date; the
  D7 result is conditional on the `priority` strategy and
  the configured model. Sprint 7b built all three
  architectures + the harness (2026-12-08). Sprint 8
  (2026-12-08): the owner chose **`hybrid` as the shipped
  default directly**, not from harness evidence and without
  a real-model harness run; `test` (legacy worker) is
  retained as a fourth selectable option. Fake-model harness
  numbers must never pick the default. (§9 resolved 2026-12-07: 3 repeats
  after a 1-repeat smoke run; D4 fixed to `priority`; no
  added task — second distractor deferred.)
- **D8 — Background execution: DECIDED 2026-12-07 — Implement
  ALL methods.** Long-running daemon, cron / scheduled
  run-once, and manual runs are all implemented, sharing the
  same runner and SQLite job queue, config-selectable at
  runtime. Idempotency, resume, rate limiting, and caching
  apply to all three modes.
- **D9 — Human review / undo: DECIDED 2026-12-07 — Local web
  UI review queue.** Proposals are reviewed in a local
  (localhost-only) web UI, with the proposal diff, evidence,
  confidence, and conflicts shown. CLI / file-based review
  are not the primary interface. Undo is via the audit log /
  proposal revert, details still open.
- **Sprint 4d hardening decisions (2026-12-08, GEN-153–160):**
  possibly-living guard enforced at the LLM boundary itself
  (GEN-153); adapter interface reshaped to the typed §11 form
  before real adapters exist (GEN-154); duplicate-task priority
  score-scaled (GEN-155); SQLite foreign_keys/WAL/busy_timeout +
  secondary indexes, migration 005 (GEN-156); Alembic adoption
  trigger recorded as the first non-additive schema change
  (GEN-157); web UI CSRF token + cross-site rejection (GEN-158);
  dead config deleted, status distinguishes configured vs
  implemented, `audit_log` table is the one audit system
  (GEN-159); both judges versioned `v1` with prompt version +
  model recorded per finding (GEN-160, closing GEN-091).
- **D10 — Evidence-distance priority decay: RULE ADDED
  2026-12-07.** The agent must track the state of the data /
  evidence a hypothesis depends on. Priority of investigating
  a hypothesis is lowered based on the number of tree steps
  away the closest user-approved evidence is, to limit time
  spent on a false-positive line of research. The step limit
  is set in a config file (e.g.
  `research.max_steps_from_approved_evidence`). Distance is
  measured in tree steps (person/family edges) from the
  hypothesis person to the nearest person/fact with
  user-approved evidence. Decay function DECIDED 2026-12-07:
  gradual decay — priority drops each step away. Exact decay
  rate / formula is a sub-decision for the planner detail.

## 22. Glossary

- **GEDCOM:** standard file format for exchanging genealogical data.
- **GPS:** Genealogical Proof Standard — exhaustive search,
  citations, analysis, conflict resolution, written conclusion.
- **Hypothesis:** a testable statement ("X is the son of Y"),
  logged before searching.
- **Finding:** the result of testing a hypothesis against evidence.
- **Proposal:** a specific tree change offered for human review.
- **Lead:** a low-confidence hint, kept for later, not a fact.
- **Sprint:** one bounded background research run.
- **Adapter:** code that talks to one source (FamilySearch, files…).

---

*End of spec v0.3. Next step: owner validation of Sprint 4d,
then Sprint 5 (real adapters) once Q3/Q4 are answered. D7 is
decided by testing, not on paper.*

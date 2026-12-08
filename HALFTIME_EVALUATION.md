# Halftime Evaluation — Genealogy Agent

Written 2026-12-08, after Sprint 4c was delivered and pushed.
Sprints 0–4c built; Sprints 5–8 remaining. This report evaluates
what has been built and how, what should be solidified before
moving forward, and which potential changes are worth making now
versus later. Tests were not re-run for this evaluation — the
suite is known green (399 passed) and this is a read-and-analyze
review of the code, spec, backlog, and process.

## Headline verdict

The first half is genuinely well built. By story points it is
actually about 63% done (203 of ~322), not half — but the
remaining 37% contains the two highest-uncertainty items (real
source adapters in Sprint 5, the D7 architecture test in Sprint
7), so "halftime" is the right frame.

The risks are not in what was built; they are at the seams where
the mock world meets the real world. Everything so far runs
against synthetic data, mock adapters, and a placeholder model.
Sprint 5 is where real records, real rate limits, and real
family data arrive, and several design assumptions that were
invisible against mocks become load-bearing there. The good
news: every significant finding below is cheap to fix now and
expensive later, and none of them require rethinking the
architecture. The decisions D1–D10 have held up.

## What has been built

- **Sprint 0** — repo skeleton, strict Pydantic config, logging
  with run IDs and secret redaction, Typer CLI, OpenAI-compatible
  LLM client with a fake for tests.
- **Sprint 1** — the fact-centric store (D2): every fact a claim
  row with source and confidence, conflicting claims coexisting.
  Hybrid SQLite + files sync (D1), evidence vault with SHA-256,
  provenance tables, audit log, living-person privacy.
- **Sprint 2** — seed, in-house GEDCOM 7 import/export with
  round-trip fidelity, Ancestry import path, local file import,
  the golden fixture with its planted same-name distractor.
- **Sprint 3** — citations, research log, conflict display, D10
  evidence-distance, localhost-only web UI review queue with six
  review actions and audit undo.
- **Sprint 4a** — research engine: task queue, hypotheses logged
  before searching, name variants, three planners (D4) with
  `priority` as default, D10 gradual decay, bounded worker,
  search cache with rate limiting and back-off, stopping rules.
- **Sprint 4b** — evidence scoring (D6): weighted rules and
  Bayesian, config-selectable, both-mode defined as
  weighted-base-with-Bayesian-cap, confidence bands wired into
  the worker, auto-add off by default.
- **Sprint 4c** — duplicate detection (D5): blocking + fuzzy
  scoring, LLM judge, config switch with both-mode,
  merge/keep-separate with permanent pair memory and full merge
  undo.

399 tests, ruff clean, mypy --strict clean on 45 source files,
zero TODO/FIXME in the code. The golden-fixture distractor (the
second Thomas Hawthorne) is correctly held apart by every layer
that touches it — import, fixture tests, and now duplicate
scoring (67: listed for review, never auto-merged).

## How it has been built — process assessment

What worked, and should continue:

- **Implement all options behind config** (D4/D5/D6/D8). Every
  fork became a config switch instead of an argument. This has
  cost some code but removed all doubt about which approach the
  owner prefers — the owner can just flip the switch and see.
- **Never auto-anything by default.** Auto-add off, auto-merge
  off, proposals through human review, rejected proposals never
  re-proposed. For a system whose entire value is trust in the
  tree, this is the right default posture and it has been
  applied consistently.
- **Judgment calls recorded as owner-correctable.** PROGRESS.md
  names every convention the owner may overrule (preferred-claim
  rule, `abt` = ±2 years, both-mode definitions, planner
  default). Nothing important is buried in code as an accident.
- **PROGRESS.md discipline.** Built/verified only, bugs named,
  no todo creep. It is currently a more accurate record of the
  system than SPEC.md (see below).
- **Sprint → verify → zip → owner validation → push.** Four
  clean milestones so far. The GitHub repo (public,
  `nckrdgrs/genealogy-agent`) now mirrors the zips.
- **Honest labelling of mocks.** CLI help says adapters are
  mock; hypotheses are deterministic templates, not LLM; nothing
  pretends to be more real than it is.

Process gaps worth closing:

- **No tags.** Sprint 8 promises a tagged release; tagging each
  sprint (`sprint-4c`, etc.) costs nothing and makes the
  zip↔commit correspondence explicit. The first three sprints
  can be tagged retroactively from their zip states only
  approximately — better to start now.
- **Snapshot pushes cannot delete files.** The first file
  removal or rename will silently leave a stale file in the
  repo. This needs a deliberate procedure (delete via the GitHub
  API) the first time it happens, noted so it isn't discovered
  by accident.
- **Synthetic-only testing.** Every test artifact is synthetic:
  the fixture family, the Ancestry-style GEDCOM, the mock
  adapter results. That was correct for the foundation half.
  From Sprint 5 on, each sprint should include at least one real
  artifact — a real (sanitized) GEDCOM export, a recorded real
  adapter response, a real-size tree — because every major
  finding below is a place where synthetic testing has not yet
  met reality.

## Findings, by severity

### Blocker (before real data meets a remote LLM)

**Living-person data can reach the LLM endpoint.** The worker
blocks tasks for possibly-living persons, but the duplicate
judge sends both full records to the LLM with no living check,
and the CLI `duplicates --judge` path checks only the
placeholder model. Hypothesis statements and judge prompts can
also name living relatives of a deceased subject. With a local
Ollama this is moot; the moment a remote endpoint is configured
— which SPEC §14 explicitly contemplates — living-person facts
leave the machine, contradicting §14's own promise. Fix: apply
the possibly-living guard at the LLM boundary itself (duplicate
judge, worker judge, any future tool), not just at task
selection, with a test that puts a living person in a duplicate
pair. This should land before the first real search, not
alongside it.

### Should fix soon (cheap now, expensive later)

1. **The adapter interface is much thinner than SPEC §11 /
   GEN-080 promises.** Spec: structured `SearchQuery` (names +
   variants, date range, place, relatives), `fetch()` returning
   evidence, rate limits. Built: `search(query: str, date_range:
   str)` returning results whose `fields` is an untyped dict,
   and scoring infers source type/directness/consistency by
   keyword-sniffing titles and snippets. Fine for mocks; but it
   means Sprint 5 must first reshape the interface the worker,
   cache, scoring, and hypotheses all depend on, then build
   three adapters. Treat GEN-080 as a real refactor story at
   the front of Sprint 5, and decide whether `SearchResult`
   becomes typed before FamilySearch data hits it — keyword
   scoring will mis-score real census and vital records in ways
   the mock never exposed.

2. **Duplicate tasks will starve real research.**
   `duplicate_review` base priority (90) outranks
   `missing_event` (60), so on the golden fixture 21
   sibling/spouse pairs scoring ≥60 outrank every missing-event
   task. On a real same-surname-heavy tree this will be worse,
   and the worker will spend its bounded, rate-limited Sprint 5
   budget judging cousins instead of finding
   great-great-grandparents (the G1 goal). Options: raise the
   review threshold, cap duplicate tasks per scan, decay
   duplicate priority by score margin, or require a judge
   "same" verdict before a duplicate task can outrank missing
   events. Add a fixture test asserting plan order, so the
   Sprint 7 D7 test isn't silently measuring duplicate-judging.

3. **SQLite hardening is three lines away and not done.** No
   `PRAGMA foreign_keys=ON` (foreign keys are not enforced), no
   WAL or busy timeout (Sprint 6's daemon + web UI + CLI sharing
   one file will hit "database is locked"), and zero secondary
   indexes (claims-by-subject, citations-by-claim, audit lookups
   all table-scan). Invisible at 30 persons; a real tree with
   years of audit rows is a different story. Enable the pragmas
   now (behaviour-preserving) and add FK-column indexes in
   migration 005.

4. **The migration approach has no path for non-additive
   change.** Migration 001 is `create_all`, which on a fresh
   database today creates the *current* schema — making 002–004
   no-ops, so migration history is fictional for new installs.
   There is no mechanism for renames, type changes, constraints,
   or backfills, and no test upgrades an old-schema database
   through the migrations — the exact path real user data will
   take. Before Sprint 5: add one old-DB upgrade test, and write
   down the trigger for adopting Alembic (recommended: first
   non-additive change).

5. **Web UI POST endpoints have no CSRF protection.** Approve,
   merge, and audit-undo are plain form POSTs with no token and
   no auth, bound to 127.0.0.1. Localhost binding stops the
   network, but any website visited while the UI runs can
   form-POST to `127.0.0.1:8000` — CORS blocks reading
   responses, not sending requests. A malicious page could
   approve proposals or undo audit entries. A per-session CSRF
   token (or an Origin/Sec-Fetch-Site check) is a small change
   that closes a real hole in the one component designed to be
   left running.

6. **Dead and misleading config.** `privacy.private_by_default`
   is consumed nowhere — privacy behaviour is hardcoded, so
   flipping it does nothing, which is worse than not having it.
   `genealogy status` reports `local_files` and
   `public_archives` as *enabled* when no such adapters exist.
   Wire it or delete it; have status distinguish "configured"
   from "implemented" until the adapter registry lands.

7. **Untested dimensions Sprints 5–6 will stress:** old-schema
   DB upgrade (above); concurrency (no locking tests at all,
   yet daemon + cron + manual + web UI share one SQLite file);
   scale (largest fixture is 30 people — write amplification
   below is unmeasured); real-world GEDCOM (only synthetic
   Ancestry-style files so far); failure injection (disk-full
   during canonical write, corrupt `tree.json`, killed
   mid-merge). The old-DB test and one real GEDCOM belong
   before Sprint 5; concurrency tests are Sprint 6 entry
   criteria; a single 2,000-person synthetic perf smoke test
   would find the cliffs early.

### Nice to have / defer safely

- **`tree/store.py` is a 2,202-line god class** (~70 methods),
  and `research/worker.py` is 1,003 lines with duplicate logic
  living inside it. It is cohesive persistence, and the
  audit-on-every-write discipline is uniform because of it. Do
  not refactor for its own sake; split along existing seams when
  Sprint 6's runner and Sprint 7's tools force new write paths,
  and freeze the public surface meanwhile. Every sprint deferred
  makes the split bigger, but it is not on the critical path.
- **Two audit systems.** `logs/audit.jsonl` (Sprint 0 hook,
  CLI-level only) duplicates the `audit_log` table that undo
  actually uses. The jsonl is write-only and partial and will
  drift. Pick one — the table is authoritative.
- **Every write rewrites `tree.json` + `tree.ged`.** Correct
  and safe at fixture scale; an O(tree)-per-write cliff at real
  scale, and the worker writes findings incrementally. Keep the
  semantics; add coalescing (once per task/run) before Sprint 6,
  after measuring with a synthetic 2,000-person tree.
- **SPEC currency.** SPEC is v0.2 from 2026-12-07; the code has
  made ~15 recorded decisions since. §15's config example is
  stale, §20 lists answered questions as open, §16's layout
  doesn't match the (better) flat layout actually built. A v0.3
  pass folding in PROGRESS.md's decision list is cheap; update
  the spec to match reality rather than refactoring code to
  match the spec.
- **Small hygiene:** hand-rolled `.env` parser despite
  `python-dotenv` being a dependency (delete one);
  `config.yaml` shipped identical to the example and not
  gitignored (owner edits will fight snapshot pushes —
  gitignore it, plus `*.zip` and `.validator-work/`);
  relative `data_dir` resolves against cwd, so running the CLI
  from another directory silently shows a different empty tree
  (resolve relative to the config file); README's Development
  section says `mypy .` but the real gate is
  `mypy --strict genealogy_agent` — a new contributor following
  the README hits a red wall.
- **Cache key includes the date**, so yesterday's identical
  search is a miss; deliberate freshness, but a TTL would save
  real adapter quota. The rate limiter is per-process, so
  daemon + manual runs would double the rate. Both are Sprint
  5/6 concerns, not now.

### Fine as is

- D1–D6, D8–D10 faithfully implemented; drift small and
  documented.
- Error handling, logging, typing: only 6 broad
  `except Exception` sites, each with a stated reason;
  secret-redacting filter on both handlers; module docstrings
  cite GEN story numbers, making traceability excellent.
- Worker bounds and idempotency are the strongest part of the
  codebase: bounds checked at multiple points, cache hits free,
  crash-resume without duplication.
- Secrets and vault: API key env-only and never logged, `.env`
  excluded everywhere, evidence hash-verified, originals never
  modified, `trust_env=False` on the LLM client.
- README and PROGRESS.md discipline. Keep both exactly as they
  are.
- Audit/undo coverage is unusually complete; the known limit
  (pre-4c merge rows raise instead of guessing) is the right
  failure mode.

## Forward look — Sprints 5 to 8

- **Sprint 5's blockers are owner decisions, not code.** A
  FamilySearch account/API approval gates GEN-082 (8 of 25
  points); family geography/period decides whether Chronicling
  America is even the right second adapter. The unblocked
  stories (interface, local-files adapter, registry) should be
  sequenced first so progress doesn't wait on approvals.
- **Pull the privacy stories to the front of Sprint 5.** The
  living-person LLM guard should land before the first real
  search, not alongside the adapters.
- **GEN-091 (versioned prompts) is in no sprint.** It is
  half-done in spirit — the duplicate judge prompt is versioned
  — but the worker judge prompt is inline, unversioned, and its
  JSON isn't Pydantic-validated, unlike the duplicate judge.
  Fold GEN-091 into Sprint 5 or early Sprint 7: D7's
  auditability comparison is meaningless if prompts aren't
  versioned uniformly across all three architectures.
- **Sprint 7 (D7) is the biggest remaining risk:** 55 points,
  three architectures, an evidence-based decision. The test plan
  is good, but duplicate-task starvation and uneven prompt
  validation are confounders to fix before the harness runs,
  not during.
- **Sprint 6 (daemon)** inherits SQLite concurrency,
  per-process rate limiting, and write amplification. None block
  starting; all block its own done-criterion, "runs unattended
  for a week."
- **Sequencing is right:** real data in (5) before unattended
  operation (6) before the architecture experiment (7) before
  hardening (8). No reordering recommended beyond the privacy
  and GEN-091 pulls noted above.

## Recommendation — a short hardening pass before Sprint 5

My recommendation is a small hardening sprint (call it 4d, or
fold it into the front of Sprint 5) covering exactly the
blocker + should-fix-soon list:

1. Living-person guard at the LLM boundary, with tests.
2. GEN-080 adapter interface reshape decision (typed query /
   result, fetch/evidence path) — design decision now, even if
   implementation is Sprint 5's first story.
3. Duplicate-task starvation tuning + plan-order fixture test.
4. SQLite pragmas (foreign keys, WAL, busy timeout) + FK
   indexes (migration 005) + old-DB upgrade test.
5. Web UI CSRF token.
6. Config honesty: wire or delete `private_by_default`, status
   distinguishes configured vs implemented, gitignore
   `config.yaml`/`*.zip`/`.validator-work/`, fix the README
   mypy line, resolve `data_dir` relative to config.

Everything in the defer list stays deferred. Estimated size:
roughly a third of a normal sprint. It buys down every risk that
real data would otherwise hit first.

## My comments

A few things I want on the record, beyond the findings:

- **The foundation choices were the right ones.** Fact-centric
  claims with provenance (D2/D3) felt like overhead in Sprint 1;
  by Sprint 4 they are what make scoring, conflicts, duplicates,
  and undo all straightforward. The system can always answer
  "why do we believe this?" — that is the product.
- **The pattern to protect is "never auto-anything by
  default."** Sprint 5 is where the temptation arrives to let
  the agent just add the obvious census match. The review queue
  is the trust mechanism; keep it load-bearing.
- **The biggest unknown is not technical.** It's whether the
  research loop, pointed at real records for a real family,
  finds true facts faster than it generates plausible noise.
  Sprints 0–4c can't answer that; only Sprint 5 with real data
  can. The sooner one real line of the owner's tree goes through
  the loop end-to-end — even manually supervised — the sooner
  we learn what the thresholds and weights should actually be.
  I would rather see one real great-grandparent researched
  end-to-end early in Sprint 5 than all three adapters finished
  first.
- **The D7 decision should stay evidence-based and late.** The
  temptation will be to pick the architecture that feels best
  while building Sprint 5's adapters. Resist it; the test plan
  exists precisely because intuition here is unreliable, and
  the current pipeline shape doesn't foreclose any of the three
  options.
- **On process:** the sprint/zip/validate/push loop is working
  and the owner validation step has already caught one real bug
  (the placeholder-model test failure). Keep validating on the
  owner's machine; it is the only environment that resembles
  production.

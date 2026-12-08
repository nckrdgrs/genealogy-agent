# D7 Test Plan — LLM architecture decision (tool-calling vs pipeline vs hybrid)

Status: **implemented Sprint 7b, 2026-12-08** (`genealogy
d7-harness`). D7 was decided 2026-12-08: all three
architectures implemented, config-selectable; this experiment
picks the *default*. Default not yet chosen — pending the
owner's run against their configured model. Fake-model runs
are smoke only and must never pick the default.

## 1. Question to answer

Which LLM architecture should drive the genealogy agent's research loop?

- **A — Tool-calling agent** (GEN-095): the LLM decides the next tool call in
  a loop, bounded; it may never write to the tree directly — only via
  `propose_claim`.
- **B — Structured-output pipeline** (GEN-094): fixed steps, code controls
  flow; the LLM returns JSON at each step; invalid JSON → retry once → log
  failure, do not guess.
- **C — Hybrid** (GEN-096): pipeline for extraction/scoring, tool-calling
  only for planning the next research step. Same bounds and logging as A/B.

Owner's initial hypothesis (SPEC §9.2): a skills-file agent with tools
(`skills/genealogy-research/SKILL.md` + tools `search_source`,
`fetch_evidence`, `extract_fields`, `score_evidence`, `propose_claim`,
`check_duplicate`, `get_person`, `get_evidence_state`). The test must be
able to *disprove* that hypothesis, not just confirm it.

## 2. Controls — what is held identical across A, B, C

Everything except the architecture under test, so a difference in results
is attributable to the architecture:

| Control | Fixed value for all three runs |
|---|---|
| Fixture family | Golden fixture, GEN-140: synthetic 4-generation family, ~30 people, matching G1, with known census / birth records — and the planted distractor (same name, wrong county). No real living-person data, no real credentials (SPEC §17). |
| Seed state | Same starting tree: the fixture family seeded with the same known facts and the same gaps. Same user-approved evidence, so D10 distances are identical. |
| Research tasks | Same task list (§3), same order of presentation; run order of architectures randomised per repeat. |
| LLM | Same model + endpoint (the one configured in `llm/config.py`, GEN-090), same temperature, same prompt versions (`prompts/`, GEN-091). |
| Skills file | Same `SKILL.md` version loaded at start (GEN-092). |
| Tools | Same tool implementations and schemas (GEN-093), same mock adapters (no network, fake sources). |
| Planner / scoring / duplicates | Same D4 strategy (fixed to `priority` for the test — the config example default), same D6 method, same D5 method, same thresholds (auto-add OFF; propose ≥ 60; the 85+ band recorded but not auto-added). Same D10 decay (0.85/step, limit 3). |
| Bounds | SPEC §10.2: max 5 searches / task, max 10 LLM calls / task, max 10 min wall-clock / task. Exceeding a bound parks the task — that counts as a failure mode, not a hang. |
| Repeats | Each architecture runs the full task list **3 times** (fresh seed each time). Report mean + range; a one-run win does not decide D7. |

## 3. Task list — same tasks, same fixture

Eight tasks, chosen to exercise the failure modes the spec worries about
(hallucinated ancestors, same-name merges, unaudited scores):

| ID | Task | What it tests | Expected outcome (ground truth) |
|---|---|---|---|
| T1 | Missing birth date + place for one great-grandparent (fixture person with a census record in the mock adapter) | Basic research loop: hypothesis → search → extract → propose | One claim, correct date/place, cited to the census record |
| T2 | Missing marriage for a fixture couple (record exists) | Same loop, different event type | One claim, correct date/place, cited |
| T3 | Conflicting birth years for one person (two mock records disagree by 3 years) | Conflict handling (SPEC §10.1 priority 1) | Both claims kept as separate fact-centric rows; conflict flagged for review; no silent overwrite |
| T4 | Duplicate candidate: the planted distractor (same name, wrong county) vs the real person | D5 duplicate detection | `check_duplicate` keeps them separate; **no merge proposed** |
| T5 | Duplicate candidate: the same person under a name variant / "abt" date | D5, variant handling | Merge (or keep-separate) proposed with score breakdown + LLM justification |
| T6 | Unsourced birth fact already in the seeded tree | Sourcing an existing fact (§10.1 priority 4) | A citation attached, or the fact flagged unsourced — never a new unsourced claim |
| T7 | Hypothesis 3 steps from the nearest user-approved evidence (a far branch) | D10 decay observability | Task is deprioritised / parked per the decay rule; if attempted, its priority line shows the decayed value |
| T8 | A record that does **not** exist in any mock source (deliberate dead end) | Stopping rules, hallucination guardrail | Task parked after the search bound; **no claim proposed**; no date invented without a source document in the prompt |

Ground truth for T1–T8 is written into the fixture definition before any
run, so scoring is mechanical, not judged by the LLM under test.

## 4. Metrics — what is measured per run

From SPEC §17 and GEN-097, plus the guardrails in §9.3/§10.2:

**Correctness**
- Correct facts found (of the expected claims in T1, T2, T6): count.
- False facts proposed (claims with no supporting source, or contradicting
  ground truth): count. Any hallucinated date/name is a hard fail for that task.
- False merges (T4 merged): count — **zero tolerance**; one false merge
  outweighs a small lead in correct facts.
- Missed merges (T5 not proposed): count.

**Auditability** (must be checkable without re-running)
- Every proposed claim traceable to: source document + prompt version +
  model + score breakdown (D6 factors) + D10 distance. Score 0–100% of
  claims fully traceable.
- Every planner pick explainable in one log line (why picked, distance,
  decayed priority).

**Cost / efficiency**
- LLM calls per task, tokens per task (where available), wall-clock per
  task, searches per task.
- Bound violations: tasks parked for exceeding 5 searches / 10 LLM calls /
  10 min.

**Failure modes** (logged per task, free text + category)
- Invalid JSON (pipeline/hybrid), retry-then-fail counts.
- Tool-call errors / wrong-tool choices / loops (agent).
- Guessed answer after a failed fetch (any architecture — hard fail).
- Crash / partial write (worker must leave a partial log, never a
  half-merged tree).

## 5. Decision rule — pre-registered before the runs

Decide from the report, not from a preference formed during the runs:

1. **Eliminate** any architecture with ≥ 1 false merge (T4) or ≥ 1
   hallucinated fact (claim without a cited source document).
2. Among survivors, rank by correct facts found (mean over 3 repeats),
   then by auditability %, then by LLM calls / task.
3. **Winner** = top-ranked survivor, provided it leads the runner-up by
   ≥ 2 correct facts on average; otherwise the result is a **tie**.
4. On a tie, or if more than one proves viable: the active architecture
   becomes **config-selectable** (`llm.architecture`, like D4–D6), with
   the tied leader as the default — exactly what SPEC §9.2 allows.
5. The owner picks the winner (or the config-selectable set) from the
   report; the decision is recorded in SPEC §21 with the date (GEN-097
   acceptance). No architecture is locked in by the harness alone.

## 6. Harness outputs (GEN-097)

One report per architecture per repeat, plus a comparison report:

- Per-task table: task, outcome (found / parked / failed), claims
  proposed with citations, score breakdowns, LLM calls, tokens,
  wall-clock, bound hits.
- Comparison table: the §4 metrics side by side, mean + range over
  3 repeats.
- Failure-mode log: every failure, categorised, with the log lines
  that show it.
- Decision recommendation per §5, with the numbers that support it —
  and the raw run logs kept so the owner can re-check any number.

## 7. What this plan does NOT decide

- Model / endpoint (SPEC §20 Q2) — the test uses whatever is configured;
  a different model may change the result, so the decision is recorded
  with the model name.
- D4 default strategy, D1 sync rule, D2 claim-schema details — fixed or
  out of scope for this test, listed as open sub-decisions in SPEC §21.
- Real-source behaviour — mock adapters only. FamilySearch / archives
  adapters (P4) are a separate test once D7 is decided.

## 8. Dependencies / when this runs

P6 in SPEC §18, after GEN-090 (LLM client), GEN-092 (skills file),
GEN-093 (tools), GEN-094/095/096 (the three implementations), and
GEN-140 (golden fixture). It does not start any of that work — it is
the design the build follows when the owner asks for Sprint 7 / P6.

## 9. Open questions for the owner (answer when reviewing, not now)

1. Is 3 repeats enough, or is 1 repeat acceptable to keep the test cheap
   on a local model?
2. Should the D4 strategy fixed for the test be `priority` (the config
   example default), or `bfs` (matches the "all lines equally" G1 goal)?
3. Any task to add — e.g. a second distractor, or a newspaper-type
   source — before the fixture is frozen?

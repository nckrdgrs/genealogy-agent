# D7 test plan — recommended answers to §9 + draft fold-in (NOT applied)

Status: **applied 2026-12-07.** The owner agreed with all three
recommended answers and said yes to the fold-in, so the patch
below was applied to `SPEC.md` §21 (D7 entry) and `SCRUM_TODO.md`
GEN-097. No second-distractor task was added (deferred).

Source: `D7_TEST_PLAN.md` §9 (open questions 1–3) and the fold-in
question — whether to fold the plan into SPEC §21 and the backlog
as the GEN-097 design.

## Recommended answers

### Q1 — Repeats: keep 3 for the decision, add a 1-repeat smoke run first

Keep **3 repeats** for the decision itself. The plan's decision rule
(§5) needs a mean over repeats and a ≥2-correct-fact lead; with 1
repeat there is no mean and no range, and §2 states "a one-run win
does not decide D7" — 1 repeat would break the rule the plan
pre-registers. Cost is bounded: 3 architectures × 8 tasks × 3
repeats = 72 task runs, each capped at 10 LLM calls / 10 min
(§2 bounds), so worst case 720 calls, typical far less.

Cheaper without weakening the rule: run **1 repeat first as a smoke
run** (24 task runs) to shake out harness/fixture bugs, then run the
remaining 2 repeats only if the smoke run is clean. That way a broken
fixture never burns 3× the cost, and the decision still rests on 3
repeats.

### Q2 — D4 strategy fixed for the test: `priority`, not `bfs`

Fix it to **`priority`**. Two grounded reasons:

1. **T7 (D10 decay) is only observable under priority.** The decay
   rule (SPEC §21 D10) lowers a hypothesis's priority with each
   tree step from user-approved evidence, and the plan's
   auditability metric (§4) requires every planner pick to be
   explainable in one log line with its decayed priority. BFS
   orders by generation, not by priority, so under `bfs` T7 would
   be attempted in generation order regardless of decay and the
   D10 test would be masked. DFS has the same problem.
2. **`priority` is the config example value** (SPEC §17 config
   example, `strategy: priority`) — but note it is *not* a decided
   default: SPEC §21 D4 says "Default strategy not yet chosen",
   and the example line itself is marked "(default TBD)".

Caveat to record with the decision: the D7 result is then
conditional on `priority`. `bfs` still matches the G1 goal ("all
lines equally", 4 generations) for real runs, and remains a
candidate default — the test does not settle the D4 default.

### Q3 — Task to add: none required; one optional addition

No task needs adding — T1–T8 already cover the spec's failure
modes (hallucinated ancestors, same-name merges, conflicts,
dead ends, D10 decay). If one is added before the fixture
freezes, the highest-value option is a **second distractor:
same name, right county, wrong dates** — it stresses D5
duplicate detection harder than T4's wrong-county distractor.
A newspaper-type source adds less: it repeats T1/T2's loop with
a different source type. Optional, owner's call; default is
no addition.

## Draft fold-in patch (apply only on owner's yes)

### SPEC.md §21, D7 entry — replace the "Test plan (to be defined)" sentence

Current text (SPEC §21, D7 entry):

> Test plan (to be defined): same fixture family + same research
> tasks, run each architecture, compare accuracy (correct facts,
> false merges), auditability, LLM calls / cost, and failure
> modes. Decision after testing, then config-selectable if more
> than one proves viable.

Replace with:

> Test plan: `D7_TEST_PLAN.md` (2026-12-07, design only, no code).
> Same golden fixture (GEN-140, with the planted same-name
> wrong-county distractor) and same 8 tasks T1–T8 run through all
> three architectures (GEN-094 pipeline, GEN-095 tool-calling,
> GEN-096 hybrid), 3 repeats each after a 1-repeat smoke run,
> D4 fixed to `priority` for the test (so the D10 decay in T7 is
> observable; the D4 default itself is still undecided).
> Pre-registered decision rule: eliminate any architecture with
> ≥1 false merge or ≥1 hallucinated fact; rank survivors by
> correct facts, then auditability, then LLM calls/task; winner
> needs a ≥2-correct-fact lead on average or the result is a tie
> and the architecture stays config-selectable. Decision after
> testing, recorded here with the date; the D7 result is
> conditional on the `priority` strategy and the configured model.

### SCRUM_TODO.md, GEN-097 — append to the acceptance criteria

Current acceptance (GEN-097): "same fixture family + same tasks
run through all three architectures; report compares correct
facts, false merges, auditability, LLM calls/cost, failure
modes; owner picks the winner (or config-selectable set) from
the report; decision is recorded in SPEC §21 with date."

Append: "Test design is `D7_TEST_PLAN.md` (§9 resolved as:
3 repeats after a 1-repeat smoke run; D4 fixed to `priority`;
no added task unless the owner adds one before the fixture
freezes)."

## What still needs the owner

1. Agree / change the three answers above (especially Q1's
   smoke-run addition and Q2's `priority`).
2. Say yes to folding the plan in as above — or no, and the plan
   stays a standalone `D7_TEST_PLAN.md`.
3. Optional Q3 addition (second distractor) — yes or no.

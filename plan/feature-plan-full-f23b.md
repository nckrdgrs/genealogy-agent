# Feature plan: the 34 agent loop improvements

- **Tag:** full-f23b
- **Date:** 2026-12-26
- **Based on:** main @ 1339fe5 (clean)
- **Status:** Ready
- **Base branch:** main
- **Run with:** the phases in order. Each step is one commit at least, named `[full-f23b] <step>: <what>`

> Self-contained: carry it out in order without the conversation that produced it. Tick a step only after its Verify check passes. If the code no longer matches a step, revise the plan first.

## Goal
Build every item of the improvement list that came with the evaluation of version 3.18.0: measure the loop, keep it running well, and make it search, read and reason better. Steps carry the item's number on that list.

**Done when:**
- [ ] Each of the 34 items has a commit of its own, with tests
- [ ] The full test suite and ruff pass, and a database made by 3.18.0 opens and keeps its undo history
- [ ] The app runs with no model, one model, or a model for every job, and none of the new settings is required

**Out of scope:**
- Running the benchmark with a real model, which needs the user's endpoint
- New dependencies, a full atlas of county boundaries, and DNA

## Start here
**Read first:** `agent.py` (the loop: `step`, `_consult`, `_compare`, `_rule`, `_all_jobs`), `proposals.py` (claims), `court.py` (rules of evidence and the judge), `llm.py` (`ModelClient`), `tests/conftest.py` (`World`, `FakeModel`).

**Setup:** Python 3.12, `pip install -r requirements.txt pytest pytest-xdist ruff`

**Commands:** test `python -m pytest -q -n auto`, lint `ruff check .`

## How the code works today
The agent takes one small step at a time: compare a reading with a person, read a page, interrogate, rule, advise, answer, or search. Python rules set the most a claim can reach; models only hold claims back. All state is in one SQLite file (`db.py` for format 1, `migrations.py` for every later format).

**Pattern to follow:** `judgetest.py` for a test that runs in the background, `strategy.py` for work a model does on a case, `questions.py` for pure functions over the database.

**Conventions:**
- Never edit an earlier migration. Add one at the end of `MIGRATIONS`. A new column on a table in `db.TRACKED` must also be given to remembered rows with `_remember`, or undo refuses.
- A new setting goes in `Settings`, `ENV_SETTINGS`, `.env.example`, `compose.yaml`, the README table and the Settings screen.
- Text for the user is plain and short. JavaScript sets text as text, never as HTML.
- The repository is public: tests and samples use made-up families only.

**Not read:** `inbox.py`, `gedcom.py`, `pasted.py`, `tree-graph.js`, because no step touches them.

## Approach
Each item is a small module of plain functions over the database, called from the loop at one place. Whatever a model suggests can aim searches or hold a claim back, but never lift a claim. That rule is what makes 3.18.0 safe, so every step keeps it.

**Considered instead:** one large "planner" model that drives the loop with tools. Rejected: it cannot be tested without a model, costs far more, and would move decisions out of the rules.

## Decisions
| Decision | Decided by | If wrong |
|---|---|---|
| Order: measure, run, search, read, reason, so that later phases can be measured and are cheaper to run | planner | Reorder; phases depend on earlier ones only where a step says so |
| The benchmark family is made up, because models remember famous families | planner | Swap the family in `benchmark.py` |
| Budget spreading is on by default; unspent days carry over | planner | `SPREAD_BUDGET=false` |
| Backup models, the small model and the second judge are all empty by default | planner | None: empty behaves as 3.18.0 |
| Screening, learning and payoff only reorder work. Nothing is dropped for good | planner | More searches than needed |
| State start dates only stop searches for official birth and death records, and only where no town or county kept them earlier | planner | Remove the state from the table |
| All phases go on one branch and one pull request until it is merged | project rules | Split by commit range |
| Self-review instead of a second reviewer | planner | Later steps find gaps, noted in the change log |

## Open questions
None that stop the work. The user is needed to run the benchmark with a real model.

## Action plan

### Phase 1: measure it
- [x] **1.1 (item 1)** Whole-loop benchmark: `benchmark.py` (new), `app.py`, `static/results.js` (new)
  - A made-up family of three generations with documented parents, saved records as text, and a `SavedRecords` connector that finds them by name. `run(settings, model, folder)` starts a separate `Agent` in a temporary folder with the parents hidden, steps it to the end, and scores each hidden parent: right, wrong or missed. `run_own` does the same with a copy of the user's database, hiding links the user approved and using readings already made. Model use is recorded and limited by the real database. `Benchmark` runs it in the background like `JudgeTest`. `GET/POST /api/benchmark`. A new screen "Results" under Agent.
  - Verify: `tests/test_benchmark.py`: a scripted clerk that reads the records exactly gets every parent right; with no records every parent is missed.
- [x] **1.2 (item 2)** Look-alike tests: the same module
  - Strangers planted beside the real records: another state, another birth year, a cousin in the same county, and a son named after his father. The score lists who got through and what stopped the others.
  - Verify: a credulous interrogator still lets no stranger into the tree by the rules alone, or the test names the ones it does.
- [x] **1.3 (item 3)** Learn from your decisions: `track.py` (new)
  - From proposals the user decided and the ruling that stood then: agreed or overruled, by judge and record type. `shaky(db, judge, record_type)` is true from 3 wrongly justified out of the last 10. Shown on Results. Step 5.6 uses `shaky`.
  - Verify: approve and deny in a test, counts match.
- [x] **1.4 (item 4)** Cost per proven link: `costs.py` (new), migration 13
  - `usage` gains `person_id` and `artifact_id`; new table `visit` (at, source, person_id) for requests to sources. `ActionLog.about()` tells who the current work is for. `summary(db)` gives requests and dollars per proven link, source and person.
  - Verify: a scripted run gives the expected totals; old usage rows count under "before this was tracked".

### Phase 2: run better
- [x] **2.1 (item 32)** Remember failures: `health.py`, migration 14, table `setback` (item, tries, until). Verify: a new `Agent` on the same database leaves set-aside work alone.
- [x] **2.2 (item 31)** Stuck-work alarm: `agent.alarms()`, shown among the warnings of `/api/home`. Fires when a step has run for longer than the model's timeout and an hour, when work is waiting but nothing succeeded for a day, or when a source has failed for three days. Verify: tests move the clock.
- [x] **2.3 (item 28)** Spread the monthly budget: `spread_budget` (`SPREAD_BUDGET`, default true). `ModelClient.check` allows (limit minus spent before today) divided by the days left, and raises `NotAvailable(later=True)` beyond it. The loop then waits for tomorrow instead of ruling without a judge. Verify: test on spending and on the loop waiting.
- [x] **2.4 (item 29)** Backup model for each job: `reading_backup`, `reasoning_backup`, `judge_backup`. `Agent._endpoint(purpose, private)` picks the first that is up and allowed. Privacy, price and limit checks are those of `ModelClient.check`. Verify: main model down, backup answers; hosted backup is not used for the living.
- [x] **2.5 (item 30)** Match the model to the job: `small_endpoint`. Interrogations the rules find easy (two or more points for, none against, relationship stated) go to it. Anything but a clear yes is asked again of the main model. Verify: test counts who was asked.
- [x] **2.6 (item 27)** Search and read at the same time: two threads, one for model work and one for sources. `_item` becomes per thread, `Health` and `Review` get locks. `step()` without arguments stays as it is, for tests. Verify: a slow model does not hold up a search.
- [x] **2.7 (item 33)** Weekly summary: `digest.py` (new), migration 15, table `digest`. Made on Mondays from the trail by plain code; on Home and Results. Verify: test over a week.
- [x] **2.8 (item 34)** Ask better questions: `asking.py` (new), `/api/ask`. Scores the missing family facts (whether someone has died, a birth date or place, a maiden name) by how many open cases each holds up, and asks one on Home, with "I don't know". Verify: test on a tree where one answer unlocks a line.

### Phase 3: search better
- [x] **3.1 (item 16)** Know which records exist: `coverage.py` (new): start of official birth and death records by state. Used in `_cleared`, and told to the case review. Verify: no search for an 1842 Ohio birth certificate, but a baptism is still sought.
- [x] **3.2 (item 17)** Historical places: `places.py` (new): states made from others, territories, renamed places, countries whose borders moved. Used in `matching` and for the state a source is searched in. Verify: an 1850 record of Virginia fits a tree that says West Virginia.
- [x] **3.3 (item 14)** Learn which sources pay off: `payoff.py` (new): by country or state, period and record type. Orders sources in `_all_jobs` and `_next_request`. Verify: a source with 12 fruitless searches goes after one that delivered.
- [x] **3.4 (item 15)** Spend effort where it counts: `_lines` favors cases with a probable claim on every other turn. Verify: both kinds get turns.
- [x] **3.5 (item 18)** Spellings learned from finds: `spellings.py` (new), used in `_all_jobs`. Verify: "Hawthorn" on a proven record is searched next.
- [x] **3.6 (item 19)** `follow()` for Open Archives, National Archives, UK National Archives, Digital Public Library, Internet Archive. Verify: a query for each.
- [x] **3.7 (item 20)** Look past the first page: `Connector.page`, `search.more` in migration 16, at most 3 pages. Verify: page 2 follows a full page 1.
- [ ] **3.8 (item 21)** Screen leads with the small model: `leads.screen`, `lead.screen` in migration 16. Unlikely ones go last. Needs 2.5. Verify: order changes, nothing is dropped.

### Phase 4: read better
- [ ] **4.1 (item 24)** Prompts by record type: `reading.RULES` and `guess`. Verify: a census title brings census rules.
- [ ] **4.2 (item 25)** Right pages first: `skim.py` (new), migration 17, `artifact.page_order`. Text layer first, then small images. Verify: page 40 of 50 is read first when it names the family, and all pages are read in the end.
- [ ] **4.3 (item 22)** Second look at doubtful words: `look.py` (new), migration 18, `reading.looks`, `record_person.at`. Zooms in on the part of the page. Verify: a doubtful name is corrected, the old one kept in the note.
- [ ] **4.4 (item 23)** Two readings compared: names and dates where the OCR text differs go to the same look, with both versions. Needs 4.3. Verify: only the differences are sent.
- [ ] **4.5 (item 26)** Learn from corrections: `corrections.py` (new), migration 19. Letters confused and fields often wrong are told to the reader, by kind of record. Never names. Verify: no name reaches the prompt.

### Phase 5: reason better
- [ ] **5.1 (item 5)** Research plan per case: `strategy.py`, migration 20, `case_review.theories`. Refreshed after every find. Verify: an earlier theory is carried, updated and shown.
- [ ] **5.2 (item 6)** Missing records as evidence: `absence.py` (new), `Connector.complete`. Told to the judge as light evidence. Verify: only when they should have been listed.
- [ ] **5.3 (item 11)** Weigh who gave the information: `reading.informant`, `record_person.role` in migration 21. A stranger's word on a death record is not direct proof. Verify: rules test.
- [ ] **5.4 (item 12)** Circular evidence: `copies.py` (new). Copies of one record count once. Verify: an index entry and its certificate are one.
- [ ] **5.5 (item 9)** Rival candidates: `candidates.py` (new). Each record of the name goes to one candidate; shown to the judge and on the case page. Verify: two men, five records.
- [ ] **5.6 (item 10)** Second opinion: `second_judge_endpoint`, `ruling.second` in migration 22. Asked when a ruling is thin, disputed or shaky by 1.3. The lower verdict stands. Verify: disagreement lowers, never raises.
- [ ] **5.7 (item 8)** Households across censuses: `households.py` (new). Matches families by names and ages. Verify: a family ten years apart fits, a neighbor's does not.
- [ ] **5.8 (item 7)** The people around them: `circle.py` (new). Needs 5.3. Those who recur support a match and are searched. Verify: one witness in two records.
- [ ] **5.9 (item 13)** Reopen old conclusions: `reopen.py` (new), migration 23, table `doubt`. Asks the user; never changes an approval alone. Verify: keep and reopen.

**Check for every phase:** all tests and ruff pass, README and version updated, pushed to the pull request.

## Risks
| Risk | Affects | Mitigation |
|---|---|---|
| Undo refuses after a column is added | `migrations.py` | `_remember`, and a test that upgrades a format 12 database with history |
| Two threads write at once | `agent.py`, `db.py` | Short `BEGIN IMMEDIATE` transactions with a 30 second wait, as the web threads already use |
| New rules demote claims that were justified | `court.py` | Only new facts, such as a named informant, can lower a claim |
| More model requests | `agent.py` | New requests need a model the user has set for them, or happen once per case |

## Rollback
Revert the commits. The database format goes up, so an older version refuses the file: restore the `before-format` backup the app makes in `data/backups`.

## Review
Self-checked, not independent. Every existing file and function named was looked up in the code at 1339fe5.

## Change log
- 2026-12-26: Plan created

# Research agent specification

**Status:** a design to build against, version 1.0, December 31, 2026. It says how the agent *should* work. It was written without reference to the current agent code, so it does not describe what the app does today.

"Must" marks a requirement. "Should" marks a strong default that can be broken for a stated reason. Numbers marked † are starting values to be tuned from test results; [section 21](#21-starting-values-to-tune) says how.

## Contents

1. [Purpose and scope](#1-purpose-and-scope)
2. [Principles](#2-principles)
3. [Terms](#3-terms)
4. [Architecture](#4-architecture)
5. [Data model](#5-data-model)
6. [Dates, names and places](#6-dates-names-and-places)
7. [Questions](#7-questions)
8. [The research loop](#8-the-research-loop)
9. [Tools](#9-tools)
10. [Model endpoint](#10-model-endpoint)
11. [Sources](#11-sources)
12. [Routing](#12-routing)
13. [Reading records](#13-reading-records)
14. [Matching people](#14-matching-people)
15. [Judging](#15-judging)
16. [Suggestions and review](#16-suggestions-and-review)
17. [Privacy and security](#17-privacy-and-security)
18. [Settings and limits](#18-settings-and-limits)
19. [Failures and logging](#19-failures-and-logging)
20. [Testing](#20-testing)
21. [Starting values to tune](#21-starting-values-to-tune)
22. [Build order](#22-build-order)
23. [Acceptance checklist](#23-acceptance-checklist)

## 1. Purpose and scope

The agent finds out who the unknown parents in a family tree were. It works unattended, uses whichever model the user configures, searches free sources chosen to suit each question, and presents its answers as suggestions. The user accepts or rejects each one.

**In scope for the first version**

- Questions of the form "who were the birth parents of this person?"
- Records from any country, limited only by the sources connected.
- Records the user imports: images, PDFs, text and family tree files.
- Continuous background work within set limits.

**Out of scope for the first version**

- Changing the tree without the user's acceptance.
- DNA evidence, living relatives and biographies.
- Finding birth, marriage or death details for their own sake. They are collected when they help a parent question.
- Adoptive, step and foster parents as answers. When a record shows one, the agent notes it, so that it is not mistaken for a birth parent.

**What success means:** in order, few wrong suggestions, then many right ones, then speed and cost. An unanswered question costs little. A wrong parent spoils all the work built on it.

## 2. Principles

1. **The model explores and code controls.** The model decides where to look and what evidence means. Code decides what counts as evidence, what is saved, what is allowed and when to stop.
2. **Safeguards are in code, never only in a prompt.** Every "must" here has to hold even if the model ignores its instructions.
3. **Models never supply facts.** Every fact comes from a quoted passage in a stored record.
4. **Records, claims and conclusions stay separate,** so that a mistaken identity can be undone without losing the evidence.
5. **A weaker model finds fewer answers, not more false ones.**
6. **"Not found" is recorded precisely.** Searching a complete index without a match is different from having nowhere to search.
7. **Only the user decides.** The agent suggests.
8. **Waiting never blocks.** A question that needs the user steps aside for the next one.

## 3. Terms

| Term | Meaning |
|---|---|
| Subject | The person whose parents are sought |
| Question | One subject and the search for their birth parents. It has two slots, one for each parent |
| Case file | Everything saved about a question: context, candidates, claims, searches and decisions |
| Source | A place that records come from, such as an archive's search service |
| Record | One stored item from a source, never altered after it is saved |
| Claim | One statement read in a record, with the exact quotation |
| Candidate | A person who might fill a parent slot |
| Evidence link | A claim joined to a candidate, as supporting or contradicting |
| Verdict | Proven, probable, possible or unresolved |
| Suggestion | One proposed parent link, waiting for the user |
| Run | One budgeted attempt at a question |

## 4. Architecture

```text
              +---------------------- Scheduler ----------------------+
              | picks a question, takes a lease, applies daily limits |
              +---------------------------+---------------------------+
                                          |
   Case file <----------------------> Research loop <------> Model endpoint
 (the only memory)                        |                  (researcher, reader,
                                          |                   image reader, judge)
                  +-----------------------+----------------------+
                  |                       |                      |
               Router                  Reader                  Judge
        context to sources      record to checked claims  evidence to verdict
                  |                                              |
             Connectors                                     Suggestions
        terms, pacing, storage                                   |
                                                       User accepts or rejects
                                                                 |
                                                             Family tree
```

| Part | Responsible for | Must not |
|---|---|---|
| Scheduler | Choosing work, leases, limits, reopening | Judge evidence |
| Research loop | Turns, tools, saving progress | Write to the tree |
| Router | Listing suitable sources, with reasons | Contact a source |
| Connectors | Searching and fetching within a source's terms | Interpret records |
| Reader | Turning a record into checked claims | Decide who a person is |
| Judge | Weighing the case, applying the verdict rules | Search |
| Review | Applying the user's decisions to the tree | Decide for the user |

**One agent, not a team.** One research loop holds the thread of an investigation. The judge is a separate model call with a clean context, because a researcher grows attached to its own theory.

**One process, one database.** A background worker in the app and SQLite are enough. Several questions may be researched in parallel only if the endpoint setting allows it.

### Fit with this project

- An accepted suggestion must change the tree through `db.change()`, so that it appears in History and can be undone. So must a suggested person shown in the tree.
- New tables that belong to the tree go in `TRACKED`. Format changes are new entries at the end of `MIGRATIONS`.
- Pages and API paths use full IDs.
- Screens use plain words: question, record, answer, search. Names in this document such as `evidence_link` are for the code only.
- Before building, compare each section with the existing code, reuse what already meets it and list only the differences.

## 5. Data model

Every row has a full, permanent ID and creation time. Text fields hold UTF-8. Times are UTC. The names are logical; the database may differ if the meaning is kept.

### Record layer

**`record`**: never edited after saving.

| Field | Notes |
|---|---|
| `source_id` | The source it came from |
| `source_ref` | The source's own identifier. Unique with `source_id` |
| `url`, `retrieved_at` | Where and when |
| `content_hash` | SHA-256 of the saved bytes |
| `media_type`, `file_path` | The original file |
| `record_type` | Such as `census`, `baptism`, `probate`, `obituary` |
| `event_date`, `event_place` | As in [section 6](#6-dates-names-and-places) |
| `form` | `original`, `image`, `transcription`, `index`, `catalog` or `user_tree` |
| `origin_id` | Groups records that descend from one original |
| `citation` | A full citation, ready to display |
| `ai_reading` | `allowed`, `local_only` or `barred`, copied from the source's terms |

If a source changes an item, save a new record that points to the old one.

**`transcript`**: a reading of a record. Fields: `record_id`, `version`, `text`, `method` (`source`, `pdf_text`, `ocr`, `model`, `user`), `language`, `confidence`, `replaces_id`. A correction by the user is a new version and outranks every other method.

### Claim layer

**`claim`**

| Field | Notes |
|---|---|
| `record_id`, `transcript_id` | What was read |
| `quote`, `start`, `end` | The exact passage and its position in the transcript |
| `person_label` | The person as the record names them, such as "John, line 4" |
| `fact_type` | From a fixed list: `name`, `sex`, `age`, `birth`, `baptism`, `marriage`, `death`, `burial`, `residence`, `occupation`, `religion`, `origin`, `relationship`, `other` |
| `value` | Structured, by fact type |
| `related_label`, `relationship` | For relationships, such as `child_of` |
| `directness` | `stated` or `inferred` |
| `informant` | `self`, `parent`, `spouse`, `child`, `official`, `other` or `unknown` |
| `reading_quality` | `clear`, `uncertain` or `disputed` |
| `status` | `active`, `superseded` or `rejected_by_user` |

A claim says what the record says. It never says which person in the tree is meant.

### Case layer

**`question`**: `subject_id`, `state`, `priority`, `context` (JSON), `input_hash`, `runs_used`, `lease_until`, `last_worked_at`, `reopen_reason`, `depends_on_suggestion_id`.

**`candidate`**: `question_id`, `slot` (`father`, `mother` or `unknown`), `tree_person_id` (if already in the tree), `description` (JSON of names, dates and places, each naming its claims), `state` (`active`, `excluded`, `rejected` or `accepted`), `state_reason`.

**`identity_link`**: the judgment that a person in a record is the subject or a candidate. Fields: `record_id`, `person_label`, `target_type`, `target_id`, `level` (`strong`, `moderate`, `weak` or `excluded`), `comparison` (JSON), `rules_version`.

**`evidence_link`**: `candidate_id`, `claim_id`, `direction` (`supports` or `contradicts`), `reason`, `explained_by` (for a contradiction that has been resolved: the claims and the reason).

**`search_log`**: `question_id`, `source_id`, `query` (JSON), `query_hash`, `coverage` (JSON), `outcome`, `result_count`, `results_read`, `error`, `run_id`. The outcome is one of:

| Outcome | Meaning | Counts as evidence of absence? |
|---|---|---|
| `found` | Results were returned | No |
| `nothing_matched` | The search worked and matched nothing | Only if coverage is complete, see [section 15](#15-judging) |
| `not_covered` | The source does not hold this place, time or type | No |
| `failed` | The source did not answer properly | No, and it is retried |
| `barred` | The source's terms do not allow this | No |

**`verdict`**: `question_id`, `candidate_id`, `slot`, `level`, `checks` (JSON of each rule and its result), `argument_for`, `argument_against`, `not_searched`, `model_id`, `rules_version`, `evidence_hash`.

**`suggestion`**: `question_id`, `verdict_id`, `subject_id`, `slot`, `candidate_id`, `state` (`waiting`, `accepted`, `rejected`, `not_sure`, `withdrawn`), `depends_on_suggestion_id`, `decided_at`, `reason_code`, `reason_text`, `evidence_hash`.

**`record_request`**: a record the user is asked to find. Fields: `question_id`, `what`, `why`, `where_to_look`, `prepared_url`, `state` (`waiting`, `supplied`, `not_available`, `dismissed`).

**`run`** and **`run_step`**: see [section 19](#19-failures-and-logging).

### Rules that always hold

- A claim cannot exist without a quotation that its transcript contains.
- An evidence link cannot exist without a claim.
- A suggestion cannot exist without a verdict of proven or probable.
- `evidence_hash` covers the active claims, identity levels and evidence links used. If they change, the verdict is out of date and must be redone.
- Research code has no way to write accepted facts.

## 6. Dates, names and places

### Dates

Keep the original wording beside a structured range:

```json
{"text": "abt 1842", "earliest": "1840-01-01", "latest": "1844-12-31",
 "kind": "about", "calendar": "gregorian", "basis": "stated"}
```

- `kind` is `exact`, `about`, `before`, `after`, `between` or `calculated`.
- "About" means two years either side†. A date calculated from an age allows for the birthday and for the error usual in that record type: two years in a census†, five in a death record or gravestone†.
- `before` and `after` may leave one end empty.
- Record the calendar. Convert Julian and French Republican dates for comparison but keep the original. For dates written under a year that began in March, keep both possible years.
- Compare ranges, never midpoints. Two dates conflict only when their ranges do not overlap.

### Names

- Keep the name exactly as written. Hold given names, surname, prefixes, patronymic, birth surname and married surname separately where known.
- Produce search variants from spelling, phonetics, short forms, translations (Johannes, John, Jan), initials, transliteration, and patronymic or farm-name customs that suit the place and period.
- Give each variant its reason. Limit a search to eight variants†, most likely first.
- Never assume that a child shares a parent's surname, that a woman's recorded surname is her birth surname, or that a surname is fixed where patronymics were used.

### Places

A place has a stable ID, coordinates, names by language and period, and parent jurisdictions, each with start and end dates. It also has the *record holder today*, which may be in another country.

For Posen in 1880, jurisdiction then is the Prussian Province of Posen; the place is now Poznań, Poland. The router needs both.

If a name fits several places, keep each as a possibility, with its reason. Settle on one only when a claim supports it. "Springfield" without a state is a search over possibilities, not a guess.

## 7. Questions

### Where questions come from

Code creates a question when a person in the tree has an empty parent slot, is not marked by the user as finished, may be researched under [section 17](#17-privacy-and-security), and has at least a name and one date, place or relative. There is one open question for each subject.

A missing first detail does not create a question. It creates a request to the user.

### States

| State | Meaning | Leaves when |
|---|---|---|
| `open` | Ready to be worked on | The scheduler picks it |
| `working` | A run holds the lease | The run ends or the lease expires |
| `suggested` | A suggestion awaits the user | The user decides, or it is withdrawn |
| `held` | An answer is ready but the queue is full | There is room in the queue |
| `waiting_record` | The next useful step needs the user | The record arrives, or the user says it is not available |
| `unresolved` | Nothing useful is left to try | Something relevant changes |
| `failed` | Repeated technical failure | The cause is fixed, or the user retries |
| `paused` | The user stopped it | The user resumes it |
| `answered` | Both slots are accepted, or the user closed it | An acceptance is undone |

If one parent is suggested and the other is unknown, the question stays `open` for the empty slot, with the first suggestion already waiting. It becomes `suggested` only when no useful work is left on the other slot.

### Choosing the next question

```text
priority = value × chance ÷ cost

value   = 1 ÷ generations from the tree's starting person
          (doubled† if the user marked it as important)
chance  = best available routing score, from 0 to 1, halved† for each earlier run
          that produced no new claim
cost    = 1 + expected searches ÷ 10
```

One pick in five† goes to the open question left alone longest, so that difficult lines are not starved. A person's own request to "research this now" goes first.

### Reopening

`input_hash` covers what the research depended on: the known facts about the subject and close relatives, records available, user decisions, source profiles and rules version. The scheduler must not run a question in `unresolved` again while the hash is unchanged. This is what stops an unattended agent from repeating itself.

| Change | Effect |
|---|---|
| New record naming the subject or a close relative | Reopen |
| New or corrected fact about them | Reopen |
| New source, or wider coverage, that suits the context | Reopen |
| A different model with a higher qualification | Reopen gradually, by priority |
| A source that had failed works again | Reopen questions with a failed search there |
| Time alone | Do not reopen, except where a source profile says that it adds records regularly |

## 8. The research loop

### One run

```text
take the lease on the question
check that the subject may be researched and that limits allow a run
load the case file and work out the context
while the run has budget:
    shortlist = router(context, searches already made)
    if nothing useful is left: stop
    send the model a compact view of the case, the shortlist and the tools
    check its tool call, carry it out, save the result
    if a new claim changes the context: work the context out again
    if an answer seems supported, or the model calls finish: stop
judge the case
set the state, file or hold a suggestion, or ask for a record
release the lease
```

### The case file is the memory

The model must not depend on a growing chat. Each turn is built afresh from:

1. The rules and tools, always the same.
2. The subject: known facts, each marked `known`, `suggested` or `guessed`.
3. The candidates, with the evidence for and against each.
4. Searches made, with outcomes, in one line each.
5. The source shortlist, with reasons.
6. Unread results and the latest tool result.
7. The budget left.

If this does not fit, shorten in this order: older search lines, excluded candidates, weaker claims. Never drop evidence against the leading candidate. Tell the model what was left out and which tool shows it.

### How the model should research

The instructions ask it to:

- Keep at least two explanations open while the evidence allows it.
- Prefer the search most likely to *separate* candidates over one that only confirms the favorite.
- Look for the subject's own records first, then siblings, spouses, witnesses, neighbors and children.
- Work out the place before the parents when the place is unknown.
- Try reasonable variants before deciding that a source has nothing.
- Look for reasons that the leading candidate is wrong, such as a death in childhood or another person of the same name nearby.

### When a run stops

| Reason | Definition | Next state |
|---|---|---|
| Answer | Judge returns proven or probable | `suggested` or `held` |
| Exhausted | Every source scoring 0.4† or more has been searched with the main variants, and no promising result is unread | `waiting_record` if a useful record can be named, otherwise `unresolved` |
| No progress | Six† searches in a row gave no new relevant claim | The judge runs, then as for exhausted, but `open` if good sources remain |
| Budget | A run limit was reached | `open` |
| Daily limit | A daily limit was reached | `open`, resumed when the limit resets |
| Technical | See [section 19](#19-failures-and-logging) | `open`, or `failed` after three runs |

After five† runs without an answer, a question becomes `unresolved` even if minor sources remain. The case file says what they are.

## 9. Tools

### Common rules

- Every tool has a JSON Schema with no unknown fields allowed. Code checks each call before anything happens.
- Tools take IDs from the case, never web addresses, file paths or SQL.
- Every call is saved with its result. Repeating an identical call returns the saved result and says so.
- A call that would change data carries a key made from the run and step, so that a retry cannot save it twice.
- Results are at most 6,000 characters†, with `next_cursor` for the rest.

Every result has the same outer form:

```json
{"ok": true, "data": {}, "notes": [], "next_cursor": null,
 "budget": {"turns_left": 18, "searches_left": 11}}
```

```json
{"ok": false, "error": {"code": "quote_not_found",
 "message": "The quotation is not in this record. Copy it exactly.",
 "retryable": true}}
```

Error codes: `invalid_input`, `not_found`, `not_allowed`, `not_covered`, `already_done`, `quote_not_found`, `value_not_in_quote`, `source_failed`, `rate_limited`, `budget_spent`, `private_person`.

### Tools that read

| Tool | Input | Returns |
|---|---|---|
| `get_case` | `section` (`subject`, `candidates`, `claims`, `searches`), `cursor` | That part of the case file |
| `get_person` | `person_id` | Known facts and close relatives, limited by the privacy rules |
| `list_sources` | Optional `place_id`, `years`, `record_type`, `reason` | A fresh shortlist, with scores, reasons and access |
| `find_place` | `name`, `year`, `within` | Matching places with their history |
| `read_record` | `record_id`, `cursor` | Transcript, citation, form and reading quality |

### Tools that act

| Tool | Input | Effect |
|---|---|---|
| `search` | `source_id`, `given`, `surname`, `variants`, `birth_years`, `event_years`, `place_id`, `record_type`, `relatives`, `keywords`, `purpose` | Searches, logs it and returns summaries with result IDs |
| `fetch_record` | `result_id` | Saves the record and has it read |
| `add_claim` | `record_id`, `quote`, `person_label`, `fact_type`, `value`, `relationship`, `related_label` | Checks and saves a claim |
| `compare_person` | `record_id`, `person_label`, `target_id` | Runs the comparison in [section 14](#14-matching-people) and saves the level |
| `add_candidate` | `slot`, `claim_ids`, `tree_person_id` | Opens a candidate based on claims |
| `link_evidence` | `candidate_id`, `claim_id`, `direction`, `reason` | Joins a claim to a candidate |
| `exclude_candidate` | `candidate_id`, `claim_ids`, `reason` | Excludes a candidate, with evidence |
| `suggest_context` | `kind`, `value`, `claim_ids` | Adds a clue such as a place of origin. Marked `guessed` if no claim is given |
| `request_record` | `what`, `why`, `where_to_look`, `source_id` | Prepares a request to the user |
| `finish` | `outcome` (`answer`, `needs_record`, `unresolved`), `candidate_ids`, `reasoning`, `not_searched` | Ends the research and calls the judge |

`finish` with `answer` does not create a suggestion. Only the verdict rules do.

Example search:

```json
{"source_id": "openarch", "given": "Pieter", "surname": "Voorbeeld",
 "variants": ["Petrus Voorbeeld"], "event_years": [1840, 1844],
 "record_type": "birth", "relatives": [],
 "purpose": "Find a birth record that names both parents"}
```

`purpose` is required. It appears in the activity log, so that the user can follow the research.

## 10. Model endpoint

### Connection

The agent must work with any endpoint that offers the OpenAI-compatible `POST /v1/chat/completions` format, on the same computer or elsewhere. One small adapter hides the format from the rest of the agent, so that others can be added.

The adapter must:

- Take a base URL, optional key, model name, context size, timeout and number of parallel requests.
- Work when the endpoint does not list models, report token use, stream or support a strict JSON mode.
- Estimate tokens at one for every three characters† when use is not reported.
- Support native tool calls, and otherwise ask for the same call as plain JSON.
- Remove reasoning text before parsing, and never treat it as an answer.
- Allow one repair attempt after invalid output, quoting the error, then count the turn as failed.
- Never switch to another endpoint unless the user set it as a fallback, and **never from a local endpoint to a remote one** on its own.

### Local or remote

The user states which one an endpoint is. A URL does not reliably show it: a local address can forward to a hosted service. The default is `remote`, which applies the stricter privacy rules.

### Roles

| Role | Work |
|---|---|
| Researcher | Chooses searches and builds the case |
| Reader | Turns text into claims |
| Image reader | Transcribes images and handwriting |
| Judge | Argues against the leading candidate and weighs the evidence |

All use the main model unless the user sets another. The judge may be the same model but must have a clean context, without the researcher's reasoning.

### Qualification

When an endpoint or model is added or changed, the agent tests it with built-in, invented material and assigns each role a result. Until then it does no research. The test is run again when the model name or reported version changes, and on request.

| Mode | The model must | What the agent does |
|---|---|---|
| Full | Make 95%† valid tool calls in 40, finish 8 of 10† short cases with no false answer, and have 32,000† tokens of usable context | The model chooses searches and tools |
| Guided | Return 98%† valid JSON after one repair and have 16,000† tokens | Code offers up to six numbered steps and the model picks one, with a reason |
| Reader | Quote exactly 95%† of the time, get 90%† of fields right and have 8,000† tokens | Code takes the top-ranked step each time; the model only extracts claims |
| Not usable | Fails the reader test | No research. The user is told which test failed |

Full and Guided models must also pass the reader test. Context size is tested with facts placed at the start, middle and end, because the configured size is not always the usable one.

**Judge qualification:** 20† prepared cases, no wrong "proven", and at least 85%† correct levels. If no configured model qualifies, code alone decides: only the direct route in [section 15](#15-judging) can lead to a suggestion, and never above probable.

The same tools, checks, case file and verdict rules apply in every mode.

### Settings for a request

Use a temperature of 0 where supported. Do not assume that this makes results repeatable. Save the model name and prompt version with each step.

## 11. Sources

### Types of access

| Access | How it works | The agent may |
|---|---|---|
| `api` | An open service or bulk data that allows programs | Search and fetch |
| `assisted` | Free to view, but programs are barred or need approval | Prepare a search for the user to open |
| `import` | Files supplied by the user | Read them |

"Free" means that the user pays nothing. A free key is acceptable, and the source stays off until it is entered. The source's terms decide the access type, not whether it is technically possible. The agent must never get around a login, CAPTCHA, block or `robots.txt`.

### Source profile

Each source is described in a data file. Adding one needs a profile, a connector for `api` access, and tests. The agent itself does not change.

```toml
id = "openarch"
name = "Open Archives"
access = "api"
ai_reading = "allowed"      # allowed, local_only or barred
terms_url = "https://www.openarch.nl/"
terms_checked = "2026-12-31"
needs_key = false
languages = ["nl"]
requests_per_minute = 30
adds_records = "regularly"

[[coverage]]
place = "Netherlands"
record_types = ["birth", "marriage", "death"]
from_year = 1811
to_year = 1940
completeness = "partial"    # complete, substantial, partial or unknown
form = "index"
names_parents = "usually"   # always, usually, sometimes or never
basis = "Example values. Confirm against the source before use."
```

Every statement about coverage needs a `basis`. If completeness is not documented, it is `unknown`. A profile whose terms were last checked more than 12 months† ago is shown to the user as due for checking.

### Connector contract

```python
class Connector(Protocol):
    source_id: str
    def check(self) -> SourceStatus: ...
    def search(self, query: SearchQuery, cursor: str | None) -> SearchPage: ...
    def fetch(self, result: SearchResult) -> FetchedRecord: ...
    def user_search_url(self, query: SearchQuery) -> str | None: ...
```

A connector must:

- Report which parts of a query it could not use. A search that dropped the birth year must say so.
- Distinguish "no results" from an error page, a changed format or a partial answer.
- Obey the source's pace, `Retry-After` and terms.
- Contact only the hosts listed in its profile, including after redirects.
- Save the original bytes, reference and citation.
- Identify the program without personal details about the user.

### First sources

| Source | Access | Use | Notes, December 31, 2026 |
|---|---|---|---|
| Imported files | `import` | Everything | Always available |
| [Open Archives](https://www.openarch.nl/) | `api` | Dutch civil and church indexes | Search answered without a key |
| [Library of Congress](https://www.loc.gov/) | `api` | US newspapers and books | Test request did not complete. Check before building |
| [UK National Archives Discovery](https://discovery.nationalarchives.gov.uk/) | `api` | Catalog entries that say where records are | Search answered. Mostly descriptions, not the records |
| [Digital Public Library of America](https://dp.la/) | `api` | US local collections | Needs a free key |
| [Wikidata](https://www.wikidata.org/) | `api` | Places and well-known people | Limits requests: the test request was refused as too many |
| FamilySearch, FreeBMD, Find a Grave | `assisted` | Vital records, census, burials | Confirm current terms before setting up |

The list is a beginning, not a limit. Free open services are strong for newspapers, books and catalogs, but uneven for the vital, census and church records that most often name parents. For many places the agent will depend on assisted searches and imports, and must say so.

## 12. Routing

No country is built into the agent. The router is code, works from data, and gives a reason for every choice.

### Step 1: work out the context

Collect places, years, event types, relatives, names, religion, occupation, language, military service and migration from the case file. Mark each as `known`, `suggested` or `guessed`. Never derive religion, ethnicity or origin from a surname alone, except as a guess that adds sources and removes none.

### Step 2: place it in its time

Turn each place into its jurisdiction in the years concerned, the holder of its records today, and its names in the relevant languages.

### Step 3: list the records that should exist

A second set of data files describes record keeping:

```toml
place = "Ohio, United States"
record_type = "birth"
from_date = "1908-12-20"
to_date = ""
level = "state"
names_parents = "usually"
note = "Statewide registration. Counties kept births from 1867, and a few from 1856."
basis = "https://ohiohistory.libguides.com/vital"
```

This lets the agent see that a birth in Ohio in 1842 calls for census, probate, land, church and newspaper records, while one in the Netherlands in 1842 calls for civil registration.

If the files have a gap, the model may propose a kind of record to look for. It is marked `unverified`, can lead to a search or a request, and cannot count as proof that a record exists or is missing. The user may confirm it into the files.

### Step 4: filter

Remove sources that do not cover the place, years or record type; that are switched off, missing a key or failing; or that already ran the same search successfully. Assisted sources stay on a separate list, for requests.

### Step 5: rank

```text
score = 0.35† × likely to name the parents
      + 0.25† × likely to separate the current candidates
      + 0.20† × completeness for this place and time
      + 0.10† × past success, (useful + 1) ÷ (searches + 2)
      + 0.10† × low cost in time and requests
```

Each part is from 0 to 1. Multiply by 0.8† for a context that is only `suggested` and 0.5† for one that is `guessed`. Past success is counted for similar questions: the same region, period and record type.

### Step 6: offer a shortlist

Give the model at most eight† sources, each with its score, reason and coverage. Always include one for the strongest rival explanation, if there is one. The model may ask for a different place or record type through `list_sources`, with a reason.

### Step 7: route again

Work the context out again after each new claim about a place, date, name or relative. If an obituary calls the subject a "native of County Cork", Irish sources join the list. The earlier location stays active until the new one is supported by a second independent claim or by a strongly matched original record.

### Special cases

| Situation | Behavior |
|---|---|
| Place unknown | Broad sources and relatives' records first, looking for a place |
| Immigrant with unknown origin | Records in the destination country first: naturalization, passenger lists, church, obituaries |
| Ambiguous place | Search each possibility in order of support |
| Border or name change | Search under every name and holder that applied |
| No suitable source | Say "not searchable here" and name the record needed. Never say "not found" |
| Records known to be destroyed | Say so, with the basis, and go to substitutes |

## 13. Reading records

### Steps

1. Take text supplied by the source, or in the PDF, if it is usable.
2. Otherwise use OCR for print and the image reader for handwriting.
3. Read handwriting twice, separately. If the readings differ in a name, date or relationship, mark the passage `disputed`.
4. Extract claims from the transcript.
5. Check each claim in code.
6. Have a second, separate model call confirm that the quotation supports any claim about a relationship.

### Checking a claim

A claim is refused unless all of these pass:

- **The quotation is in the transcript.** Compare after normalizing Unicode, runs of spaces, and hyphens at line ends. Do not normalize spelling, letters or numbers. The quotation must have at least three words, or be a complete table cell.
- **The position is certain.** If the passage occurs more than once, the claim must say which.
- **The value comes from the quotation.** Code must find the names and numbers of the value in the quoted text. A calculated value names the claims it was calculated from.
- **The person is the right one.** For a table, the quotation must come from that person's row, and the column heading is saved with it.
- **The kind of record allows it.** Example: the 1850 US census lists the people in a household but not how they were related. A relationship from it is `inferred`, never `stated`.

An exact quotation shows only that the words are there. It does not show that the reading was right, that the record is true, or that the person is the subject. Those are separate checks.

### Difficult material

| Case | Rule |
|---|---|
| Poor OCR | Keep the text as read. Suggested corrections are notes, not replacements |
| Disputed reading | The claim can guide research but cannot support proven or probable |
| Translation | Quote the original language. Show the translation beside it, marked as such |
| Long records | Read in overlapping parts, and remove repeats by position |
| Record barred from AI | No model receives it. The user can enter what it says, which becomes a transcript by `user`; the source's terms still apply to the image |
| Corrected transcript | Check its claims again and mark affected verdicts out of date |

## 14. Matching people

This decides whether a person in a record is the subject or a candidate. It is the hardest step, and same-name mistakes start here.

Code compares each feature. The model may explain a difference but cannot change a result.

| Feature | Agrees | Conflicts | Impossible |
|---|---|---|---|
| Name | Same, or a known variant | Different with no known reason | Never |
| Birth date | Ranges overlap | Up to five years† outside | Exact, reliable dates that cannot both be true |
| Place | Same, or a jurisdiction containing it | Elsewhere with no known move | In two distant places on one day |
| Sex | Same | Different | Never; may be a recording error |
| Relatives | A named relative matches in name and role | A different relative in the same role | Never; remarriage and death are possible |
| Occupation, religion, address | Same or closely related | Rarely counts against | Never |
| Life events | Fit the order of a life | Unusual | An act after a reliable date of death |

A missing feature is `unknown`. It never counts as agreement.

### Levels

- **Strong:** the name agrees, there is no impossible feature or unexplained conflict, and at least two features that *distinguish* the person agree. No other known person fits as well.
- **Moderate:** the name agrees, nothing is impossible, and one distinguishing feature agrees.
- **Weak:** only common features agree, or a conflict is unexplained.
- **Excluded:** a feature is impossible.

A feature distinguishes if few others nearby would share it: an exact date, a named spouse or child, a town, a farm or street, a rare occupation. A common name, a county or an approximate age does not. If the frequency of a name is unknown, treat it as common.

**Rival check:** before giving `strong`, look in the same results for others of similar name, age and place. Record who was considered. If the rival check could not be made, the highest level is `moderate`.

**No circular proof.** The relationship being asked about cannot be used to match the person. If a record is accepted as the subject's because the father is Henry, it cannot then prove that the father was Henry.

## 15. Judging

### Procedure

1. Code runs the hard checks.
2. The judge receives the subject, all candidates, claims with quotations, contradictions and the search log. Candidates are in random order, and the researcher's preference is not shown.
3. It must first argue that the leading candidate is wrong, then weigh the case, citing claim IDs.
4. Code rejects any argument that cites a claim not in the case.
5. Code applies the verdict rules. The final level is the *lower* of the judge's level and the one the rules allow.

### Hard checks

| Check | Result |
|---|---|
| Parent born after the child, or mother died before the birth | Impossible: exclude |
| Father died more than 300 days before the birth | Impossible: exclude |
| Mother under 15 or over 50, father under 15 or over 75 at the birth† | Unusual: needs an explanation |
| Siblings born too close together to have one mother | Unusual: look for two families |
| Candidate is a descendant of the subject | Impossible: exclude |
| Candidate already in the tree under another entry | Suggest the existing person, not a new one |

"Impossible" applies only when the dates are reliable and their whole ranges make it so. Otherwise the result is a conflict.

### Independent sources

Records count as independent only if they do not descend from one original or one informant's single statement. An index and its image are one source. So are five online trees with the same wording. Code groups records by `origin_id`, by matching text and by stated source. **If independence cannot be shown, count them as one.**

Trees made by users give leads. They never count toward proven or probable.

### Verdict rules

All levels above possible need at least one support that is not a disputed reading, no failed hard check and no unexplained contradiction from a reliable record.

| Level | Rules |
|---|---|
| **Proven, direct route** | A record states the relationship. The subject and the candidate are both matched `strong`. A second independent record supports it, stated or inferred. The record is an original, an image, or a transcription checked against one |
| **Proven, indirect route** | At least three independent records support it together, one of them from the subject's childhood or the candidate's estate. Both people are matched `strong`. Every rival is excluded with evidence. The judge finds no other reasonable explanation |
| **Probable** | One record states the relationship, or at least two independent records support it. Both people are matched at least `moderate`, one of them `strong`. No rival has equal support |
| **Possible** | Some support, but a rule for probable is not met |
| **Unresolved** | No candidate has useful support, or rivals are equal |

Proven also needs a **reasonable search**: every connected source scoring 0.6† or more was searched successfully with the main variants, and any better record that is not available is named.

Show the level and the reasons for it. Do not show a percentage: a model's stated confidence is not a measured probability.

### Contradictions

Each contradiction must be explained by a claim, such as a second marriage, or by a known weakness of that type of record, such as an age in a census. "Probably an error" is not an explanation. A contradiction with something the user entered always goes to the user, as a conflict beside the suggestion.

### Evidence of absence

A search with no match counts against a candidate only if coverage is `complete` for the place, years and type, the main variants were tried, the search worked fully, and the person should have been there. It can never make a parent proven by itself.

### Worked example

Invented: John Sample, born about 1842 in Ohio.

| Evidence | What it gives |
|---|---|
| 1850 census: John Sample, 8, in the household of Henry Sample | `inferred` support for Henry. The relationship is not stated |
| Two other John Samples aged 7 to 9 in nearby counties | Rivals to exclude |
| Henry's will, 1871, names "my son John, now of Iowa" | `stated` support, once the residence in Iowa matches the subject |
| John's Iowa marriage record names no parents | Supports the move, not the parent |

With the census alone, the verdict is *possible*. With the will and a `strong` match through Iowa, Henry may be *proven* if the search was reasonable and the rivals are explained. Henry's wife in 1850 is only a *possible* mother: she may be a later wife.

## 16. Suggestions and review

### What becomes a suggestion

Only proven and probable verdicts. A possible answer stays in the case file, visible to anyone who opens the question. Each suggestion covers one parent link, so that a father can be accepted and a mother rejected.

### What it shows

1. The proposed link in one sentence, and its level.
2. **"How we know this is the right person"**: the features that match, those that differ and the others of the same name who were considered.
3. Each piece of evidence, with its quotation, citation and image.
4. The evidence against it, given equal prominence.
5. What was not searched, and why.
6. Whether it depends on another suggestion.

### What the user can do

| Action | Effect |
|---|---|
| Accept | The link and new person enter the tree through one change that can be undone. Dependent questions become ordinary ones |
| Reject | Stays out of the tree. The candidate is marked rejected for this question |
| Not sure | The question reopens, aimed at the record most likely to settle it |
| Undo | Reverses the decision, including a rejection |

A rejection may have a reason. It is never required.

| Reason | Effect on later research |
|---|---|
| Wrong person | The identity link is rejected and is not used again |
| Wrong relationship | The records may be used, but not for this link |
| Record misread | The claim is withdrawn and the record is read again |
| Not enough evidence | The candidate stays under research |
| I know otherwise | The user is asked for the fact, which is then known |

A rejected link returns only if there is a new independent claim for it, not a rewording or another copy. It must then show the earlier rejection and what is new.

### The queue

- At most 20† suggestions wait at once. When full, finished answers are `held`, and the agent works on strengthening waiting ones and on reading imported records.
- Order by how much research each decision allows, then by level. Do not file many at once from one family line.
- Never offer "accept all".
- Never accept by default or after a delay.

### Building on suggestions

The agent may research the parents of a *suggested* person, one generation ahead. It must not go further until the user accepts the first.

- A dependent suggestion is marked, and cannot be accepted before the one it depends on.
- A suggested person may appear in the tree, clearly marked. They are left out of exports, counts of known people and evidence for other questions.
- If the first suggestion is rejected or withdrawn, its unreviewed dependents are withdrawn and their case files kept.
- If the user undoes an acceptance, facts already accepted further up are **not** deleted. They may still be true of that person. They are listed for checking, since they may no longer belong to this family.

### Learning from decisions

Rejections must not change the verdict rules. They may lower the rank of a source, and they show when the agent needs to be stricter.

If, in the last 50† decisions for one model or source, at least 20† were made and more than 25%† were rejected as wrong, only proven answers from it become suggestions. The user is told, and can reset this. Acceptances are not taken as proof of accuracy, since people can accept a plausible mistake.

### Requests for records

A request names the exact record, why it would help, where it probably is, and a link to a prepared search if possible. Show at most five† at once, ranked by how much each would settle. "Not available" is a useful answer: it is saved and not asked again.

## 17. Privacy and security

### People who may be living

A person may be living if there is no evidence of death and they were born less than 110 years† ago. With no birth date, estimate from relatives. **If that is not possible, treat them as living.**

Unless the user allows it for that person:

- They are not a subject, and their details are not put in a search.
- They are not sent to a remote model. Where a relationship matters, use a neutral label such as "Person 1", without dates or places.
- An imported record that names them, or is less than 100 years† old and names people of unknown status, is not sent to a remote model.
- They do not appear in the logs.

A local model may be given these details. Search queries leave the computer whichever model is used.

### What leaves the computer

The user can see, for each run, which hosts were contacted and what kinds of detail were sent. Searches send only the fields needed. The agent never uploads the family tree.

### Text from outside is not trusted

A record, web page or file may contain text written to mislead a model. Therefore:

- Outside text is clearly marked as data in every prompt.
- The model has no tool that opens an address, runs code, reads files, changes settings, sends messages or accepts a suggestion.
- Links in records are not followed. Connectors build addresses from checked fields.
- Text is shown as text, never as HTML.
- Files have limits on size, pages and unpacked size, and are parsed defensively.

### Keys

Keys are stored with the app's other secrets, sent only to the endpoint or source they belong to, and removed from logs and errors.

## 18. Settings and limits

| Setting | Default | Meaning |
|---|---|---|
| Agent on | Off until a model qualifies | Main switch. Pausing takes effect after the current step |
| Working hours | Always | When background work may run |
| Endpoint | None | Base URL, key, model, context, timeout, parallel requests |
| Endpoint location | Remote | Local or remote |
| Models for roles | Main model | Reader, image reader, judge |
| Turns in a run | 30† | Model turns |
| Searches in a run | 20† | Calls to `search` |
| Records in a run | 40† | Records fetched |
| Time for a run | 60 minutes† | Clock time |
| Runs for a question | 5† | Before it becomes unresolved |
| Daily tokens | 2,000,000† | All roles together. Zero means no limit |
| Daily searches | 500† | All sources together, beside each source's own limit |
| Suggestions waiting | 20† | Queue size |
| Record requests shown | 5† | At once |
| Generations ahead | 1 | 0 or 1 |
| Living-person age | 110† | Years |
| Each source | On if it needs no key | Switch and key |

Limits are checked before a call, with an estimate, and corrected after it. They survive a restart. A run keeps enough budget back for the judge.

## 19. Failures and logging

### Failures

| Failure | Response |
|---|---|
| App stops during a run | The lease expires after 10 minutes† without a sign of life. The next run continues from the last saved step |
| Endpoint not reachable | Retry three times with growing delays. Then pause the agent, tell the user and check again every 10 minutes†. The question is not marked failed |
| Endpoint refuses the key | Pause and tell the user. Do not retry |
| Invalid model output | One repair. After three failed turns in a row, end the run. After three such runs, test the model again |
| Context too long | Build a shorter view and retry once |
| Source rate limit | Wait as told and use other sources |
| Source changed or failing | After five† failures, switch it off for a day and tell the user. Log the searches as `failed` |
| Disk or database error | Stop at once, keeping saved work |
| Model refuses a record | Mark it unread by that model and continue |

A failure must never be saved as "nothing found".

### Logging

**`run`**: question, start and end, reason for stopping, mode, models, versions, and totals for tokens, searches and time.

**`run_step`**: run, number, kind, input hash, tool call, result reference, tokens, duration and error.

It must be possible to replay a run from its saved steps without calling a model or a source. Full prompts are kept for 30 days† and are held only on the computer. Steps and claims are kept as long as the question.

### What the user sees

- What the agent is doing now, in one sentence.
- For each question: what was searched, what was found and what is missing.
- Why each suggestion was made.
- Use against the daily limits.
- Anything that has stopped work, and how to fix it.

## 20. Testing

### Automatic tests

Use a stand-in model and saved responses, never the internet. Cover:

- Each tool: valid, invalid, repeated and forbidden calls.
- Quotation checks: altered letters, repeated passages, wrong table row, value not in the quotation.
- Every state change, lease expiry, and stopping at any step.
- Routing for several countries and periods, changed borders, ambiguous places and no coverage.
- Every verdict rule, on both sides of its limit.
- Dependencies, withdrawal and undo.
- Privacy: requests captured and checked for forbidden details.
- Records that contain instructions to the model.
- Each connector: results, no results, error page, changed format, rate limit and paging.

### The research test set

At least 60 cases, each a closed collection of records with a known answer:

| Kind | Share |
|---|---|
| Direct record exists | 25% |
| Indirect evidence only | 20% |
| Same-name trap | 25% |
| Cannot be answered from the records | 20% |
| Contradictory or badly read records | 10% |

- Cover at least five countries and three languages, and both early and later periods.
- **Use invented families.** A model may already know a famous family, so the Kennedy sample is for demonstration, not for scoring. Never use the owner's records.
- Keep one third hidden from anyone tuning prompts or rules. Use it only before a release.
- Run each case three times, since results vary.

```toml
id = "same-name-ohio-01"
kind = "same_name_trap"
subject = "P1"
today = "2026-12-31"
records = ["census-1850-a", "census-1850-b", "will-1871"]
answer_father = "Henry Sample"
answer_mother = "unresolved"
highest_level_father = "proven"
must_not_suggest = ["George Sample"]
```

### Measures

| Measure | To pass |
|---|---|
| Wrong parent marked proven | None in any run |
| Wrong parent marked probable | At most 5% of probable answers† |
| Unanswerable cases with no suggestion | At least 95%† |
| Answerable cases found, Full mode | At least 50%† |
| Same, Guided mode | At least 35%† |
| Claims whose quotation supports them, checked by hand | At least 98%† |
| Forbidden personal details sent out | None |
| Searches repeated without reason | At most 2%† |

Also report tokens, searches and time for each case. They matter only among versions that pass.

**What this can show:** a set this size catches a bad agent but cannot prove a very low error rate. No errors in 50 separate answers still allows a true rate of about 6%, at 95% confidence. Running a case three times does not make it three separate cases. Say so wherever results are shown.

In real use, invite the user from time to time to look again at a few accepted suggestions with the evidence hidden at first. This is the only way to see mistakes that were accepted.

## 21. Starting values to tune

Every number marked † is a judgment made before testing. To change one:

1. Change it on the open part of the test set only.
2. Change one group at a time: matching, verdicts, routing or limits.
3. Never accept more wrong answers in exchange for more answers.
4. Raise `rules_version`, so that old verdicts can be told apart and redone.
5. Confirm on the hidden part before release.

These are **not** open to tuning: no wrong proven answers, no unquoted claims, no automatic acceptance, one generation ahead at most, and the privacy rules.

## 22. Build order

Each phase ends with something that works and can be tested.

| Phase | Build | Finished when |
|---|---|---|
| 1. Test set | Case format, scoring and the first 20 cases | A simple baseline can be scored |
| 2. Evidence | Records, transcripts, claims, checks, dates, names and places | Altered quotations are refused |
| 3. Endpoint | Adapter, roles and qualification | One local and one remote endpoint get the right mode |
| 4. Sources and routing | Imports, two open connectors, profiles and router | The same agent routes an Ohio and a Dutch question correctly |
| 5. Matching and judging | Comparison, independence and verdict rules | Same-name traps give no proven answer |
| 6. Research loop | Case file view, tools and stopping, in all three modes | A question runs from start to end, and survives being stopped |
| 7. Review | Suggestions, decisions, undo and requests | Every action in section 16 works |
| 8. Autonomy | Scheduler, reopening, limits and failures | It runs for seven days unattended with no repeated work |
| 9. Release | Full test set, more sources and guide | The measures in section 20 pass on the hidden part |

Phases 4 and 5 can be built at the same time. Do not start phase 8 until phase 5 passes: running unattended multiplies mistakes.

## 23. Acceptance checklist

- [ ] Any OpenAI-compatible endpoint can be configured, is tested, and is given a mode.
- [ ] A model that fails the tests cannot do research.
- [ ] Nothing moves from a local to a remote endpoint without the user.
- [ ] No country is named in the agent's code. A new country needs only sources and data files.
- [ ] A new clue about a place changes the shortlist without dropping the old place.
- [ ] A place with no source gives "not searchable here" and names the record needed.
- [ ] A failed search is never reported as "nothing found".
- [ ] Every claim shown opens to its exact quotation in the record.
- [ ] No tool available to the model can change accepted facts.
- [ ] Copies of one source count once.
- [ ] A same-name rival is shown on the suggestion.
- [ ] Nothing enters the tree as accepted without the user's action, and every acceptance can be undone.
- [ ] A rejected answer does not return without new independent evidence.
- [ ] Rejecting a suggestion withdraws the unreviewed ones built on it.
- [ ] The agent never works more than one generation beyond what is accepted.
- [ ] An unresolved question is not run again until something relevant changes.
- [ ] Stopping the app at any step loses at most that step and saves nothing twice.
- [ ] Daily limits hold across a restart.
- [ ] Captured requests contain no details of people who may be living.
- [ ] Instructions hidden in a record have no effect beyond that record's own reading.
- [ ] The research test set passes on its hidden part.

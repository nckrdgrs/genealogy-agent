# Feature plan: Try failed pages again, and count how often the browser helps

- **Tag:** webscrape-150c
- **Date:** 2027-01-01
- **Based on:** main @ f05765f (clean)
- **Status:** Ready
- **Run with:** ask a session to "carry out `web-scrape/plan/retry_and_counts_plan.md`". The `/feature-apply` command looks only in `plan/`, so it does not find this file.

> Self-contained: carry it out in order without the conversation that produced it. Tick a step only after its Verify check passes. If the code no longer matches a step, stop and revise the plan first.

## Goal

Web pages that web search gave up on before the browser container was in use get another try, when the user asks for it. The Settings page shows how many pages went to the browser and how many of those then had what was looked for, so the user can judge whether it is worth keeping on and which sites deserve a connector.

**Done when:**
- [ ] Settings, Web search, "Pages that need a browser" says how many failed pages could be tried again, with a button that does it.
- [ ] Only pages that web search opened and that did not name the person are tried again. Pages of sites that refused, asked for a sign-in, or bar programs are not.
- [ ] A page is not offered again once its scripts have run, or if it has none. One that failed because the container was down is offered again.
- [ ] The same place shows totals and a table by site.
- [ ] With the switch off, pages are read as before, nothing is counted, and the button cannot be used.

**Out of scope:**
- Trying again by itself, or on a schedule.
- Links the user pasted. Nothing is stored for those that fail, so the user pastes them again. They are counted.
- Pages of overridden sources and of the DPLA's libraries. What the agent cannot read there is left under To look up, not failed. They are counted.
- Searches that failed. They are repeated after `recheck_days` already.
- Numbers from before this change. They were only ever in the log.

## Start here

**Read first:**
1. `CLAUDE.md`: the rules.
2. `genealogy_agent/connectors/pages.py`, `open_page()` to `_in_browser()`: when the browser is used.
3. `genealogy_agent/connectors/web.py`, `WebSearch.fetch()`, and `genealogy_agent/agent/searching.py`, `_fetch()`: how a page fails and what is stored.
4. `genealogy_agent/static/manage.js`, `browserSection()`: where the result is shown.

**Setup:** `pip install -e '.[dev]'` and Node. The container is not needed: `tests/test_browser.py` has the stand-in `Container`.

**Commands:** `ruff check .`, `mypy genealogy_agent`, `npx --yes eslint@10.16.0 genealogy_agent/static`, `pytest -q`

## How the code works today

A **lead** is one thing a search found, a row in the table `lead`. Its `status` is `new` (to open), `fetched`, `open` (left for the user), `dismissed` or `failed`. The agent opens leads that are `new` and never looks at a `failed` one again.

`WebSearch.fetch()` raises a permanent `SourceError("The person is not named on this page.")` for a page without the person. `_fetch()` then sets the lead to `failed` and writes `Could not use <title>: <reason>` to History, in the table `event`. The reason is not on the lead. A page that refuses raises another error, so the message tells the two apart.

`open_page()` sends a page to the container if the switch is on, the page has `<script`, and the caller's `lacks` says something is missing. It logs the outcome and keeps no count.

| File | Role | Change |
|---|---|---|
| `genealogy_agent/migrations.py` | Database format | edit |
| `genealogy_agent/scripts.py` | The counts and the second try | new |
| `genealogy_agent/connectors/pages.py`, `browser.py`, `web.py` | Opening pages | edit |
| `genealogy_agent/agent/searching.py` | `_fetch()` | edit |
| `genealogy_agent/app.py` | `Services` | edit |
| `genealogy_agent/routes/system.py` | The API | edit |
| `genealogy_agent/static/manage.js` | `browserSection()` | edit |
| `tests/test_browser.py`, `tests/test_routes.py`, `tests/test_extraction.py` | Tests | edit |
| `README.md`, `web-scrape/README.md`, `genealogy_agent/__init__.py` | Docs, version | edit |

**Pattern to follow:** `set_source()` in `genealogy_agent/routes/sources.py`, which sets leads back to `new` with `attempts = 0`, and then calls `s.agent.wake()`.

**Not read:** the matching and deciding code. None of it looks at failed leads.

## Approach

A new column on the lead, `unrun`, says that the page lacked the person and had scripts that were not run. That is exactly what a second try can help with. It is set as pages fail, and once for the past from History. The second try sets those leads back to `new`, and the agent opens them in its usual order, at its usual pace and within the user's limits.

`open_page()` has no database, so it reports each outcome through a function that the app gives to the `Browser`. A new table holds one row for each page, with the site's host and the outcome, and nothing of the person or the address.

**Considered instead:**
- *Trying again at once when the switch is turned on:* many pages would be opened without the user having asked for it, and turning the switch off and on would matter.
- *Trying every failed lead again:* it would ask sites again that refused.
- *Counting from the log:* it holds only the latest 20,000 lines.

**Database:** format 37. Existing data is kept, and the app makes its usual backup first.

**API:** `POST /api/browser/retry` answers `{"pages": <n>}`. `GET /api/settings` gains `"scripts"`, described in step 4.

## Decisions

| Decision | Decided by | If wrong |
|---|---|---|
| A button, not by itself | planner | Call `retry()` when the switch is turned on |
| Old failures are all offered once, because whether they have scripts is not known | planner | Some are opened again for nothing |
| Counts are kept for good and show everything since they began | planner | Add a period to `summary()` |
| Hosts are stored, addresses are not | planner | The table cannot say which page it was. The log can |
| Shown in Settings beside the switch, not under Agent, Results | planner | Move one function call |

## Open questions

none

## Action plan

### Phase 1: Counts and a second try

- [x] **1** Add format 37 in `genealogy_agent/migrations.py`
  - Details: add `_SCRIPTS` after `_NAMES_AND_DATES`, and `(37, _runs(_SCRIPTS))` at the end of `MIGRATIONS`.

    ```sql
    -- What came of each page whose scripts were run in the browser container. Only the site is kept.
    CREATE TABLE script_run (
      id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, host TEXT NOT NULL,
      outcome TEXT NOT NULL CHECK (outcome IN ('helped', 'lacking', 'stopped', 'down')));
    -- 1 for a page that did not name the person and has scripts that were not run.
    ALTER TABLE lead ADD COLUMN unrun INTEGER NOT NULL DEFAULT 0;
    UPDATE lead SET unrun = 1 WHERE source = 'web-search' AND status = 'failed' AND EXISTS (
      SELECT 1 FROM event e WHERE e.person_id = lead.person_id AND e.kind = 'source'
      AND e.message = 'Could not use ' || lead.title || ': The person is not named on this page.');
    ```
    `tests/test_extraction.py` upgrades with `MIGRATIONS[:-1]` to reach the format before the last one. Change it to stop before format 36, by number, so that it still tests what it did.
  - Verify: a new test in `tests/test_browser.py` brings a database to format 36, adds a failed lead with that message, one whose message says the site turned the agent away, and a failed lead of `dpla`, and opens it with `Database` -> `unrun` is 1, 0 and 0. `pytest -q tests/test_extraction.py` -> passes

- [x] **2** Report each outcome, in `connectors/pages.py` and `connectors/browser.py`
  - Details: `Page` gains `unrun: bool = False`, commented "it has scripts that were not run". `_open()` sets it for HTML if `b"<script"` is in `page.body.lower()`, and `_needs_browser()` tests `page.unrun` in place of the mime type and the bytes.
    - Rename the present `_in_browser()` to `_run_scripts()`. Where it returns a page whose scripts did run (the page loads itself again, leads to a refused address, or has led on three times), set `page.unrun = False` first. Where the container failed, leave it true. The finished page is a new `Page`, so it is false already.
    - A new `_in_browser()` with the same arguments calls it and reports once for each page opened, under the host of the first address: `stopped` if `TurnedAway` is raised, which goes on to the caller, else `down` if `page.unrun`, `helped` if `lacks(page)` is false, and `lacking` otherwise.
    - `Browser` gains `self.note: Callable[[str, str], None] | None = None`, which takes host and outcome, and `noted(host, outcome)`, which calls it if it is set. Errors from it are logged with `log.exception` and go no further, because counting must never lose a page.
  - Depends on: none
  - Verify: tests in `tests/test_browser.py` with a list as `note`: each of the four outcomes, one entry for a page that leads on and is then read, none with the switch off or when nothing is lacking, and a `note` that raises does not stop the page -> pass

- [x] **3** Remember on the lead what a second try could help with, in `connectors/web.py` and `agent/searching.py`
  - Details: in `web.py` add `class NotNamed(SourceError)`, whose `__init__(self, unrun: bool)` gives the present message with `permanent=True` and keeps `self.unrun`. `WebSearch.fetch()` raises `NotNamed(page.unrun)`. The message must not change, because step 1 looks for it.
    - In `_fetch()`, where a `SourceError` is handled, also set `unrun` to `int(isinstance(exc, NotNamed) and exc.unrun)`.
  - Depends on: 1, 2
  - Verify: tests through `World`, with web search on: a page with scripts and the switch off gives a failed lead with `unrun` 1. With the switch on and the page still lacking it gives 0, and with the container down 1. A page without scripts gives 0, and so does one that answers 403 -> pass

- [x] **4** Add `genealogy_agent/scripts.py` (new) and the API
  - Details: the module starts with "What came of running the scripts of pages in the browser container, and trying failed pages again."
    - `note(db, host, outcome) -> None` adds a row through `db.tx()`.
    - `summary(db) -> dict` gives `pages`, `helped`, `lacking`, `stopped`, `down`, `since` (the first `at`, or an empty text), `waiting` (failed leads with `unrun = 1`) and `sites`: for the 20 hosts with the most pages, `host` and the same five numbers, most pages first and then by name. `pages` leaves out `down`, because nothing was learned from those.
    - `retry(db) -> int` runs `UPDATE lead SET status = 'new', attempts = 0, unrun = 0 WHERE status = 'failed' AND unrun = 1` inside `db.change("you", "source", ...)`, with the message "Asked the agent to open <n> web page(s) again, with their scripts run", and gives the number. If there are none, it changes nothing and writes no History.
    - In `Services` in `app.py`, after the registry is made: `self.registry.browser.note = partial(scripts.note, self.db)`. The benchmark makes a registry of its own, which is then not counted.
    - In `routes/system.py`, `get_settings()` gains `"scripts": scripts.summary(db)`. `POST /api/browser/retry` answers 422 with "Turn on the browser container first." if `s.registry.browser.on` is false, and with "Turn on web search first." if web search is not enabled. Else it calls `retry()` and `s.agent.wake()`.
    - Add the route to the list in `tests/test_routes.py`.
  - Depends on: 1, 3
  - Verify: tests: the numbers of `summary()` with two hosts, both refusals, a good call sets the lead back and writes one line of History, a second call gives 0, and after `world.run()` the lead is `fetched` with the stand-in's page -> pass. The route needs a sign-in -> 401 without one

- [x] **5** Show it in `browserSection()` in `static/manage.js`
  - Details: pass `data.scripts` to `webSearch()` and on to `browserSection()`. Below the form:
    - If `pages` is above 0: "<pages> pages had their scripts run since <date>. <helped> of them then had what was looked for (<percent>%)." If `down` is above 0, add "<down> more could not be tried, because the container did not answer." Otherwise, with the switch on: "No page has needed it yet."
    - If there are `sites`, a `details` with the summary "By site" and a table, made with `table()` from `results.js` as in `spent()` there: Site, Pages, Helped, Still lacking, Sign-in or puzzle.
    - If `waiting` is above 0: "<waiting> pages from earlier web searches did not name the person. They may only have needed their scripts." and an `act` button **Try them again**, which posts to `browser/retry`, says "<n> pages will be opened again." and redraws. It is disabled while the switch or web search is off, with the line "Turn on the browser container and web search first."
    - Use `plural()` for every number, so that one page reads right.
  - Depends on: 4
  - Verify: ESLint -> no errors. In the running app with a prepared database: the numbers, the table and the button show, the button's message names the count, and the count is then gone. With the switch off, the button is disabled

- [x] **6** Update the docs and the version
  - Details: in `README.md`, "Pages that need a browser", replace "Pages that failed before you turned it on are not tried again." with what the button does, and say where the numbers are. Do the same in `web-scrape/README.md` in one sentence. Raise `__version__` to `4.28.0`, or the next minor version if it has moved. Tick this plan.
  - Depends on: 5
  - Verify: `grep -rn "not tried again" README.md` -> nothing about the browser

**Phase check:** `ruff check . && mypy genealogy_agent && npx --yes eslint@10.16.0 genealogy_agent/static && pytest -q` -> all pass

## Risks

| Risk | Affects | Mitigation |
|---|---|---|
| Hundreds of old pages are opened at once | the sites, the agent's day | They go through `call_source()`, which waits 6 seconds between requests and keeps the user's limits. Each is offered once |
| A retried lead belongs to someone whose parents are settled by now | `agent/planning.py` | `fitting.tidy_settled()` removes leads that are no longer needed, as for any other `new` lead |
| A living person's lead is opened | `agent/planning.py` | The rules for living people apply when a lead is chosen, so they apply to these too |
| History was edited by an older version, so some old failures are not found | step 1 | They stay as they are today |
| The wording of the error changes later, and old data is upgraded after that | step 1 | The migration holds its own copy of the text |

## Rollback

Revert the pull request **and** restore the backup the app made before format 37, because an older version refuses a newer database. Leads set back to `new` are then `failed` again.

## Review

Self-checked against the code, and not independently. Checked: the callers of `open_page()`, every place that reads or changes `lead.status`, the History message and who writes it, that new databases run every migration, and the test that depends on the last one.

## Change log

- 2027-01-01: Plan created
- 2027-01-01: Built. The button says **Try again**, and the unfinished pages are counted in `waiting()` of `scripts.py`

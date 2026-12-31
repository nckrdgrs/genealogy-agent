# Plan: full

- **Tag:** full-d393
- **Review:** [CODE_REVIEW-full-d393.md](CODE_REVIEW-full-d393.md)
- **Base commit:** 42b9a29
- **Base branch:** main
- **Status:** In progress
- **Run with:** `/cleanup-apply full-d393 phase <n>`, one phase per session

Rules for every phase:

- Set up once with `pip install -r requirements.txt pytest ruff`. "All checks" means `ruff check . && pytest -q`.
- The repository is public. Use the sample family or invented names in tests, never real family details.
- Do not add a Docker image build to CI. The owner decided against it.
- The phases depart from the usual order in one way. The checks come (phase 4) before the reorganizing (phases 5 and 6), because they catch a broken move. The small clean-ups (phase 3) also come first, because they touch code that is about to move.

## Phase 1: Close the privacy gap and stop small failures from spreading

- [x] **1.1** (F1) Mark records as naming a living person whenever the search or person they answer says so
  - **Where:** `genealogy_agent/app.py`: `upload()`, `keep_typed()`, the handler of `POST /api/artifact/{did}/found`, `from_link()`
  - **Change:** Inside `create_app()`, add a helper `about_living(person_id, request_id) -> bool`. It collects `person_id` and, when `request_id` is given, the `person_id` of that row in `request`, and answers whether `tree.maybe_living(db, x)` is true for any of them. In `upload()`, store `mentions_living or about_living(None, request_id)`. Pass `mentions_living=about_living(body.person_id, body.request_id)` to `s.library.add()` in `keep_typed()` and `from_link()`. In the `/found` handler, use it for `living`. The value must be set when the record is stored, before `s.agent.wake()`.
  - **Depends on:** nothing
  - **Verify:** Add tests to `tests/test_from_inbox.py`. A file uploaded with the `request_id` of someone who may be living has `mentions_living = 1`. One for someone known to have died has 0. The user's own mark is never removed. Do the same for `/found` and `/api/artifacts/link` with only a `request_id`. Then run all checks.
  - **Effort:** S

- [x] **1.2** (F2) Let work go on when the daily backup fails
  - **Where:** `genealogy_agent/agent.py`, `Agent._daily_backup()`; `genealogy_agent/backup.py`, `Backups.run()` and `_note()`
  - **Change:** In `Backups.run()`, wrap `self.db.backup(label)` so that an `OSError` or `sqlite3.Error` is first noted with `_note("The database could not be backed up (…).")` and then raised again. The manual backup needs the error. In `_daily_backup()`, catch the same two errors, log them, and set a time in memory one hour ahead, before which no new try is made. Leave `last_backup` as it was. A later success clears the problem, because `run()` calls `_note()` with an empty text.
  - **Depends on:** nothing
  - **Verify:** Add a test to `tests/test_backup.py`: with `Database.backup` replaced by one that raises `OSError`, `_daily_backup()` does not raise, `backups.status()["problem"]` is set, a second call within the hour does not try again, and a good backup an hour later clears the problem. Then run all checks.
  - **Effort:** S

- [x] **1.3** (F3) Never overwrite a `config.yaml` that could not be read
  - **Where:** `genealogy_agent/settings.py`, `SettingsFile.__init__()`, `saved()`, `save()`, `update()`
  - **Change:** Remember whether any good settings have been loaded or saved. When loading fails, `error` says "the default settings are in use" if none have, and "the last good settings are in use" otherwise. In `update()`, after calling `self.saved()` and before `self.save()`, copy the current file to `config.yaml.broken-<YYYYmmdd-HHMMSS>` beside it if `self.error` is set.
  - **Depends on:** nothing
  - **Verify:** Extend the test in `tests/test_parts.py` that checks `world.settings.error`. Cover a file that is broken at the start and one that breaks later: the message is right, and after `update()` the broken text is in the copy. Then run all checks.
  - **Effort:** S

## Phase 2: The remaining fixes

- [-] **2.1** (F4) Not wanted: one request at a time for each local model server
  - **Where:** nowhere, no code changes
  - **Change:** Dropped by the owner on 2026-12-31. Their server keeps several models loaded and has the memory for it, and the OCR model and the main model should run at the same time. The app already sends their requests side by side, and a lock per server would stop that.
  - **Depends on:** nothing
  - **Verify:** nothing to check
  - **Effort:** S

- [x] **2.2** (F5) Count requests whose service reports no usage
  - **Where:** `genealogy_agent/llm.py`, `_openai()` and `ModelClient._send()`; the `Reply` class
  - **Change:** Let `Reply` say whether usage was reported. When it was not and the endpoint is hosted, estimate the input as `(len(system) + len(prompt)) // 4` plus 1,500 for each image, and the output as `len(text) // 4`. Name the image figure as a constant with a comment that it is a rough guess. Add "estimated" to `action.detail`.
  - **Depends on:** nothing
  - **Verify:** Add a test to `tests/test_costs.py`: a hosted reply without `usage` adds a cost above zero and counts towards `monthly_limit`, and one with `usage` is unchanged. Then run all checks.
  - **Effort:** S

- [x] **2.3** (F6) Ask for the current password before changing it
  - **Where:** `genealogy_agent/app.py`, `change_password()`, `sign_in()` and `class Password`; `genealogy_agent/static/manage.js`, the "Change password" form
  - **Change:** Add a form class with `current` and `password`. Check `current` with `check_password()`. Move the check on too many attempts out of `sign_in()` into a small helper, and use it in both places. Answer a wrong password with 422, not 401, because the browser code treats 401 as signed out. Add a "Current password" field with `autocomplete="current-password"`.
  - **Depends on:** nothing
  - **Verify:** Add tests to `tests/test_app.py`: a wrong current password is refused and keeps the old one, a right one works, and ten wrong tries lead to a pause. Then run all checks, and try the form in the browser.
  - **Effort:** S

- [x] **2.4** (F7) Keep every fact through an export and a new import
  - **Where:** `genealogy_agent/gedcom.py`, `parse()`, `import_file()` and, in `export()`, `text()`
  - **Change:** In `import_file()`, accept an `EVEN` whose `TYPE` is one of the app's own types without a tag: `divorce`, `military`, `other` and those in `stated.KINDS`. Keep its value too. In `parse()`, collect the raw values, including those of `CONT` and `CONC`, and replace `@@` with `@` in every node once all lines are read. In `text()`, keep a space that falls at the end of the first cut, which `rstrip()` drops, joining two words.
  - **Depends on:** nothing
  - **Verify:** Add a test to `tests/test_parts.py`: export a person with a military fact and a fact whose text is over 200 characters, has several lines and has an `@` at the point where a line is cut. Import it into an empty database and compare the facts. Then run all checks.
  - **Effort:** S

- [x] **2.5** (F8) Back up the settings and the added sources
  - **Where:** `genealogy_agent/backup.py`, `Backups.run()`; `README.md`, the part "Backups"
  - **Change:** After saving the originals, copy `config.yaml` and the files in `connectors` from the data folder to `data/backups/settings/`, writing to a temporary name and then renaming. Skip `config.yaml` if it is not valid YAML, so that a good copy is not replaced by a broken one. A failure is noted like any other backup problem. Change the README lines that say neither is included, and explain how to put them back.
  - **Depends on:** nothing. Step 1.2 changes the same method, so start from the merged phase 1.
  - **Verify:** Add a test to `tests/test_backup.py`: both are copied, and a broken `config.yaml` does not replace the good copy. Then run all checks.
  - **Effort:** S

- [ ] **2.6** (F9) Check the address that is actually connected to (needs manual check)
  - **Where:** `genealogy_agent/connectors/pages.py`, `public()`, `_open()`, `Robots._read()`
  - **Change:** Split the address test out of `public()`. Build a transport on `httpcore`'s network backend that looks the host up, tests every address, connects to one that passed, and leaves the host name in place for the certificate check. Use it in `_open()` and `Robots._read()` when no test transport is given and no proxy is set. Keep `public()` as the first check. Read `robots.txt` as a stream and stop after 500 KB, treating what was read as the rules.
  - **Depends on:** nothing
  - **Verify:** Add tests: a lookup that answers with a public address first and `127.0.0.1` second is refused, and a 5 MB `robots.txt` is cut off. Then run all checks, and open one real `https` page through "Paste a link".
  - **Pending:** The tests pass, and a real `https` page opened from here, but only through a proxy, where this check does not apply. The new connection was tried over TLS with a local server: the right host name works and a wrong one is refused. Still to do: open one real `https` page with "Paste a link" on a computer without a proxy.
  - **Effort:** M

## Phase 3: Small clean-ups and speed

- [x] **3.1** (R1) Delete leftover code
  - **Where:** `genealogy_agent/waiting.py`, `LEVELS`; `genealogy_agent/static/questions.js`, `waitingFor`; `genealogy_agent/static/style.css`, `.with-side` and `.set-aside`
  - **Change:** Delete the four. In the list of selectors near the end of `style.css`, remove only `.with-side`. Keep `LEVELS` in `static/run.js`, which is in use.
  - **Depends on:** nothing
  - **Verify:** `git grep -nw "waitingFor"` and `git grep -n "with-side\|set-aside" -- genealogy_agent/static` find nothing. Run all checks, and open the Review and person pages.
  - **Effort:** S

- [x] **3.2** (S1) Start a reading only once, and forget those no longer needed
  - **Where:** `genealogy_agent/agent.py`, `Agent._read()` and `_extend_one()`
  - **Change:** Replace both `self._begun.setdefault(key, extraction.begin(...))` calls with a lookup that calls `begin()` only when the key is missing. In `Agent.tidy()`, drop "read" entries whose record no longer has the status `new`, and "extend" entries whose reading is gone or has another version.
  - **Depends on:** nothing
  - **Verify:** Add a test to `tests/test_extraction.py` that counts calls to `extraction.begin`: one for a reading that is interrupted and then goes on. Then run all checks.
  - **Effort:** S

- [x] **3.3** (O1) Work out the settings once for each change
  - **Where:** `genealogy_agent/settings.py`, `SettingsFile.get()`, `saved()`, `save()`; `genealogy_agent/connectors/__init__.py`, `Registry`
  - **Change:** Keep the result of `self.env.over(...)` under the lock, and drop it whenever `_saved` changes. `get()` still checks the time of the file and returns a deep copy of the kept result. In `Registry`, give `enabled()`, `overridden()`, `refresh()`, `missing()` and `place()` an optional settings argument, and let `ready()` fetch the settings once and pass them to all of them.
  - **Depends on:** nothing. Step 1.3 changes the same class, so start from the merged phase 1.
  - **Verify:** Add tests: a hand edit to `config.yaml` is noticed by the next `get()`, changing a returned object does not change the next one, and `ready()` calls `SettingsFile.get` once. Then run all checks.
  - **Effort:** S

- [x] **3.4** (O3) Serve the menu counts by themselves
  - **Where:** `genealogy_agent/app.py`, `home()`; `genealogy_agent/static/app.js`, `badges()`
  - **Change:** Move the `waiting` part of the answer into a helper `waiting_counts()`. Use it in `home()` and in a new `GET /api/counts` that needs a login and answers `{"waiting": {...}}`. Let `badges()` ask for `counts` when it is given no data. The answer of `/api/home` stays the same.
  - **Depends on:** nothing
  - **Verify:** Add a test to `tests/test_app.py` that `/api/counts` and `/api/home` give the same `waiting`, and that `/api/counts` needs a login. Then run all checks, and see that the numbers in the menu still change.
  - **Effort:** S

## Phase 4: Automatic checks for the browser code and the types

- [x] **4.1** (D1, browser part) Check the JavaScript in CI
  - **Where:** a new `eslint.config.js` in the project root; `.github/workflows/ci.yml`
  - **Change:** Configure ESLint for ES modules in `genealogy_agent/static/*.js`, with `no-undef`, `no-unused-vars`, `no-dupe-keys` and `no-unreachable`, and list the browser globals in use. Fix what it finds. In CI, run it through `npx` with an exact version. The app itself gets no build step.
  - **Depends on:** nothing. Step 3.1 removes one unused export first.
  - **Verify:** The new command passes. A made-up name in one file makes it fail; undo that. CI is green.
  - **Effort:** S

- [x] **4.2** (D1, Python part) Check the types in CI
  - **Where:** `pyproject.toml`, `.github/workflows/ci.yml`
  - **Change:** Add mypy to the `dev` extras with an exact version, and a `[tool.mypy]` section for the package `genealogy_agent` with `check_untyped_defs`, `warn_unused_ignores` and `warn_redundant_casts`. Fix real errors. Where a library has no types, ignore that import only. If there are more than about 100 errors, exclude the worst modules by name, list them in the pull request, and do not exclude `app.py` or `agent.py`.
  - **Depends on:** nothing
  - **Verify:** `mypy genealogy_agent` passes, all checks pass, CI is green.
  - **Effort:** M

## Phase 5: Split the web layer

Needs phase 4, whose checks catch a name that did not move along. Every step moves code without changing what it does.

- [x] **5.1** (G1, first part) Make room for separate route modules, and move sources and system
  - **Where:** `genealogy_agent/app.py`; new `genealogy_agent/forms.py`, `genealogy_agent/routes/__init__.py`, `routes/sources.py`, `routes/system.py`
  - **Change:** First save the sorted list of methods and paths of `create_app(...).routes` as a test in `tests/test_routes.py`. Move the request models (`class ...(BaseModel)`) to `forms.py`. In `routes/__init__.py`, add a `Context` class that holds `Services`, the database and the login check, and the helpers that more than one area uses, such as `row()`, `person_name()` and `tree_people()`. Each module has one function `routes(ctx) -> APIRouter`, and `create_app()` includes them. Move `/api/source*` to `sources.py`, and settings, endpoints, sight, OCR, password, export, backup and benchmark to `system.py`. `create_app`, `hash_password`, `download` and `HERE` must stay importable from `genealogy_agent.app`. The route modules must not import from `app.py`, to avoid a circular import, so move what they share to `Context` or a small module and import it back.
  - **Depends on:** 4.1, 4.2
  - **Verify:** The list of routes is unchanged. mypy and all checks pass.
  - **Effort:** M

- [x] **5.2** (G1, second part) Move records and searches
  - **Where:** `app.py`; new `routes/records.py` and `routes/searches.py`
  - **Change:** Move `/api/artifact*` and `/api/inbox*` to `records.py`, and `/api/leads*`, `/api/lead/*` and `/api/request/*` to `searches.py`. The helper `about_living()` from step 1.1 goes with the records. Helpers used by both go to `Context`.
  - **Depends on:** 5.1
  - **Verify:** As for 5.1. Also add a record by upload and by link in the browser.
  - **Effort:** M

- [x] **5.3** (G1, third part) Move people, trees, review and home
  - **Where:** `app.py`; new `routes/people.py`, `routes/trees.py`, `routes/review.py`, `routes/home.py`
  - **Change:** Move person, fact, couple, name, link and kin routes to `people.py`, tree routes to `trees.py`, and cases, proposals, appeals, questions, review, conflicts, estimates and deductions to `review.py`. Move home, counts, agent, actions, queue, ask, results, trail and undo to `home.py`. What stays in `app.py` is `Services`, middleware, error handling, setup, sign-in and the static files.
  - **Depends on:** 5.2
  - **Verify:** As for 5.1. `app.py` is under 500 lines. Open every page in the menu once.
  - **Effort:** M

## Phase 6: Split the agent

Needs phase 4. It does not need phase 5. Every step moves code without changing what it does.

- [x] **6.1** (G2, first part) Turn `agent.py` into a package, and move models, reading and comparing
  - **Where:** `genealogy_agent/agent.py` becomes `genealogy_agent/agent/core.py`; new `agent/__init__.py`, `agent/models.py`, `agent/reading.py`, `agent/comparing.py`
  - **Change:** Use `git mv`, so that the history is kept. `agent/__init__.py` exports `Agent` and whatever else is imported from `.agent` today; search for it first. Relative imports go one level deeper (`.tree` becomes `..tree`). Move the methods under the headings "Models", "Reading" and "Comparing" into mixin classes. Constants and prompts go with the code that uses them. A shared base class declares the attributes set in `Agent.__init__()`, so that mypy can check the mixins. In `tests/test_loop.py`, the line `monkeypatch.setattr(agent, "compare", flaky)` must name the module that now holds `_compare()`.
  - **Depends on:** 4.2
  - **Verify:** mypy and all checks pass. `from genealogy_agent.agent import Agent` still works in `app.py`, `benchmark.py` and the tests.
  - **Effort:** M

- [x] **6.2** (G2, second part) Move ruling, planning, searching and requests
  - **Where:** `genealogy_agent/agent/core.py`; new `agent/ruling.py`, `agent/planning.py`, `agent/searching.py`, `agent/requests.py`
  - **Change:** Move "Ruling", "Advising" and "Answering" to `ruling.py`. Move what chooses the person and the next search, from `_research_one()` to `_open()`, `_sources()` and `_hints()`, to `planning.py`. Move `call_source()`, `_search()`, `keep()`, `_fetch()` and the methods around them to `searching.py`. Move `_wanted()`, `_ask_for()`, `_next_request()`, `_ask_about()` and `_ask_for_records()` to `requests.py`. Workers, steps, alarms, backup and summary stay in `core.py`.
  - **Depends on:** 6.1
  - **Verify:** As for 6.1. `core.py` is under 500 lines. Start the app with the sample family and see both workers take steps on the Agent page.
  - **Effort:** M

## Phase 7: Documentation

- [x] **7.1** (D2) Write down the project's rules
  - **Where:** a new `CLAUDE.md` in the project root
  - **Change:** At most 80 lines: the commands to test and check, a map of the modules, and the rules. The rules are: full IDs in every address, plain words in the interface, the agent approves nothing, every change to the tree goes through `db.change()`, new settings need a default and a variable in `.env.example`, source terms are kept, no build step for the browser code, no Docker build in CI, and no family details in the repository.
  - **Depends on:** nothing. If phases 5 and 6 are done, the map shows the new layout.
  - **Verify:** Each command in it works. Each path in it exists.
  - **Effort:** S

- [ ] **7.2** (D3) Bring the rebuild plan up to date (needs manual check)
  - **Where:** `docs/REBUILD_PLAN.md`, the status at the top and "Where the build stands"
  - **Change:** Name the current version, use today's words for the pages, and mention the benchmark as the way to test the judge. Keep the tests that have not been passed marked as such, and keep the risks.
  - **Depends on:** nothing
  - **Verify:** The version equals `__version__` in `genealogy_agent/__init__.py`, and the links in the file work.
  - **Pending:** The version is right, and the links within the repository, to GitHub and to the Library of Congress work. Still to do: click the 11 links to other sites (National Archives, Geni, Ancestry, Newspapers.com, MyHeritage, FamilySearch, Internet Archive, Gramps Web, arXiv), which this workspace could not reach. This step did not change them.
  - **Effort:** S

## Confirm first

- [-] **P1** (affects no step): The owner does not want to run the benchmark for now (2026-12-31). It can be run at any time from the Results page.
- [-] **O2** (affects phase 2): The owner's models are loaded at the same time, with enough graphics memory for both (2026-12-31). No step to let models take turns in batches is needed.

## Log

- 2026-12-31, bb90263, phase 1: usable. Steps 1.1, 1.2 and 1.3 are all valid; no code has changed since the base commit.
- 2026-12-31: O2 was answered. Step 2.1 is being reworked outside this phase, so that both models stay loaded together. Read its current text before starting phase 2.
- 2026-12-31, phase 1: done. Steps 1.1, 1.2 and 1.3 are complete and all checks pass (812 tests).
- 2026-12-31, bfc8e4f, phase 2: usable. Steps 2.2 to 2.6 are all valid; the only outside change since the base commit took Ollama out of `compose.yaml`, which no step touches.
- 2026-12-31, phase 2: done, apart from the manual check in step 2.6. Steps 2.2 to 2.5 are complete and all checks pass (821 tests). Phase 3 can start once this is merged.
- 2026-12-31, found on the way and not fixed: `import_file()` in `gedcom.py` still drops the text of a birth, death, residence and other events with a tag of their own, except occupation, education and religion. `export()` writes that text.
- 2026-12-31, 28de82e, phase 3: usable. Steps 3.1 to 3.4 are all valid. The only outside change since the base commit took Ollama out of `compose.yaml`, which no step touches.
- 2026-12-31, phase 3: done. Steps 3.1 to 3.4 are complete and all checks pass (826 tests). Phase 4 can start once this is merged. Step 2.6 still waits for its manual check.
- 2026-12-31, de196fb, phase 4: usable. Steps 4.1 and 4.2 are both valid; nothing outside this plan has touched the code they name.
- 2026-12-31, phase 4: done. Steps 4.1 and 4.2 are complete and all checks pass (826 tests). mypy covers every module, with none excluded. "All checks" now also means `mypy genealogy_agent` and `npx eslint@10.16.0 genealogy_agent/static`. Phases 5 and 6 can start once this is merged. Step 2.6 still waits for its manual check.
- 2026-12-31, 9f260b9, phase 5: usable. Steps 5.1, 5.2 and 5.3 are all valid. Nothing outside this plan has touched `app.py` since the base commit.
- 2026-12-31, phase 5: done. Steps 5.1, 5.2 and 5.3 are complete and all checks pass (827 tests). `app.py` went from 2,781 to 171 lines. Shared code that is not part of `Context` is in `sign_in.py` (passwords and sessions) and `downloads.py`. FastAPI leaves the routes of an included router out of `app.routes`, so tests list them with `addresses()` in `tests/conftest.py`. Phase 6 can start once this is merged. Step 2.6 still waits for its manual check.
- 2026-12-31, 09a3257, phase 6: usable. Steps 6.1 and 6.2 are both valid. Only this plan's own steps (1.2, 3.2 and 4.2) have touched `agent.py` since the base commit, and its headings and importers are as described.
- 2026-12-31, phase 6: done. Steps 6.1 and 6.2 are complete and all checks pass (827 tests). `agent/core.py` has under 300 lines, down from 2,024 in `agent.py`. The parts are mixin classes that build on each other, from `AgentBase` in `agent/base.py` up to `PlanningMixin`, and `Agent` in `core.py` builds on that one. Four methods that a lower part calls and a higher one holds are declared in the lower one, with a comment that names where the real one is. Phase 7 can start once this is merged. Step 2.6 still waits for its manual check.
- 2026-12-31, 7ff714c, phase 7: usable. Steps 7.1 and 7.2 are both valid. There is no `CLAUDE.md` yet, and `docs/REBUILD_PLAN.md` still describes version 3.
- 2026-12-31, phase 7: done, apart from the manual check in step 7.2. Only documents changed, and all checks pass (827 tests). This was the last phase. The plan is finished once the manual checks in steps 2.6 and 7.2 are ticked.
- 2026-12-31, found on the way and not fixed: the first line of `genealogy_agent/__init__.py` still says the agent works "one parent link at a time", although it has answered other questions too since version 3.17.

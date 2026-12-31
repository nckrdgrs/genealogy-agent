# Code Review: full

- **Tag:** full-d393
- **Plan:** [PLAN-full-d393.md](PLAN-full-d393.md)
- **Date:** 2026-12-31
- **Base commit:** 42b9a29
- **Uncommitted changes at review time:** none
- **Files reviewed:**
  - Nearly in full, under `genealogy_agent/`: `agent.py`, `app.py`, `db.py`, `llm.py`, `settings.py`, `review.py`, `tree.py`, `health.py`, `backup.py`, `balance.py`, `actions.py`, `artifacts.py`, `inbox.py`, `proposals.py`, `reopen.py`, `relatives.py`, `conflicts.py`, `gedcom.py`, `corrections.py`, `ocr.py`, `limits.py`, `payoff.py`, `court.py`, `addresses.py`, `__main__.py`, `connectors/__init__.py`, `connectors/base.py`, `connectors/pages.py`, `connectors/web.py`, `static/core.js`, `static/paste.js`
  - In part: `matching.py`, `extraction.py`, `questions.py`, `waiting.py`, `stated.py`, `benchmark.py`, `connectors/open_sources.py`, `connectors/world.py`, `connectors/assisted.py`, `static/app.js`, `static/artifacts.js`, `static/log.js`
  - Project files: `Dockerfile`, `compose.yaml`, `docker-entrypoint.sh`, `.github/workflows/ci.yml`, `.env.example`, `pyproject.toml`, `requirements.txt`, parts of `README.md`, `docs/REBUILD_PLAN.md`, `docs/CONNECTORS.md` and the tests

## Summary

The code is in good shape: careful about privacy and evidence, with an undo history, about 560 test functions and almost no dead code. The most serious bug is a privacy gap: a scan uploaded for a prepared search about someone who may be living is not marked as such, so a hosted model can receive it. The biggest risk is outside the code: no recorded run shows that a real model reads and judges real records well enough, and everything in the tree depends on that. Growth is the third concern, because one 2,277-line function holds the whole web layer and one 1,800-line class holds the whole agent. The best first move is phase 1 of the plan, followed by a benchmark run with the model you intend to use.

This review read the code. It did not run the app or the tests, and any cost given below is an estimate, not a measurement.

## Strengths and pitfalls

### Strengths

| Strength | Where it shows |
|---|---|
| **The agent cannot prove anything on its own.** Fixed rules set the most a claim can reach, a model can only lower it, and only the user approves. | `court.py` `assess()`, `capped()`, `together()` |
| **The judge is kept honest.** Parents already in the tree are withheld from it, a ruling that cites no testimony is downgraded, and copies of one record count once. | `court.py` `prompt()`, `parse()`, `_corroborated()` |
| **Mistakes can be undone.** Changes to the tree go through a journal with undo. Format updates make a backup first. | `db.py` `change()`, `undo()`, `backup()` |
| **Failure is planned for.** One bad record does not stop the others, a service that is down is told apart from work that keeps failing, and the user is alerted. | `health.py`, `agent.py` `alarms()` |
| **Safe defaults.** Records marked as naming living people stay off hosted models, saved keys are encrypted, forged requests are blocked, and the app listens on the local computer only. | `llm.py` `check()`, `settings.py` `Secrets`, `app.py` `guard()`, `compose.yaml` |
| **Sources are treated properly.** `robots.txt`, usage terms, pacing and daily limits are built in. | `connectors/pages.py`, `connectors/policies.py`, `limits.py` |
| **Easy to extend and to install.** A source is one small class, dependencies are pinned, and the web pages need no build step. | `connectors/base.py`, `requirements.txt`, `static/` |

### Pitfalls

| Pitfall | Finding |
|---|---|
| **Built ahead of proof.** The accuracy of the reader and the judge on real records is unknown. | P1 |
| **"Autonomous" has a ceiling.** FamilySearch, Ancestry and other large sites do not allow programs, so the user must run those searches. This is a limit of the sources, not a fault in the code. | None |
| **One privacy gap** for scans that answer a prepared search. | F1 |
| **Two failures reach too far:** a failed backup stops reading and judging, and a typing mistake in `config.yaml` can lead to lost settings. | F2, F3 |
| **Local models can compete for memory,** because several parts of the app call them at once. | F4, O2 |
| **Two very large units** make each change harder to review. | G1, G2 |
| **The browser code has no automatic checks,** and the type annotations are never checked. | D1 |

## Findings

### Fix

#### F1. A scan uploaded for a possibly living person can reach a hosted model
- **Where:** `genealogy_agent/app.py:1659`, `upload()`. Also `app.py:1721` `keep_typed()`, `app.py:1828` in the handler of `POST /api/artifact/{did}/found`, and `app.py:1930` `from_link()`
- **Severity / Effort:** High / S
- **Problem:** Opening "Paste a record" from a prepared search and choosing a photo or scan uploads the file with a `request_id`, but nothing says that the search is about someone who may be living. The record is stored with `mentions_living = 0` and the agent is woken at once. If the reading model is hosted, the image is sent to it, despite the setting that withholds living people.
- **Evidence:** `static/paste.js:139` sends only `files`, `request_id` and `source`. `upload()` uses `request_id` for `models_barred()` only. `agent.py:1852` `_next_request()` prepares "own papers" searches for people who may be living, so this case is expected. The block in `llm.py:294` depends on the `private` flag, which `agent.py:610` takes from `mentions_living`. The mark that `/found` sets comes only after the user saves the form, when the agent may already have read the file. `from_link()` and `/found` look at `person_id` only, so a call with just a `request_id` misses the mark too. `keep_typed()` never sets it.
- **Change:** Add one helper that takes `person_id` and `request_id`, looks up the person of the request, and answers with `tree.maybe_living()`. Use it in all four places, combined with any mark the user set.
- **Risk:** More records wait for a local model. That is what the setting promises.

#### F2. A failed daily backup stops reading and judging
- **Where:** `genealogy_agent/agent.py:256` `_run()`, `agent.py:297` `_daily_backup()`, `genealogy_agent/backup.py:41` `Backups.run()`
- **Severity / Effort:** Medium / S
- **Problem:** The evidence worker makes the daily backup before each step. If the database copy fails, for example because `data/backups` cannot be written or the disk has too little room for a second copy, the error ends the step. The next try fails the same way, so nothing is read, compared or judged. Home does not name the backup as the cause.
- **Evidence:** `Backups.run()` calls `self.db.backup(label)` on line 41, outside the `try` that starts on line 42. The error passes through `_daily_backup()` before `last_backup` is saved, and reaches the general handler in `_run()`, which waits up to 30 minutes. `backup_problem`, which Home shows (`app.py:633`), is only set after line 41 succeeds.
- **Change:** Catch `OSError` and `sqlite3.Error` in `_daily_backup()`, record a clear `backup_problem`, and try again an hour later while the work goes on.
- **Risk:** Work continues without a fresh backup. The warning on Home makes that visible.

#### F3. A mistake in `config.yaml` can cost the user their settings
- **Where:** `genealogy_agent/settings.py:352` `SettingsFile.saved()`, `settings.py:379` `update()`
- **Severity / Effort:** Medium / S
- **Problem:** If the file is invalid when the app starts, the app runs on defaults, although the message says "the last good settings are in use". The next change made in the browser then writes those defaults over the file, and the endpoints, source choices and limits in it are gone. If the file breaks while the app runs, the user's hand edits are overwritten in the same way.
- **Evidence:** `__init__` sets `_saved = Settings()` on line 347. A failed load on line 359 leaves it as it was. `update()` on line 385 saves `self.saved()` plus the change without looking at `self.error`. The daily backup does not include this file (F8).
- **Change:** When `error` is set, copy the unreadable file to `config.yaml.broken-<time>` before saving. Track whether any good settings were loaded, and say "the default settings are in use" when none were.
- **Risk:** None found.

#### F4. Requests to one local model server overlap
- **Where:** `genealogy_agent/agent.py:211` and `agent.py:471` (`_turns`), `genealogy_agent/llm.py` `ModelClient._send()`, `genealogy_agent/ocr.py:303`, `genealogy_agent/benchmark.py:233` and `:314`, `genealogy_agent/judgetest.py:177`, `genealogy_agent/modeltest.py:84`
- **Severity / Effort:** Medium / M
- **Problem:** The lock that allows one request at a time is kept per "endpoint/model" and only inside `Agent._consult()`. Two models on one Ollama server can be asked at the same time, and OCR, the benchmark and the tests in Settings ignore the lock altogether. On a graphics card that cannot hold both models, the server may unload one to load the other, or run partly on the processor.
- **Evidence:** `_turns` is a dictionary keyed by the model reference. A search for `_turns` finds no other use. The benchmark builds its own `Agent`, which has its own `_turns`. OCR calls `ModelClient.transcribe()` directly.
- **Change:** Put a lock per server address in `ModelClient._send()`, shared by every caller in the process, for endpoints that are not hosted. Keep `_turns` as it is.
- **Risk:** A local server that can answer several requests at once is used less fully. The lock must be taken last and only around the request, so that it cannot deadlock with `_turns`. It stops overlap, not alternation between models: see O2.

#### F5. The spending limit misses requests that report no usage
- **Where:** `genealogy_agent/llm.py:114` `_openai()`, and the cost calculation in `ModelClient._send()`
- **Severity / Effort:** Low / S
- **Problem:** An OpenAI-style service that leaves `usage` out of its reply is counted as zero tokens, so its cost is zero and the monthly limit is never reached.
- **Evidence:** `usage = data.get("usage") or {}` is followed by `usage.get("prompt_tokens") or 0`. `_send()` multiplies those numbers by the prices.
- **Change:** For a hosted endpoint without usage, estimate the tokens from the length of the text, about four characters to a token plus a fixed amount per image, and mark the entry in the action log as an estimate.
- **Risk:** The estimate can be off, most of all for images.

#### F6. The password can be changed without the current one
- **Where:** `genealogy_agent/app.py:2693` `change_password()`, `genealogy_agent/static/manage.js:190`
- **Severity / Effort:** Low / S
- **Problem:** Anyone who finds a browser signed in can set a new password and sign out every other session. A session lasts 30 days.
- **Evidence:** The handler takes only the new password and checks only the session.
- **Change:** Ask for the current password and check it with `check_password()`, counting wrong tries like the sign-in page does.
- **Risk:** Someone who forgot the password can no longer change it from a signed-in browser. The command in `__main__.py` that resets it still works.

#### F7. Facts are lost when an exported family file is imported again
- **Where:** `genealogy_agent/gedcom.py:71` `parse()`, `gedcom.py:139` `import_file()`, `gedcom.py:295` `export()`
- **Severity / Effort:** Low / S
- **Problem:** Two things do not survive a round trip. Fact types without a tag of their own, such as military service, are written as a general event and then skipped on import. An `@` in the later lines of a long text comes back as `@@`.
- **Evidence:** `export()` writes `EVEN` with a `TYPE` for any type missing from `TAGS`. `import_file()` accepts such an event only for `stated.KINDS` and `divorce`, and otherwise adds it to `skipped`. Line 75 turns `@@` back into `@` for a new line, but lines 70 to 72 add `CONT` and `CONC` values as they are.
- **Change:** Accept every fact type the app itself writes. Turn `@@` back into `@` once the whole value is joined, because the export can cut a line between the two signs.
- **Risk:** Files from other programs may now bring in general events they lost before. Limit it to the app's own types.

#### F8. Settings and added sources are not in the backups
- **Where:** `genealogy_agent/backup.py:38` `Backups.run()`, `README.md:423`
- **Severity / Effort:** Low / S
- **Problem:** The daily backup leaves out `data/config.yaml` and `data/connectors`. The README says so and asks the user to copy them by hand, which is easy to forget.
- **Evidence:** `run()` saves the database and the original records only.
- **Change:** Copy both into `data/backups/settings`, replacing the earlier copy only when the file is valid. The keys are not in `config.yaml`, so no secret is added.
- **Risk:** None found.

#### F9. The check for private addresses can be sidestepped
- **Where:** `genealogy_agent/connectors/pages.py:121` `public()`, `pages.py:153` `_open()`, `pages.py:219` `Robots._read()`
- **Severity / Effort:** Low / M
- **Problem:** `public()` looks a host up and approves it, then `httpx` looks it up again to connect. A hostile site can answer differently the second time and so point the app at a device on the home network. Separately, `robots.txt` is downloaded with no limit on its size.
- **Evidence:** `public()` drops the addresses it found, and `_open()` passes the original address to `client.stream()`. `Robots._read()` uses `client.get()` and reads the whole reply, while `_open()` enforces `MAX_BYTES`.
- **Change:** Check the address at the moment of connecting, in a transport used by both `_open()` and `Robots._read()`. Stop reading `robots.txt` after 500 KB.
- **Risk:** Certificate checks must still use the host name. When the app goes through a proxy, the proxy does the lookup, so the check cannot apply there.

### Remove

#### R1. Leftover code
- **Where:** `genealogy_agent/waiting.py:24` `LEVELS`, `genealogy_agent/static/questions.js:104` `waitingFor`, `genealogy_agent/static/style.css:90` and `:633` `.with-side`, `style.css:601` `.set-aside`
- **Severity / Effort:** Low / S
- **Problem:** Nothing uses these.
- **Evidence:** A search of all tracked files for each name finds only the definition. The `LEVELS` used by the browser code is a separate one in `static/run.js:20`.
- **Change:** Delete them. On line 633, remove only `.with-side` from the list of selectors.
- **Risk:** None found.

### Reorganize

#### G1. The whole web layer is one function
- **Where:** `genealogy_agent/app.py:444` `create_app()`
- **Severity / Effort:** Medium / L
- **Problem:** `create_app()` is 2,277 lines long and holds 135 routes with all their helpers. Any helper can be used by any route, so a change to one area means checking the whole file, and nothing can be tested without building the app.
- **Evidence:** Counted from the source. Importers that a move must keep working: `create_app` and `hash_password` in `__main__.py`, `create_app` in ten test files, `download` in `tests/test_app.py:14`, `HERE` in `tests/test_parts.py:15`. The `Dockerfile` starts the app through `__main__.py`. `pyproject.toml` includes `genealogy_agent*`, so a subpackage is packaged without changes.
- **Change:** Move the routes into one module per area under `genealogy_agent/routes/`. Keep `app.py` for building the app, and keep the four names importable from it.
- **Risk:** Two areas may use the same helper, so shared ones go into one context object. Paths and answers must not change.

#### G2. The whole agent is one class
- **Where:** `genealogy_agent/agent.py:186` `Agent`
- **Severity / Effort:** Medium / L
- **Problem:** Reading, comparing, ruling, advising, planning searches, running them and choosing models are all in one class of about 1,800 lines. `_all_jobs()` and `_research()` are the hardest parts to follow, and most changes to the agent touch this file.
- **Evidence:** The file is 2,002 lines and already has comment headings where it could be cut. Importers: `app.py:69`, `benchmark.py:23`, `tests/conftest.py:10`, `tests/test_one_person.py:11`, `tests/test_sight.py:14`. `tests/test_loop.py:96` replaces `compare` on the `agent` module, so that line must follow `_compare()` to its new home.
- **Change:** Turn `agent.py` into a package with one module per heading, each a mixin class, and an `Agent` that combines them.
- **Risk:** Relative imports go one level deeper. Methods call each other across the new modules, so a type checker (D1) should be in place first.

### Simplify

#### S1. Half-finished readings redo work and stay in memory
- **Where:** `genealogy_agent/agent.py:615` `_read()`, `agent.py:679` `_extend_one()`
- **Severity / Effort:** Low / S
- **Problem:** `self._begun.setdefault(key, extraction.begin(...))` runs `begin()` every time, even when a started reading is there, so the text of the file is taken out again on each retry. An entry also stays for good if its record is deleted.
- **Evidence:** Python works out the arguments before calling `setdefault()`. `begin()` (`extraction.py:136`) reads the text of every page. Entries are removed only after success or a final `ModelError`.
- **Change:** Look the key up first and call `begin()` only when it is missing. Drop entries of records that no longer wait to be read.
- **Risk:** None found. The value used is the same.

### Optimize

#### O1. Settings are copied and checked again on every use
- **Where:** `genealogy_agent/settings.py:365` `SettingsFile.get()`, `settings.py:328` `Overrides.over()`, `genealogy_agent/connectors/__init__.py:65-130` `Registry.enabled()`, `refresh()`, `overridden()`, `ready()`, `place()`
- **Severity / Effort:** Medium / S
- **Problem:** Each `get()` makes a deep copy of all settings, turns them into plain data and validates them again. `Registry.ready()` calls it three or four times for each of the 29 built-in sources.
- **Evidence:** By reading the code, one `ready()` does an estimated 100 or so full validations. It runs for each person when the agent looks for work, and again for the queue on the Agent page, which refreshes every few seconds. The time was not measured.
- **Change:** Keep the combined settings until the file changes, and return a copy of them. Let `ready()` fetch the settings once and pass them down.
- **Risk:** Changes made to `config.yaml` by hand must still be noticed, so the check of the file's time stays. A caller must not be able to change the kept copy.

#### O2. OCR and the agent may take turns loading their models
- **Where:** `genealogy_agent/ocr.py` `SecondReader`, `genealogy_agent/agent.py:468` `_consult()`
- **Severity / Effort:** Medium / M
- **Problem:** OCR and the agent work through their records independently. When the server can hold only one of their models, each request can force a reload, even after F4 stops the overlap.
- **Evidence:** Each runs on its own thread and neither knows of the other. Whether it matters depends on the user's hardware, which the code cannot tell. No timing was taken.
- **Change:** Let one model finish a batch before the other gets its turn, for example all waiting OCR pages, then ten minutes of the agent.
- **Risk:** A fresh record waits longer for its second reading. This is needed only where both models do not fit at once, so it is under "Confirm first".

#### O3. The menu counts load the whole Home page
- **Where:** `genealogy_agent/static/app.js:60` and `app.js:92` `badges()`, `genealogy_agent/app.py:613` `home()`
- **Severity / Effort:** Low / S
- **Problem:** Every open tab asks for `/api/home` every 15 seconds and after each page change, only to show a few numbers. The server builds the family chart, the weekly summary, the list of lines and the latest events each time.
- **Evidence:** `badges()` uses only `info.waiting`.
- **Change:** Move the `waiting` part into a helper and serve it from `GET /api/counts` as well.
- **Risk:** None found. `/api/home` keeps its answer.

### Document

#### D1. The browser code and the type annotations are never checked
- **Where:** `.github/workflows/ci.yml`, `pyproject.toml`, `genealogy_agent/static/`
- **Severity / Effort:** Medium / M
- **Problem:** The checks before a merge run `ruff` and `pytest` only. A wrong name in the 4,400 lines of JavaScript shows up first in the user's browser. The Python code is annotated throughout and has 19 `type: ignore` comments, but no type checker runs.
- **Evidence:** The workflow has two check commands. No tracked file configures ESLint, mypy or pyright.
- **Change:** Add ESLint with the rules for unknown and unused names, and mypy. Do this before G1 and G2, where both would catch a broken move. The Docker image is left out of the checks on purpose, so do not add it.
- **Risk:** The first run may report many problems. Start with the mildest settings that pass and tighten later.

#### D2. The project's rules are written down nowhere
- **Where:** the project root, which has no `CLAUDE.md`
- **Severity / Effort:** Low / S
- **Problem:** The code follows clear rules that a new contributor or a new session must work out: full IDs in every address, plain words in the interface, no approval by the agent, changes only through `db.change()`, and no family details in a public repository.
- **Evidence:** `README.md:505` covers only how to run the code.
- **Change:** Add a short `CLAUDE.md` with the rules, the commands and a map of the modules.
- **Risk:** None found.

#### D3. The rebuild plan describes an older version
- **Where:** `docs/REBUILD_PLAN.md:3`
- **Severity / Effort:** Low / S
- **Problem:** It says the app is "built and in use as version 3" with parent links as court cases. The app is at 4.12.0 and uses plain words since version 4. The README sends readers there for the reasoning behind the design.
- **Evidence:** Line 3 compared with `genealogy_agent/__init__.py`.
- **Change:** Bring the status and the table under "Where the build stands" up to date. Keep the risks and the tests still to be passed.
- **Risk:** None found.

### Project

#### P1. No recorded result shows that the agent works on real records
- **Where:** `docs/REBUILD_PLAN.md:184-194`
- **Severity / Effort:** Medium / S to run
- **Problem:** The plan's own table marks finding a new ancestor, a week unattended and use by another person as not yet shown, and says the judge has been tested only with scripted answers. If the model misreads names or accepts same-name strangers, more features will not help.
- **Evidence:** The quoted table, and tests that use a stand-in model. The app has a benchmark on its Results page (`benchmark.py`), but the repository holds no result from it.
- **Change:** Run the benchmark with the model you intend to use, note the score, and run it again after each change of model or instructions.
- **Risk:** It uses the model for some time, and costs money with a paid one.

## Proposed layout

Before:

```text
genealogy_agent/
  app.py            2,750 lines: services, forms, 135 routes
  agent.py          2,002 lines: the whole agent
```

After:

```text
genealogy_agent/
  app.py            create_app(), Services, middleware, sign-in, download, HERE
  forms.py          the request models that are now in app.py
  routes/
    __init__.py     Context: services, database and shared helpers
    home.py         home, counts, agent, actions, queue, ask, results, trail, undo
    trees.py        trees and suggestions
    people.py       people, facts, marriages, names, parents
    review.py       cases, proposals, appeals, questions, conflicts, deductions
    records.py      artifacts, inbox, readings, files
    searches.py     leads and requests
    sources.py      sources
    system.py       settings, endpoints, tests, OCR, password, export, backup
  agent/
    __init__.py     exports Agent
    core.py         Agent: workers, steps, alarms
    models.py       choosing and asking models
    reading.py      reading, reading again, looking at pictures
    comparing.py    comparing and double-checking
    ruling.py       rulings, second opinions, advice, answers
    planning.py     which person and which search is next
    searching.py    running searches and opening leads
    requests.py     searches prepared for the user
```

## Not reviewed

- **Read only in part or not at all, for time:** `advice.py`, `strategy.py`, `candidates.py`, `circle.py`, `households.py`, `deductions.py`, `estimates.py`, `dates.py`, `names.py`, `places.py`, `fitting.py`, `spellings.py`, `siblings.py`, `skim.py`, `look.py`, `pasted.py`, `printed.py`, `reading.py`, `suggestions.py`, `sourcebook.py`, `coverage.py`, `absence.py`, `copies.py`, `informants.py`, `track.py`, `costs.py`, `digest.py`, `asking.py`, `leads.py`, `judgetest.py`, `modeltest.py`, `ocrmodels.py`, `ocrtext.py`, `migrations.py`, `connectors/census.py`, `files.py`, `own.py`, `policies.py`, most of the other browser modules, most of `style.css`, and the bodies of most tests
- **Skipped by rule:** fonts, sample files and images, and earlier plans in `plan/`
- **Not run:** the app, the tests and the benchmark

# Genealogy agent

A self-hosted web app with a research agent that answers the open questions in a family tree from records, for the user to approve. Python and SQLite, plain JavaScript in the browser, one Docker container. `README.md` explains what it does, `docs/AGENT_SPEC.md` how the agent should work, and `docs/agent_spec_comparison.md` where it differs from that today.

## Commands

Python 3.12 or newer, and Node for ESLint only.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff check .
mypy genealogy_agent
npx --yes eslint@10.16.0 genealogy_agent/static
pytest -q                       # everything, about two minutes
pytest -q tests/test_court.py   # one file
pytest -q web-scrape/tests      # the browser container, see web-scrape/README.md
```

CI runs ruff, mypy, ESLint and pytest, and all must pass. To run the app on <http://localhost:8080>:

```sh
mkdir -p data inbox
GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent
```

## Where things are

Every Python module starts with a line that says what it is for. In `genealogy_agent/`:

| Area | Where |
|---|---|
| Starting, sign-in, static files | `__main__.py`, `app.py`, `sign_in.py` |
| The API, one module per area | `routes/`, with shared helpers in `Context` in `routes/__init__.py` and request bodies in `forms.py` |
| The agent | `agent/`: `core.py` runs the loop, and the other modules are mixins that each hold one part of the work. `guided.py` lets a model choose the next search |
| Sources | `connectors/`. `docs/CONNECTORS.md` explains how to add one, and `policies.py` holds what each site's terms say. `atlas/` has a file for each country's records, and `coverage.py` matches them with the sources |
| Database, undo and format changes | `db.py`, `migrations.py` |
| Trees and people | `tree.py`, `relatives.py`, `suggestions.py`, `stated.py`, `families.py` (further parents), `merging.py`, `photos.py` |
| Family files and the report | `gedcom.py`, `report.py` |
| Records and reading them | `artifacts.py`, `inbox.py`, `reading.py`, `extraction.py`, `pasted.py`, `printed.py`, `ocr.py`, `private.py` (who may be living) |
| Who the parents were | `matching.py`, `court.py`, `proposals.py` |
| Other questions and contradictions | `questions.py`, `conflicts.py`, `deductions.py`, `estimates.py`, `timing.py` (when details were true), `marital.py` (single, married or widowed from record to record) |
| What waits for the user | `waiting.py`, `review.py` |
| Models, settings, backups, the log | `llm.py`, `settings.py`, `backup.py`, `logs.py` |
| Tests of the models | `modeltest.py`, `judgetest.py`, `benchmark.py`, `scorecard.py` |
| The optional browser container | `web-scrape/` at the top of the repository, with its own README, requirements and tests. The app's side is `connectors/browser.py` and `open_page()` in `connectors/pages.py` |
| The browser code | `static/`: `app.js` has the menu and screens, `core.js` the shared helpers |

Tests are in `tests/`, with shared fixtures in `tests/conftest.py`. They use a stand-in model and never the internet.

The code and the database keep older words that the screens no longer use: a case or proposal is a question about someone's parents, an artifact is a record, a deposition is what was read in it, a ruling is the agent's answer, and a lead or request is a search.

## Rules

- **No family details in the repository.** It is public. Tests, examples, commits and pull requests use the Kennedy sample (`genealogy_agent/samples/kennedy.ged`) or invented names, never the owner's records or anything from `data`.
- **The agent approves nothing.** Only the user confirms, rejects or settles something. The agent may add a suggested ancestor, marked as such.
- **What the user entered is known.** The agent does not search for it or replace it. A record that disagrees becomes a conflict.
- **Every change to the tree goes through `db.change()`**, using the `insert`, `update` and `delete` of the object it gives, so that History shows it and it can be undone. A new table that belongs to the tree goes in `TRACKED` in `db.py`.
- **A change to the database format** is a new entry at the end of `MIGRATIONS`. Never edit one that has been released.
- **Full IDs in every address.** Pages and API paths name people, records, trees and searches by their full ID, never by a row number. Use the types in `addresses.py`.
- **Plain words on every screen.** Say question, record and answer, not case, artifact and ruling. Short sentences, no jargon.
- **Source terms are kept.** A site that bars programs gets prepared searches, and one that bars AI has its records kept from every model. The only way around the app's own limits is the user's switch for that source. Never get around a login, a CAPTCHA, a block or `robots.txt`.
- **People who may be living** are not searched for online, and are kept from hosted models, unless the user allows it.
- **Models never supply facts.** What a model reads must be quoted from the record, and plain code checks it.
- **A new setting** needs a default in `settings.py`, a variable in `ENV_SETTINGS` there (`ENV_SECRETS` for a key), and lines in `.env.example`, `compose.yaml` and the table in `README.md`.
- **Say what the code does in the log.** Use `log = logging.getLogger(__name__)`, and plain words, because the Logs page shows it. Details go to `debug`, what was done to `info`, and trouble to `warning` or `exception`. Never log a password, a key, or what was sent to a model.
- **No build step for the browser code.** It is plain ES modules, served as they are. Text is set as text, never as HTML.
- **No Docker image build in CI**, and no published image. People build it themselves.
- **When behavior changes,** update `README.md`, and raise `__version__` in `genealogy_agent/__init__.py`.

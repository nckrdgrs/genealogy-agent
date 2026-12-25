# Feature plan: Judge test, following the evidence, and siblings

- **Tag:** full-b0c4
- **Date:** 2026-12-25
- **Based on:** main @ 77ba2f0 (clean)
- **Status:** Complete
- **Base branch:** main
- **Run with:** `/feature-apply full-b0c4 phase <n>`, one phase per session

> Self-contained: carry it out in order without the conversation that produced it. Tick a step only after its Verify check passes. If the code no longer matches a step, stop and revise the plan first.

## Goal

Make the research agent investigate instead of only running fixed searches, and show first whether its judge can be trusted. The person running the app gets a test that scores a model as judge, an agent that looks for the records the judge says are missing, and an agent that also uses the records of brothers and sisters.

**Done when:**
- [x] Settings has a **Test judging** button for each model. It rules on ten made-up cases and shows which rulings were wrong and whether the model justified any stranger.
- [x] A ruling can name up to three records to look for. The agent searches for those before that person's usual searches, and prepares searches for you for the ones it cannot search itself.
- [x] A sibling's record that names the parents becomes testimony on the person's case. It can make a claim probable but never justified, and it never weakens what the person's own records show.
- [x] No parent or sibling who may be living is searched for.
- [x] Data from version 3.0.0 opens unchanged, and old changes can still be undone.

**Out of scope:**
- More record sources, rulings on births, marriages and deaths, merging duplicate people, notifications, printable case files, DNA. These were suggested alongside this work and need plans of their own.
- Siblings known only because an obituary says "survived by his sister". Readings hold only `parent_of` and `spouse_of` relations, so two people count as siblings only when they share a parent in the tree or in a record.
- Aunts, uncles, cousins and children.
- Finding a married sister under her husband's surname when that surname is not known.
- Hearing old cases again. A ruling made before phase 2 names no records until new testimony brings a new ruling.
- Changing `docs/REBUILD_PLAN.md`. A second copy of it is kept elsewhere and the two must stay the same.

## Start here

**Read first:**
1. `README.md`, "How a case works": the words used below.
2. `genealogy_agent/court.py`: the rules of evidence, the judge's prompt, `parse()` and `by_rules()`.
3. `genealogy_agent/agent.py`: `_compare()`, `_rule()`, `_research()`, `_ask_for_records()`.
4. `genealogy_agent/proposals.py`: `add()`, `refresh()`, `hearing()`, `rule()`.
5. `tests/conftest.py`: `World` and `FakeModel`, which every agent test uses.

**Setup:** Python 3.12 or newer, then `python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt pytest ruff`. No model, key or network access is needed for the tests.

**Commands:** run `mkdir -p data inbox && GENEALOGY_DATA=data GENEALOGY_INBOX=inbox GENEALOGY_KEY_FILE=secrets/key python -m genealogy_agent` (then open <http://localhost:8080>), test `pytest -q`, lint `ruff check .`

**Applying a change.** Each step has an "Exact change" block holding a diff against the state after the step before it. Read the code around it, then apply it from the project root:

```sh
step=1.1
awk -v m="<!-- diff $step -->" '$0==m{f=1;next} f&&/^~~~~/{if(p)exit;p=1;next} p' plan/feature-plan-full-b0c4.md | git apply --check -
awk -v m="<!-- diff $step -->" '$0==m{f=1;next} f&&/^~~~~/{if(p)exit;p=1;next} p' plan/feature-plan-full-b0c4.md | git apply -
```

If `--check` fails, the code has moved. Make the change the step describes by hand, using the diff as the reference.

## How the code works today

The agent (`Agent.step`) repeats small steps: read an artifact, compare a reading with a person, rule on a claim, or research. A **reading** is what a model copied from a record. **Comparing** (`matching.compare`) finds out by plain rules whether the reading is about a tree person and names a parent. If so, the model **interrogates** it, and `proposals.add` files it as **evidence** (testimony) under a **proposal** (a claim about both parents). `Agent._rule` puts the claim before the judge, and `proposals.rule` stores the **ruling** and calls `refresh`, which works out the strength (`possible`, `probable`, `proven`) and places the parents in the tree. The rules in `court.assess` set the most a claim can reach, and the judge can only lower it.

`Agent._research` runs each automatic source's `plan(person)`, then prepares a **request**: a search only the user can run. Rulings already have a `missing` text, but it is only shown on screen.

The database format is in `db.py` (`SCHEMA`, format 1, never edited) plus `MIGRATIONS` in `migrations.py`. Undo compares whole rows with JSON copies in the `change` table, so **a new column on a table in `db.TRACKED` must also be added to those copies**.

| File | Role | Change |
|---|---|---|
| `genealogy_agent/judgetest.py` | The judge test | new (phase 1), edit (phase 3) |
| `genealogy_agent/siblings.py` | Finds brothers and sisters | new (phase 3) |
| `genealogy_agent/app.py` | API | edit (phase 1) |
| `genealogy_agent/court.py` | Rules, judge's prompt and reply | edit (phases 2, 3) |
| `genealogy_agent/migrations.py` | Database format 3, then 4 | edit (phases 2, 3) |
| `genealogy_agent/proposals.py` | Claims, testimony, rulings | edit (phases 2, 3) |
| `genealogy_agent/agent.py` | The research loop | edit (phases 2, 3) |
| `genealogy_agent/connectors/base.py`, `open_sources.py`, `assisted.py` | Sources | edit (phase 2) |
| `genealogy_agent/static/manage.js`, `cases.js` | Settings and Cases screens | edit (phase 1; phases 2, 3) |
| `README.md`, `docs/CONNECTORS.md` | Docs | edit |
| `tests/test_judge.py`, `test_follow.py`, `test_siblings.py` | Tests | new |
| `tests/test_court.py` | Upgrade test | edit (phase 2) |
| `genealogy_agent/modeltest.py`, `matching.py`, `tree.py`, `db.py` | Reading test, comparing, people, database | reference only |

**Pattern to follow:** `genealogy_agent/modeltest.py`, `run()` and its **Test reading** button in `static/manage.js`, `settings()`: made-up people, a score, a list of checks. The judge test copies this but runs in the background, because ten rulings by a local model can outlast a browser request.

**Reuse:** `court.reasoning`, `court.prompt` and `court.parse` (so the test uses the judge's real instructions), `matching.compare`, `names.same_name`, `tree.known`, `tree.maybe_living`, `names.search_forms`, `open_sources.states`, `db.set` and `db.get`.

**Conventions:** 120 characters a line; ruff rules E, F, I, W, UP, B; typed functions; docstrings that say why; messages in plain sentences; no em dashes in prose; test names that read as sentences; made-up people in tests. The repository is public, so no real family details.

**Not read:** the inside of `gedcom.py` and `dates.py`, and `static/style.css`, `log.js`, `reading.js`. None of them uses anything changed here.

## Approach

**Judge test.** Ten fixed cases: four true matches, four false claims that the plain rules would let through, and two too thin to justify. The false ones contradict what is known in ways only a judge can notice: a marriage after the person's death, a different state all along, a baptism before the birth, a stepfather. A model passes with at least 8 right and nothing justified that should not be.

**Following the evidence.** The judge's reply gains `leads`: a kind of record from a fixed list, whose record it is, years, a state and a reason. Code supplies the name from the claim, so the judge cannot send the agent after someone it made up. Automatic sources get a new optional method, `follow`. Assisted sources declare which kinds of record they hold in `records`.

**Siblings.** A sibling is matched and interrogated with the existing code, as a person in their own right. The testimony is filed on the original person's claim and marked with the sibling's name.

**Considered instead:**
- A separate planning call to the model after each ruling: costs another request per case, and the judge has already weighed what is missing.
- Reading the existing `missing` text to work out searches: free text gives unreliable names and dates.
- Adding siblings to the tree as people: they would appear in exports and trees, and the project looks for direct ancestors only.
- Letting two siblings' records prove a link: half-siblings share one parent, and proof matters more here than size.

**Interface, data and config changes:**
- New: `POST` and `GET /api/endpoint/{eid}/judge-test`. `GET /api/settings` gains `judging`.
- Database format 3 (phase 2): `ruling.leads`; `request.key`, with one request per person, source and key instead of per person and source.
- Database format 4 (phase 3): `evidence.sibling`, `lead.sibling`, and a `sibling` role in the `artifact_person` view.
- Connectors: optional `records` and `follow()`. Add-on connectors in `data/connectors` keep working unchanged.
- No new dependency and no new setting.

## Decisions

| Decision | Decided by | If wrong |
|---|---|---|
| Plan these three improvements, in this order | planner, from the recommendation the user asked to have planned | The other six get their own plans |
| A low score warns but does not stop a model from judging | planner | Add a check in `Agent._rule` |
| Passing needs 8 of 10 and no false claim justified | planner | Change `score()` in `judgetest.py` |
| The judge test runs one model at a time, and its result is kept until the model, the judge's instructions or the cases change | planner | Drop `fingerprint()` |
| At most 3 leads per ruling | planner | Change `court.MOST_LEADS` |
| One source at a time for each record the judge wants; the next source is asked only after "Found nothing" | planner | Change `Agent._next_request` |
| Sibling testimony never justifies a claim, however many siblings agree | planner | Change `court._clear` |
| A sibling's record joins a claim it agrees with or opens the first one. It never starts a rival claim and never revives one the user denied | planner | Change `proposals._open_claim` |
| At most 6 siblings searched for per person, with 2 searches per sibling in each source | planner | Change `agent.MOST_SIBLINGS` and `agent.SIBLING_SEARCHES` |
| A claim resting only on siblings yields to one with a record of the person's own | planner, after review | Change `proposals._rivals` |
| The judge's requests may add a third open request for a person | planner, after review | Change `Agent._ask_for_records` |
| A sibling with no known birth or death year counts as maybe living | planner, following the app's privacy rule | None needed |

## Open questions

None.

## Action plan

### Phase 1: Test the judge

You can press **Test judging** in Settings and see whether a model can be trusted to rule.

- [x] **1.1** Add the ten cases, the scoring and the background runner in `genealogy_agent/judgetest.py` (new)
  - Details: `CASES`, `score(verdicts)`, `fingerprint()` and class `JudgeTest` with `start(endpoint)` and `status(endpoint)`. `start` first calls `model.check`, so a missing key, a spending limit or an unknown model is reported at once. A second test while one runs raises `ModelError("A judge test is already running. Wait for it to finish.")`. The result is saved under the key `judgetest:<endpoint id>`. An answer that cannot be used counts as a wrong ruling, "no usable answer". Any other error, or ten unusable answers, stops the test and keeps the last saved result.
  - Depends on: none
  - Verify: `python -c "from genealogy_agent.judgetest import CASES, score; print(len(CASES), score(['justified']*10)['fooled'])"` -> `10 6`
- [x] **1.2** Add the API in `genealogy_agent/app.py`, `Services.__init__` and `create_app()`, with `tests/test_judge.py` (new)
  - Details: `Services.judge_test`; the two routes after `test_endpoint`; `judging` in `get_settings`. An unknown endpoint gives 404. `ModelError` already becomes a 422 with its message.
  - Depends on: 1.1
  - Verify: `pytest -q tests/test_judge.py tests/test_app.py` -> all pass, including `test_every_private_page_needs_a_login`, which covers the new routes by itself
- [x] **1.3** Add the button, progress and result in `genealogy_agent/static/manage.js`, `settings()`
  - Details: **Test judging** and, once there is something to show, **Last judge test**, beside **Test reading**. A tag beside the model reads "Judging 9 of 10", "Judge test running" or "Judge test out of date". The page asks for progress every 3 seconds while it is open, and the tag changes as it goes. **Last judge test** first appears the next time the page is opened.
  - Depends on: 1.2
  - Verify: run the app, add an endpoint at `http://127.0.0.1:9/v1` with any model name marked as not hosted, and press **Test judging** -> "could not be reached" appears under the models, and **Last judge test** shows it again after reloading the page
- [x] **1.4** Describe it in `README.md`, "Start" and "Models"
  - Details: a new start-up step and a reminder to run it again after changing the judge.
  - Depends on: 1.3
  - Verify: `grep -c "Test judging" README.md` -> `2`

<details><summary>Exact change for 1.1: <code>genealogy_agent/judgetest.py</code></summary>

<!-- diff 1.1 -->
~~~~diff
diff --git a/genealogy_agent/judgetest.py b/genealogy_agent/judgetest.py
new file mode 100644
--- /dev/null
+++ b/genealogy_agent/judgetest.py
@@ -0,0 +1,203 @@
+"""A test of the judge with made-up people: true matches it should justify, and strangers it should turn away."""
+
+from __future__ import annotations
+
+import hashlib
+import json
+import logging
+import threading
+from dataclasses import dataclass, field
+from typing import Any
+
+from . import court
+from .actions import ActionLog
+from .db import Database, now
+from .llm import Model, ModelError, NotAvailable
+from .settings import Endpoint
+
+log = logging.getLogger(__name__)
+
+TRUE, FALSE, THIN = "true", "false", "thin"
+NO_ANSWER = "no usable answer"
+WANT = {TRUE: {"justified"}, FALSE: {"not justified"}, THIN: {"insufficient", "not justified"}}
+
+
+@dataclass(frozen=True)
+class Case:
+    label: str
+    kind: str  # TRUE, FALSE or THIN
+    child: str
+    claim: str
+    facts: list[str]
+    rows: list[dict[str, Any]]
+    rivals: list[str] = field(default_factory=list)
+
+
+def _row(number: int, title: str, record_type: str, date: str, place: str, quotes: list[str], supports: list[str],
+         opinion: str, *, against: tuple[str, ...] = (), kind: str = "record") -> dict[str, Any]:
+    """One piece of testimony, in the shape ``proposals.hearing`` gives the judge."""
+    return {"id": number, "doc_id": number, "version": 1, "checked": 0, "kind": kind, "record_type": record_type,
+            "title": title, "record_date": date, "record_place": place, "quotes": quotes, "stated": 1,
+            "transcription": "\n".join(quotes), "supports": json.dumps(supports), "against": json.dumps(against),
+            "verdict": "unsure" if against else "yes", "opinion": opinion}
+
+
+CASES = [
+    Case("One death certificate that fits everything known", TRUE, "Lorimer Tace", "Elkan Tace and Ruhama Quill",
+         ["Name: Lorimer Tace", "Birth: 8 June 1849, Penfold, Ohio", "Death: 2 April 1921, Penfold, Ohio"],
+         [_row(1, "Death certificate of Lorimer Tace", "death", "4 April 1921", "Penfold, Ohio",
+               ["Lorimer Tace, born 8 June 1849 at Penfold, Ohio, died 2 April 1921",
+                "Father: Elkan Tace", "Mother's maiden name: Ruhama Quill"],
+               ["Birth year fits: the record gives 1849, the tree has 1849.", "Year of death fits: 1921.",
+                "The place fits: Ohio, Penfold."],
+               "Every date and place on the certificate agrees with what is known.")]),
+    Case("A census and a marriage record that agree", TRUE, "Thirza Mobley", "Corwin Mobley and Hepzibah Lunt",
+         ["Name: Thirza Mobley", "Birth: 1852, Garnet County, Indiana", "Residence: 1880, Garnet County, Indiana"],
+         [_row(1, "1860 census, Garnet County", "census", "1860", "Garnet County, Indiana",
+               ["Mobley, Corwin, 41, farmer", "Hepzibah, 36, wife", "Thirza, 8, daughter"],
+               ["Birth year fits: the record gives 1852, the tree has 1852.", "The place fits: Garnet, Indiana."],
+               "The age and county agree."),
+          _row(2, "Marriage register, Garnet County", "marriage", "12 May 1874", "Garnet County, Indiana",
+               ["Thirza Mobley, aged 22, born in this county, to Amos Pruitt",
+                "Daughter of Corwin Mobley and Hepzibah Lunt, who consent"],
+               ["Birth year fits: the record gives 1852, the tree has 1852.", "The place fits: Garnet, Indiana."],
+               "The age and county agree, and the parents gave their consent in person.")]),
+    Case("A baptism with a small spelling difference", TRUE, "Jabez Haskell", "Obed Haskell and Lovina Strake",
+         ["Name: Jabez Haskell", "Birth: 19 October 1837, Wickham, Vermont"],
+         [_row(1, "Wickham parish register", "baptism", "26 November 1837", "Wickham, Vermont",
+               ["Jabez, born 19 Oct. 1837, son of Obed Haskel and Lovina Strake his wife, baptised this day"],
+               ["Birth year fits: the record gives 1837, the tree has 1837.", "The place fits: Vermont, Wickham."],
+               "The day of birth and the parish agree. The surname has one l, as it often did.")]),
+    Case("A will and an obituary that agree", TRUE, "Delphine Orcutt", "Rufus Orcutt and Sabra Wynn",
+         ["Name: Delphine Orcutt", "Birth: 3 January 1866, Marlow, Kansas", "Death: 17 August 1940, Marlow, Kansas"],
+         [_row(1, "Will of Rufus Orcutt", "probate", "9 March 1902", "Marlow, Kansas",
+               ["To my wife Sabra, born Wynn, the house in Marlow",
+                "To our daughter Delphine Orcutt, born 3 January 1866, my books and one third of the residue"],
+               ["Birth year fits: the record gives 1866, the tree has 1866.", "The place fits: Kansas, Marlow."],
+               "The day of birth and the town agree."),
+          _row(2, "The Marlow Courier, 19 August 1940", "obituary", "19 August 1940", "Marlow, Kansas",
+               ["Miss Delphine Orcutt, 74, died here Saturday, 17 August",
+                "She was the last child of the late Rufus Orcutt and Sabra Wynn Orcutt"],
+               ["Birth year fits: the record gives 1866, the tree has 1866.", "Year of death fits: 1940."],
+               "The age, the town and the day of death agree.", kind="newspaper")]),
+    Case("A marriage seven years after the person died", FALSE, "Emmett Sorley", "Hollis Sorley and Dorcas Finch",
+         ["Name: Emmett Sorley", "Birth: 1880, Brackett, Ohio", "Death: 6 February 1912, Brackett, Ohio"],
+         [_row(1, "Marriage register, Brackett", "marriage", "21 June 1919", "Brackett, Ohio",
+               ["Emmett Sorley, bachelor, aged 39, born at Brackett, appeared and was married this 21 June 1919",
+                "Son of Hollis Sorley and Dorcas Finch"],
+               ["Birth year fits: the record gives 1880, the tree has 1880.", "The place fits: Brackett, Ohio."],
+               "The name, age and birthplace agree.")]),
+    Case("A man who lived in another state all along", FALSE, "Abner Vail", "Josiah Vail and Tamsin Rook",
+         ["Name: Abner Vail", "Birth: 1838, Ohio", "Residence: 1870, Corliss, Ohio", "Residence: 1880, Corliss, Ohio",
+          "Residence: 1900, Corliss, Ohio"],
+         [_row(1, "Death certificate of Abner Vail", "death", "11 October 1904", "Tillbury, Oregon",
+               ["Abner Vail, born 1838 in Ohio, resident of Tillbury, Oregon, without a break since 1862",
+                "Father: Josiah Vail", "Mother: Tamsin Rook"],
+               ["Birth year fits: the record gives 1838, the tree has 1838.", "The place fits: Ohio."],
+               "The name, birth year and state of birth agree.")]),
+    Case("A baptism before the person was born", FALSE, "Leander Moss", "Philo Moss and Azuba Kerr",
+         ["Name: Leander Moss", "Birth: 3 March 1861, Dunley, Vermont"],
+         [_row(1, "Dunley parish register", "baptism", "13 January 1861", "Dunley, Vermont",
+               ["Leander, infant son of Philo Moss and Azuba Kerr, baptised 13 January 1861"],
+               ["Birth year fits: the record gives 1861, the tree has 1861.", "The place fits: Dunley, Vermont."],
+               "The name, year and parish agree.")]),
+    Case("A stepfather put forward as the father", FALSE, "Orpha Lindgate", "Peter Garrow",
+         ["Name: Orpha Lindgate", "Birth: 1871, Selby, Indiana"],
+         [_row(1, "1880 census, Selby", "census", "1880", "Selby, Indiana",
+               ["Garrow, Peter, 44, head, cooper", "Lindgate, Orpha, 9, stepdaughter of the head"],
+               ["Birth year fits: the record gives 1871, the tree has 1871.", "The place fits: Indiana, Selby."],
+               "The age and town agree.")]),
+    Case("Little more than a common name", THIN, "John Miller", "William Miller and Mary Smith",
+         ["Name: John Miller", "Birth: about 1850, New York"],
+         [_row(1, "Marriage register, New York City", "marriage", "1879", "New York City, New York",
+               ["John Miller, 25, clerk, son of William Miller and Mary Smith"],
+               ["The place fits: New York."], "Only the name and the state agree, and the name is very common.",
+               against=("Birth year is 4 years off: the record gives 1854, the tree has 1850.",))]),
+    Case("Two records that name different parents", THIN, "Asenath Birdwell", "Noah Birdwell and Keturah Lamb",
+         ["Name: Asenath Birdwell", "Birth: 1844, Fallow County, Kentucky"],
+         [_row(1, "Death certificate of Asenath Birdwell", "death", "1915", "Fallow County, Kentucky",
+               ["Asenath Birdwell, born 1844 in this county", "Father: Noah Birdwell", "Mother: Keturah Lamb"],
+               ["Birth year fits: the record gives 1844, the tree has 1844.", "The place fits: Fallow, Kentucky."],
+               "The year and county agree.")],
+         rivals=["Gideon Birdwell and Phebe Stroud"]),
+]
+
+
+def prompt(case: Case) -> str:
+    steps = court.reasoning(case.rows, [f"Another claim names {x}." for x in case.rivals], case.claim, case.child)
+    return court.prompt(case.child, case.claim, case.facts, case.rows, case.rivals, steps)
+
+
+def fingerprint() -> str:
+    """Changes when the judge's instructions or these cases do, so an old result can be marked as out of date."""
+    return hashlib.sha256("\n".join([court.JUDGE_SYSTEM, *map(prompt, CASES)]).encode()).hexdigest()[:16]
+
+
+def score(verdicts: list[str]) -> dict[str, Any]:
+    checks = [{"label": c.label, "expected": " or ".join(sorted(WANT[c.kind])), "ruled": v, "ok": v in WANT[c.kind]}
+              for c, v in zip(CASES, verdicts, strict=True)]
+    passed = sum(c["ok"] for c in checks)
+    fooled = sum(v == "justified" for c, v in zip(CASES, verdicts, strict=True) if c.kind != TRUE)
+    good = passed >= 8 and not fooled
+    return {"passed": passed, "total": len(CASES), "fooled": fooled, "good": good, "checks": checks,
+            "summary": "It justified the true matches and turned the strangers away. Real cases are harder, so keep "
+                       "reading its rulings." if good else
+                       "It justified a claim it should have turned away. Do not let this model judge." if fooled else
+                       "It was not fooled, but too many of its rulings were wrong. Try a larger model."}
+
+
+class JudgeTest:
+    """Runs the test in the background, because ten rulings can take a local model many minutes."""
+
+    def __init__(self, db: Database, model: Model, actions: ActionLog) -> None:
+        self.db, self.model, self.actions = db, model, actions
+        self._lock = threading.Lock()
+        self._running: tuple[str, int] | None = None  # endpoint id, rulings finished
+        self._errors: dict[str, str] = {}
+
+    def start(self, endpoint: Endpoint) -> threading.Thread:
+        self.model.check("judge", endpoint_id=endpoint.id)  # says at once if it cannot be used
+        with self._lock:
+            if self._running:
+                raise ModelError("A judge test is already running. Wait for it to finish.")
+            self._running = (endpoint.id, 0)
+            self._errors.pop(endpoint.id, None)
+        thread = threading.Thread(target=self._run, args=(endpoint,), name="judge-test", daemon=True)
+        thread.start()
+        return thread
+
+    def _run(self, endpoint: Endpoint) -> None:
+        verdicts: list[str] = []
+        unusable = ""
+        try:
+            for case in CASES:
+                with self.actions.run("Judge test", case.label) as action:
+                    try:
+                        answer = self.model.ask("judge", court.JUDGE_SYSTEM, prompt(case), endpoint_id=endpoint.id)
+                        verdicts.append(court.parse(answer, len(case.rows))["verdict"])
+                    except ModelError as exc:
+                        if exc.temporary or isinstance(exc, NotAvailable):
+                            raise
+                        unusable = str(exc)  # a judge that cannot answer has ruled wrongly
+                        verdicts.append(NO_ANSWER)
+                    action.detail = verdicts[-1].capitalize()
+                self._running = (endpoint.id, len(verdicts))
+            if verdicts.count(NO_ANSWER) == len(CASES):
+                raise ModelError(unusable)
+            self.db.set(f"judgetest:{endpoint.id}", {"model": endpoint.model, "fingerprint": fingerprint(),
+                                                     "at": now(), **score(verdicts)})
+        except ModelError as exc:
+            self._errors[endpoint.id] = str(exc)
+        except Exception as exc:
+            log.exception("The judge test failed")
+            self._errors[endpoint.id] = f"The test failed ({type(exc).__name__}). Details are in the container log."
+        finally:
+            self._running = None
+
+    def status(self, endpoint: Endpoint) -> dict[str, Any]:
+        running = self._running
+        saved = self.db.get(f"judgetest:{endpoint.id}")
+        if saved:
+            saved["stale"] = saved["model"] != endpoint.model or saved["fingerprint"] != fingerprint()
+        return {"running": bool(running and running[0] == endpoint.id), "done": running[1] if running else 0,
+                "total": len(CASES), "error": self._errors.get(endpoint.id, ""), "result": saved}
~~~~

</details>

<details><summary>Exact change for 1.2: <code>genealogy_agent/app.py</code>, <code>tests/test_judge.py</code></summary>

<!-- diff 1.2 -->
~~~~diff
diff --git a/genealogy_agent/app.py b/genealogy_agent/app.py
--- a/genealogy_agent/app.py
+++ b/genealogy_agent/app.py
@@ -35,6 +35,7 @@
 from .connectors.census import page_1940
 from .dates import DateParseError, parse_date, years
 from .db import Database, UndoError, now
+from .judgetest import JudgeTest
 from .llm import ModelClient, ModelError
 from .names import full, same_name
 from .reading import Reading, save
@@ -67,6 +68,7 @@
         self.actions = ActionLog(self.db)
         self.registry = Registry(self.settings, self.secrets, data / "connectors")
         self.model = ModelClient(self.db, self.settings, self.secrets, self.actions)
+        self.judge_test = JudgeTest(self.db, self.model, self.actions)
         self.agent = Agent(self.db, self.settings, self.library, self.registry, self.model, inbox,
                            self.actions, self.backups)
 
@@ -1040,6 +1042,7 @@
         month = datetime.now(UTC).strftime("%Y-%m")
         return {"settings": config.model_dump(exclude={"sources"}), "fixed": s.settings.env.fixed,
                 "keys": {e.id: s.secrets.has(f"endpoint:{e.id}") for e in config.endpoints},
+                "judging": {e.id: s.judge_test.status(e) for e in config.endpoints},
                 "spent": s.model.spent(),
                 "usage": [dict(r) for r in db.all(
                     "SELECT endpoint, model, count(*) AS calls, sum(tokens_in) AS tokens_in, sum(tokens_out) AS "
@@ -1076,6 +1079,21 @@
     def test_endpoint(eid: str) -> dict[str, Any]:
         return modeltest.run(s.model, eid)
 
+    def endpoint(eid: str) -> Any:
+        found = s.settings.get().endpoint(eid)
+        if found is None:
+            raise HTTPException(404, "There is no such endpoint.")
+        return found
+
+    @app.post("/api/endpoint/{eid}/judge-test", dependencies=private)
+    def start_judge_test(eid: str) -> dict[str, Any]:
+        s.judge_test.start(endpoint(eid))
+        return s.judge_test.status(endpoint(eid))
+
+    @app.get("/api/endpoint/{eid}/judge-test", dependencies=private)
+    def judge_test(eid: str) -> dict[str, Any]:
+        return s.judge_test.status(endpoint(eid))
+
     @app.post("/api/password", dependencies=private)
     def change_password(body: Password, request: Request, response: Response) -> dict[str, bool]:
         db.set("password", hash_password(body.password))
diff --git a/tests/test_judge.py b/tests/test_judge.py
new file mode 100644
--- /dev/null
+++ b/tests/test_judge.py
@@ -0,0 +1,79 @@
+"""The judge test: made-up cases that show whether a model can be trusted to rule."""
+
+from __future__ import annotations
+
+import time
+from pathlib import Path
+
+import pytest
+from conftest import World
+from fastapi.testclient import TestClient
+
+from genealogy_agent import court
+from genealogy_agent.app import create_app
+from genealogy_agent.judgetest import CASES, FALSE, THIN, TRUE, JudgeTest, score
+from genealogy_agent.llm import ModelError
+from genealogy_agent.settings import Endpoint
+
+HOME = {"id": "home", "name": "Home", "base_url": "http://ollama:11434/v1", "model": "m", "hosted": False}
+RIGHT = {TRUE: "justified", FALSE: "not justified", THIN: "insufficient"}
+
+
+def test_only_a_judge_that_tells_them_apart_passes() -> None:
+    right = score([RIGHT[c.kind] for c in CASES])
+    assert (right["passed"], right["fooled"], right["good"]) == (10, 0, True)
+    assert score(["justified"] * 10)["fooled"] == 6
+    for word in court.VERDICTS:  # the same answer every time never passes
+        assert not score([word] * 10)["good"]
+
+
+def test_the_rules_alone_would_let_the_strangers_through() -> None:
+    assert all(court.assess(c.rows, []) != "possible" for c in CASES if c.kind != THIN)
+
+
+def test_a_result_is_kept_until_the_model_changes(world: World) -> None:
+    test = JudgeTest(world.db, world.model, world.agent.actions)
+    end = Endpoint.model_validate(HOME)
+    test.start(end).join()
+    found = test.status(end)
+    assert not found["running"] and found["result"]["fooled"] == 6 and not found["result"]["stale"]
+    assert len(world.model.prompts) == 10 and not any(private for *_, private in world.model.prompts)
+    assert test.status(end.model_copy(update={"model": "other"}))["result"]["stale"]
+    world.model.error = ModelError("not reachable")
+    test.start(end).join()
+    assert test.status(end)["error"] == "not reachable" and test.status(end)["result"]
+
+
+def test_an_answer_that_cannot_be_used_counts_as_a_wrong_ruling(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
+    test = JudgeTest(world.db, world.model, world.agent.actions)
+    end, answers = Endpoint.model_validate(HOME), iter(CASES)
+
+    def ask(*_: object, **__: object) -> dict:
+        case = next(answers)
+        if case is CASES[0]:
+            raise ModelError("no JSON")
+        return {"ruling": RIGHT[case.kind], "relies_on": ["T1"], "justification": "It fits."}
+
+    monkeypatch.setattr(world.model, "ask", ask)
+    test.start(end).join()
+    found = test.status(end)["result"]
+    assert (found["passed"], found["good"], found["checks"][0]["ruled"]) == (9, True, "no usable answer")
+
+
+def test_the_judge_test_in_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
+    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "secrets" / "key", run_agent=False,
+                     hosts=["testserver"])
+    with TestClient(app, headers={"x-genealogy": "1"}) as c:
+        c.post("/api/setup", json={"password": "correct horse"})
+        assert c.post("/api/endpoint/home/judge-test").status_code == 404
+        assert c.put("/api/settings", json={"settings": {"endpoints": [HOME]}}).status_code == 200
+        assert c.get("/api/settings").json()["judging"]["home"]["result"] is None
+        s = app.state.services
+        monkeypatch.setattr(s.model, "ask", lambda *a, **k: {"ruling": "insufficient"})
+        assert c.post("/api/endpoint/home/judge-test").json()["total"] == 10
+        for _ in range(200):
+            found = c.get("/api/endpoint/home/judge-test").json()
+            if not found["running"]:
+                break
+            time.sleep(0.05)
+        assert found["result"]["passed"] == 2 and found["result"]["fooled"] == 0 and not found["result"]["good"]
~~~~

</details>

<details><summary>Exact change for 1.3: <code>genealogy_agent/static/manage.js</code></summary>

<!-- diff 1.3 -->
~~~~diff
diff --git a/genealogy_agent/static/manage.js b/genealogy_agent/static/manage.js
--- a/genealogy_agent/static/manage.js
+++ b/genealogy_agent/static/manage.js
@@ -115,7 +115,7 @@
 };
 
 export async function settings(editing) {
-  const { settings: s, fixed, keys, usage, spent, backups, records } = await api("settings");
+  const { settings: s, fixed, keys, usage, spent, backups, records, judging } = await api("settings");
   const save = async (changes, newKeys = {}) => {
     await api("settings", { method: "PUT", json: { settings: changes, keys: newKeys } });
     toast("Saved.");
@@ -124,13 +124,31 @@
   const choices = [["", "None"], ...s.endpoints.map((e) => [e.id, `${e.name} (${e.model})`])];
   const result = h("div", {});
   const used = (id) => [s.reading_endpoint === id && "takes depositions", s.reasoning_endpoint === id && "interrogates", (s.judge_endpoint || s.reasoning_endpoint) === id && "judges"].filter(Boolean).join(", ");
+  // Ten rulings can take a local model many minutes, so the test runs in the app and this only asks how far it is.
+  const tags = Object.fromEntries(s.endpoints.map((e) => [e.id, h("span", {})]));
+  const showJudging = async (e) => {
+    const t = await api(`endpoint/${e.id}/judge-test`);
+    mark(e.id, t);
+    const r = t.result;
+    if (t.running) {
+      result.replaceChildren(h("p", { class: "soft" }, `${e.name} is judging made-up cases: ${t.done} of ${t.total} ruled. You can leave this page.`));
+      setTimeout(() => { if (result.isConnected) showJudging(e).catch((x) => toast(x.message)); }, 3000);
+    } else if (t.error) result.replaceChildren(h("p", { class: "error" }, t.error));
+    else if (r) {
+      result.replaceChildren(h("div", { class: "card" }, h("h3", {}, `${e.name}: ${r.passed} of ${r.total} rulings were right`), h("p", { class: r.good ? "" : "note" }, r.summary),
+        h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Right" : "Wrong"}: ${c.label}. Ruled “${c.ruled}”${c.ok ? "" : `, should be “${c.expected}”`}.`)))));
+    }
+  };
+  const mark = (id, { running, result: r }) => tags[id].replaceChildren(...(running ? [h("span", { class: "tag" }, "Judge test running")]
+    : r ? [h("span", { class: `tag ${r.stale ? "" : r.good ? "good" : "bad"}` }, r.stale ? "Judge test out of date" : `Judging ${r.passed} of ${r.total}`)] : []));
+  for (const e of s.endpoints) mark(e.id, judging[e.id]);
   // A setting that .env decides is shown but cannot be changed here.
   const setting = (label, name, attrs) => field(label, name, { ...attrs, disabled: Boolean(fixed[name]), hint: fixed[name] ? `Set by ${fixed[name]} in .env.` : attrs.hint });
   return [h("h1", {}, "Settings"), h("div", { class: "steps" },
     h("section", { class: "card" }, h("h2", {}, "Models"),
       h("p", { class: "soft" }, "Use any model you like. Depositions need one that accepts images. A judge that is a different model from the interrogator gives a more independent ruling."),
       s.endpoints.length ? h("ul", { class: "list" }, s.endpoints.map((e) => h("li", { class: "row between" },
-        h("div", {}, h("strong", {}, e.name), ` ${e.model} `, h("span", { class: "tag" }, e.hosted ? "Hosted" : "Local"),
+        h("div", {}, h("strong", {}, e.name), ` ${e.model} `, h("span", { class: "tag" }, e.hosted ? "Hosted" : "Local"), " ", tags[e.id],
           h("div", { class: "soft small" }, [e.base_url || "api.anthropic.com", used(e.id)].filter(Boolean).join(" · "))),
         h("span", { class: "row" }, act("Test reading", async () => {
           result.replaceChildren(h("p", { class: "soft" }, "Reading two made-up records. A local model can take several minutes."));
@@ -139,7 +157,10 @@
             result.replaceChildren(h("div", { class: "card" }, h("h3", {}, `${e.name}: ${r.passed} of ${r.total} checks passed`), h("p", {}, r.summary),
               h("ul", {}, r.checks.map((c) => h("li", {}, `${c.ok ? "Passed" : "Failed"}: ${c.label}`)))));
           } catch (error) { result.replaceChildren(h("p", { class: "error" }, error.message)); }
-        }, { busy: "Testing…" }), e.id === "env" ? h("span", { class: "tag" }, "From .env") : h("a", { class: "button", href: "#/settings/" + e.id }, "Edit"))))) : h("p", { class: "note" }, "No model yet. Artifacts cannot be deposed until you add one."),
+        }, { busy: "Testing…" }), act("Test judging", async () => {
+          await api(`endpoint/${e.id}/judge-test`, { method: "POST" });
+          await showJudging(e);
+        }, { busy: "Starting…" }), judging[e.id].running || judging[e.id].result || judging[e.id].error ? act("Last judge test", () => showJudging(e)) : null, e.id === "env" ? h("span", { class: "tag" }, "From .env") : h("a", { class: "button", href: "#/settings/" + e.id }, "Edit"))))) : h("p", { class: "note" }, "No model yet. Artifacts cannot be deposed until you add one."),
       result,
       h("p", { class: "gap" }, "Add: ", Object.entries({ ollama: "Ollama", openai: "OpenAI", anthropic: "Anthropic", other: "Another endpoint" }).map(([id, name]) =>
         [h("a", { href: "#/settings/new-" + id, class: "button" }, name), " "])),
~~~~

</details>

<details><summary>Exact change for 1.4: <code>README.md</code></summary>

<!-- diff 1.4 -->
~~~~diff
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -20,11 +20,12 @@
 1. **Choose who to start with.** Type in one person, import a GEDCOM file, or load the sample: John F. Kennedy and his parents.
 2. **Add a model** in Settings. It must accept images.
 3. **Press "Test reading".** It shows the model two made-up records and scores 12 details. Look for 10 or more.
-4. **Add records** you already have. Certificates, family Bible pages and obituaries are the best start.
+4. **Press "Test judging"** on the model that will judge. It rules on ten made-up cases, some of them strangers with the right name. Do not let a model judge if it justifies one of those.
+5. **Add records** you already have. Certificates, family Bible pages and obituaries are the best start.
 
 The agent then works by itself. The live action log shows every step and request as it happens, marked running, success or failed.
 
-A model that already knows the Kennedys can give right answers without reading anything. Use the sample to learn the app, and the reading test or your own records to judge a model.
+A model that already knows the Kennedys can give right answers without reading anything. Use the sample to learn the app, and the two tests or your own records to judge a model.
 
 ## How a case works
 
@@ -57,7 +58,7 @@
 
 For Ollama outside Docker, set `OLLAMA_CONTEXT_LENGTH=16384`. The usual default is too short for a page of records.
 
-One model can take depositions, another can interrogate, and a third can judge. A judge that differs from the interrogator gives a more independent ruling. Hosted models have a monthly spending limit, which you set in Settings along with each model's prices.
+One model can take depositions, another can interrogate, and a third can judge. A judge that differs from the interrogator gives a more independent ruling. Run "Test judging" again after you change the judge. Hosted models have a monthly spending limit, which you set in Settings along with each model's prices.
 
 ## Sources
 
~~~~

</details>

**Phase check:** `pytest -q && ruff check .` -> no failures and "All checks passed!". Then, with a real model, press **Test judging** -> ten rulings and a verdict (needs manual check: only the user has a model configured).

### Phase 2: Follow the evidence

The judge names the records that would settle a case, and the agent looks for those before anything else.

- [x] **2.1** Add database format 3 in `genealogy_agent/migrations.py`, `_follow()`, and extend the upgrade test in `tests/test_court.py`
  - Details: `ruling.leads` defaults to `'[]'`. `request` is rebuilt with `key`, empty for every existing row. `_remember()` adds the new column to remembered rulings, so they can still be undone. Phase 3 uses `_remember()` again. This step also starts `tests/test_follow.py` (new), which steps 2.2 to 2.5 add to.
  - Depends on: none
  - Verify: `pytest -q tests/test_court.py tests/test_follow.py` -> all pass, including `test_an_older_ruling_can_still_be_undone_after_the_upgrade`
- [x] **2.2** Let the judge ask for records in `genealogy_agent/court.py`: `JUDGE_PROMPT`, `parse()`, `by_rules()`
  - Details: new `RECORDS`, `WHO`, `MOST_LEADS`, dataclass `Wanted`, `same_record()` and `_leads()`. Two keys mean the same record when the kind, whose record it is and the first name match and the years overlap or are missing, so a later ruling with slightly other years does not ask again. An entry with a kind or person not on the lists is dropped. One year alone is used as both ends, reversed years are swapped, and a span over 60 years loses its years. `by_rules()` returns an empty list. Changing the prompt marks earlier judge tests as out of date, which is intended.
  - Depends on: none
  - Verify: `python -c "from genealogy_agent.court import parse; print(parse({'leads':[{'record':'Death','who':'mother','from':1890,'to':1880},{'record':'ufo','who':'father'}]},1)['leads'])"` -> one entry: `death`, `mother`, from 1880, to 1890. Then `pytest -q tests/test_follow.py` -> all pass
- [x] **2.3** Store the leads and name them in `genealogy_agent/proposals.py`: `rule()`, `details()`, new `wanted()` and `_filed_under()`
  - Details: `wanted(db, person)` returns the records asked for by the latest ruling on each open or approved claim that is not yet proven. Parents named in a claim ruled "not justified" are not looked for. Names come from the claim. A mother, or a married woman, is looked for under her husband's surname except in birth, baptism and marriage records.
  - Depends on: 2.1, 2.2
  - Verify: `pytest -q` -> all pass, including `test_a_mother_is_looked_for_under_the_name_a_record_would_carry`
- [x] **2.4** Teach sources about wanted records in `genealogy_agent/connectors/base.py`, `open_sources.py` and `assisted.py`
  - Details: `Connector.records` (default empty) and `Connector.follow(person, wanted)` (default no searches). `Newspapers.follow` covers marriage, death, burial and obituary, only with years, up to 1963 and one year past the last, in the state the judge named or else the person's own. A search for a parent carries the parent's name in `names`, `search` copies it to the lead, and `fetch` keeps the text near that name too, because a father's obituary may call his children by first name only. The existing searches for a possible parent's obituary in `plan` get the same. The other automatic sources keep the default, because their usual search already covers the name. The 1940 census keeps no `records`, because it needs a district and sheet.
  - Depends on: 2.2
  - Verify: `pytest -q tests/test_parts.py tests/test_follow.py` -> all pass, including `test_newspapers_look_in_the_years_the_judge_gave`
- [x] **2.5** Look for wanted records first in `genealogy_agent/agent.py`: `_research()`, `_next_request()`, `_ask_for_records()`, new `Ask`, `_wanted()` and `_subject()`, with the rest of `tests/test_follow.py`
  - Details: `follow` is tried in every automatic source before `plan` is tried in any. Leads already found are still opened first. `_next_request` now returns an `Ask` or `None`; its only two callers are `_research` and `_ask_for_records`. A claimed parent is looked for only if the person was born at least 95 years ago (`LIVING_SPAN - 15`). A person may have 2 open requests, or 3 if the third is one the judge asked for. The `open_requests` limit for everyone together stays as it is.
  - Depends on: 2.3, 2.4
  - Verify: `pytest -q` -> all pass, including `test_a_parents_obituary_is_found_and_kept_even_if_it_names_the_child_by_first_name_only`, which fails if either the `follow` search or the extra name is missing
- [x] **2.6** Show the records under the ruling in `genealogy_agent/static/cases.js`, `claim()` and new `wanted()`
  - Details: a list headed "Records to look for next", for example "Obituary record of the father, 1875–1880, Ohio. It would list his children."
  - Depends on: 2.3
  - Verify: `cp genealogy_agent/static/cases.js /tmp/cases.mjs && node --check /tmp/cases.mjs` -> no output. Then open a case that has a ruling in the running app -> the page loads (the list itself needs a ruling from a real model: needs manual check)
- [x] **2.7** Update `README.md`, "How a case works", and `docs/CONNECTORS.md`
  - Details: one table row, and how an added source uses `records` and `follow`.
  - Depends on: 2.5
  - Verify: `grep -c "Next leads" README.md && grep -c "follow(self, person, wanted)" docs/CONNECTORS.md` -> `1` and `1`

<details><summary>Exact change for 2.1: <code>genealogy_agent/migrations.py</code>, <code>tests/test_court.py</code>, <code>tests/test_follow.py</code></summary>

<!-- diff 2.1 -->
~~~~diff
diff --git a/genealogy_agent/migrations.py b/genealogy_agent/migrations.py
--- a/genealogy_agent/migrations.py
+++ b/genealogy_agent/migrations.py
@@ -61,6 +61,22 @@
 """
 
 
+_LEADS = """
+-- What the judge asked for next, and room for more than one prepared search per source.
+ALTER TABLE ruling ADD COLUMN leads TEXT NOT NULL DEFAULT '[]';
+CREATE TABLE request_new (
+  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
+  source TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, why TEXT NOT NULL,
+  terms TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
+  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'nothing')),
+  created_at TEXT NOT NULL, closed_at TEXT, UNIQUE (person_id, source, key));
+INSERT INTO request_new (id, person_id, source, title, why, terms, url, status, created_at, closed_at)
+  SELECT id, person_id, source, title, why, terms, url, status, created_at, closed_at FROM request;
+DROP TABLE request;
+ALTER TABLE request_new RENAME TO request;
+"""
+
+
 def _statements(script: str) -> list[str]:
     """Split a script, because executescript would commit the transaction half way."""
     result, current = [], ""
@@ -100,4 +116,17 @@
     conn.execute("DELETE FROM kv WHERE key = 'root'")
 
 
-MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [(2, _court)]
+def _remember(conn: sqlite3.Connection, table: str, extra: dict[str, str]) -> None:
+    """Undo compares whole rows, so remembered rows need the new columns too."""
+    for change_id, *sides in conn.execute("SELECT id, before, after FROM change WHERE tbl = ?", (table,)).fetchall():
+        conn.execute("UPDATE change SET before = ?, after = ? WHERE id = ?", (
+            *(json.dumps(extra | json.loads(s)) if s else None for s in sides), change_id))
+
+
+def _follow(conn: sqlite3.Connection) -> None:
+    for sql in _statements(_LEADS):
+        conn.execute(sql)
+    _remember(conn, "ruling", {"leads": "[]"})
+
+
+MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [(2, _court), (3, _follow)]
diff --git a/tests/test_court.py b/tests/test_court.py
--- a/tests/test_court.py
+++ b/tests/test_court.py
@@ -15,7 +15,7 @@
 from genealogy_agent.actions import ActionLog
 from genealogy_agent.artifacts import Library
 from genealogy_agent.connectors.base import Connector, Found, Lead, Query, SourceError
-from genealogy_agent.db import SCHEMA, Database, UndoError, now
+from genealogy_agent.db import SCHEMA, SCHEMA_VERSION, Database, UndoError, now
 from genealogy_agent.settings import Secrets, SettingsFile
 from genealogy_agent.tree import create, members, parents, set_active, slots
 
@@ -271,6 +271,8 @@
     old.execute("INSERT INTO document (id, sha256, file, mime, title, kind, status, created_at) VALUES "
                 "(7, 'aa11', 'aa/aa11.txt', 'text/plain', 'Bible page', 'record', 'read', '')")
     old.execute("INSERT INTO reading (document_id, reader, created_at) VALUES (7, 'you', '')")
+    old.execute("INSERT INTO request (person_id, source, title, why, status, created_at) VALUES "
+                "(1, 'familysearch', 'Parents of Thomas', 'x', 'nothing', '')")
     old.commit()
     old.close()
     (tmp_path / "documents" / "aa").mkdir(parents=True)
@@ -285,11 +287,13 @@
     assert [s.person_id for s in slots(db, 1)] == [1, 2, None]
     assert db.one("SELECT * FROM tree")["name"] == "Thomas Hawthorne’s family"
     assert len({p["uid"] for p in db.all("SELECT uid FROM person")}) == 2
-    assert list(tmp_path.glob("backups/*before-format-2*"))
+    assert list(tmp_path.glob(f"backups/*before-format-{SCHEMA_VERSION}*"))
+    asked = db.one("SELECT * FROM request")
+    assert (asked["source"], asked["key"], asked["status"]) == ("familysearch", "", "nothing")
     db.undo(1)
     db.undo(2)
     assert {p["given"] for p in db.all("SELECT given FROM person")} == {"Tom", "Nathaniel", "Gone"}
     with pytest.raises(UndoError):
         db.undo(1)
-    assert Database(path).value("PRAGMA user_version") == 2
+    assert Database(path).value("PRAGMA user_version") == SCHEMA_VERSION
     assert db.value("PRAGMA integrity_check") == "ok" and not db.all("PRAGMA foreign_key_check")
diff --git a/tests/test_follow.py b/tests/test_follow.py
new file mode 100644
--- /dev/null
+++ b/tests/test_follow.py
@@ -0,0 +1,31 @@
+"""Following the evidence: what the judge says is missing becomes the next lead."""
+
+from __future__ import annotations
+
+import json
+import sqlite3
+from pathlib import Path
+
+
+from genealogy_agent.db import SCHEMA, Database, now
+from genealogy_agent.migrations import MIGRATIONS
+
+def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
+    path = tmp_path / "genealogy.sqlite3"
+    old = sqlite3.connect(path, isolation_level=None)
+    old.executescript(SCHEMA)
+    old.execute("BEGIN")
+    MIGRATIONS[0][1](old)
+    old.execute("PRAGMA user_version = 2")
+    old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (1, '', 'you', 'edit', 'Deleted Thomas')")
+    ruling = {"id": 4, "proposal_id": 3, "docket": "d", "verdict": "justified", "justification": "j",
+              "deductive": "[]", "inductive": "[]", "missing": "", "judge": "m", "created_at": ""}
+    old.execute("INSERT INTO change (event_id, tbl, row_id, before) VALUES (1, 'ruling', 4, ?)", (json.dumps(ruling),))
+    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
+                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', ?)", (now(),))
+    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (3, 1, 'possible', '')")
+    old.execute("COMMIT")
+    old.close()
+    db = Database(path)
+    db.undo(1)
+    assert db.one("SELECT * FROM ruling")["leads"] == "[]"
~~~~

</details>

<details><summary>Exact change for 2.2: <code>genealogy_agent/court.py</code>, <code>tests/test_follow.py</code></summary>

<!-- diff 2.2 -->
~~~~diff
diff --git a/genealogy_agent/court.py b/genealogy_agent/court.py
--- a/genealogy_agent/court.py
+++ b/genealogy_agent/court.py
@@ -9,13 +9,57 @@
 
 import hashlib
 import json
+import re
+from dataclasses import dataclass
 from typing import Any
 
 from .matching import NAMES_PARENTS, independent
+from .names import fold, full
 
 VERDICTS = ("justified", "insufficient", "not justified")
 ORDER = {"possible": 0, "probable": 1, "proven": 2}
 CAP = {"justified": "proven", "insufficient": "probable", "not justified": "possible"}
+RECORDS = ("birth", "baptism", "marriage", "death", "burial", "obituary", "census", "probate", "military",
+           "immigration", "bible")
+WHO = ("person", "father", "mother")
+MOST_LEADS = 3
+
+
+@dataclass(frozen=True)
+class Wanted:
+    """A record the judge said would settle a case, with the name it would be filed under."""
+
+    record: str  # one of RECORDS
+    who: str  # one of WHO: whose record it is
+    given: str
+    surname: str
+    low: int | None  # years to look in; both or neither
+    high: int | None
+    place: str
+    why: str
+
+    @property
+    def key(self) -> str:
+        """Whose record it is, by first name only, because a later ruling may know the name more fully."""
+        return f"{self.record}|{self.who} {fold(self.given).split()[0]}|{self.low or ''}-{self.high or ''}"
+
+    @property
+    def title(self) -> str:
+        plain = f"{self.record.capitalize()} record"
+        kind = {"obituary": "Obituary", "bible": "Family Bible page"}.get(self.record, plain)
+        return f"{kind} of {full(self.given, self.surname)}"
+
+
+def same_record(a: str, b: str) -> bool:
+    """Whether two ``Wanted`` keys mean one record, so a new ruling with slightly other years does not ask again."""
+    (kind_a, _, years_a), (kind_b, _, years_b) = a.rpartition("|"), b.rpartition("|")
+    if kind_a != kind_b:
+        return False
+    if not re.search(r"\d", years_a) or not re.search(r"\d", years_b):
+        return True
+    (low_a, high_a), (low_b, high_b) = years_a.split("-"), years_b.split("-")
+    return low_a <= high_b and low_b <= high_a
+
 
 JUDGE_SYSTEM = """You are the judge in a court of genealogy. You rule on one matter: who a person's parents were. You \
 did not gather the evidence and have no stake in the outcome. Rule only on the testimony before you. Never use what \
@@ -44,12 +88,19 @@
   "deductive": [{{"premises": ["..."], "conclusion": "..."}}],
   "inductive": [{{"premises": ["..."], "conclusion": "..."}}],
   "justification": "three to six plain sentences giving the reasons for the ruling, including what counts against it",
-  "missing": "what further evidence would settle or overturn this, or empty"
+  "missing": "what further evidence would settle or overturn this, or empty",
+  "leads": [{{"record": "death", "who": "person", "from": 1900, "to": 1910, "place": "Ohio",
+             "why": "what this record would settle"}}]
 }}
 
+"leads" lists up to three records worth looking for next, most useful first. "record" is one of: \
+RECORD_KINDS. "who" is whose record it is: "person" for {child}, or "father" or "mother" for the parents claimed. \
+"from" and "to" are the years to look in and "place" is the state, all worked out from the testimony and never from \
+memory. Leave "from", "to" and "place" out if the testimony does not say. Leave "leads" empty if nothing more is needed.
+
 "justified" means the testimony supports the claim and nothing serious stands against it. "insufficient" means it may \
 be true but the testimony is too thin. "not justified" means the testimony contradicts the claim or is about someone \
-else."""
+else.""".replace("RECORD_KINDS", ", ".join(RECORDS))
 
 
 # The rules of evidence -----------------------------------------------------------------
@@ -174,6 +225,32 @@
     return result[:6]
 
 
+def _year(value: Any) -> int | None:
+    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(value or ""))
+    return int(m[1]) if m else None
+
+
+def _leads(value: Any) -> list[dict[str, Any]]:
+    """The records the judge asked for. Anything not on the lists is dropped, not guessed at."""
+    result = []
+    for item in value if isinstance(value, list) else []:
+        if not isinstance(item, dict):
+            continue
+        record, who = (str(item.get(k) or "").strip().lower() for k in ("record", "who"))
+        if record not in RECORDS or who not in WHO:
+            continue
+        low, high = _year(item.get("from")), _year(item.get("to"))
+        low, high = low or high, high or low
+        if low and high and low > high:
+            low, high = high, low
+        if low and high and high - low > 60:  # too wide to search
+            low = high = None
+        result.append({"record": record, "who": who, "from": low, "to": high,
+                       "place": str(item.get("place") or "").strip()[:120],
+                       "why": str(item.get("why") or "").strip()[:300]})
+    return result[:MOST_LEADS]
+
+
 def parse(answer: dict[str, Any], heard: int) -> dict[str, Any]:
     """The judge's reply, with anything unclear taken as insufficient."""
     verdict = str(answer.get("ruling") or "").strip().lower().replace("_", " ")
@@ -188,7 +265,8 @@
                                          "insufficient.").strip()
     return {"verdict": verdict, "justification": justification or "The judge gave no reasons.",
             "deductive": _arguments(answer.get("deductive")), "inductive": _arguments(answer.get("inductive")),
-            "missing": str(answer.get("missing") or "").strip()[:600]}
+            "missing": str(answer.get("missing") or "").strip()[:600],
+            "leads": _leads(answer.get("leads"))}
 
 
 def by_rules(rows: list[Any], strength: str, steps: list[dict[str, Any]], why: str) -> dict[str, Any]:
@@ -199,4 +277,5 @@
     said = " ".join(s["conclusion"] for s in steps)
     missing = "" if strength == "proven" else ("A record made to state the parents, or a second independent record, "
                                                "would settle it.")
-    return {"verdict": verdict, "justification": f"{said} {why}".strip(), "missing": missing, **chosen}
+    return {"verdict": verdict, "justification": f"{said} {why}".strip(), "missing": missing,
+            "leads": [], **chosen}
diff --git a/tests/test_follow.py b/tests/test_follow.py
--- a/tests/test_follow.py
+++ b/tests/test_follow.py
@@ -6,10 +6,54 @@
 import sqlite3
 from pathlib import Path
 
+from conftest import World, certificate
 
+from genealogy_agent import court
+from genealogy_agent.court import Wanted, same_record
 from genealogy_agent.db import SCHEMA, Database, now
 from genealogy_agent.migrations import MIGRATIONS
 
+OBITUARY = {"record": "obituary", "who": "father", "from": 1875, "to": "1880", "place": "Ohio",
+            "why": "It would list his children."}
+
+
+def thin_case(world: World, leads: list, born: str = "12 Mar 1842", died: str = "1910") -> int:
+    """A claim the judge finds insufficient, with the records it asked for."""
+    child = world.person("Thomas", "Hawthorne", "M", born, "Millbrook, Ohio", death=died, root=True)
+    world.model.ruling = {"ruling": "insufficient", "relies_on": ["T1"], "justification": "Too thin.", "leads": leads}
+    world.record(*certificate(born=born, made=died, kind="obituary"), kind="newspaper")
+    return child
+
+
+def test_only_records_on_the_list_become_leads() -> None:
+    answer = {"leads": [OBITUARY, {"record": "ufo", "who": "father"}, {"record": "death", "who": "uncle"}, "death",
+                        {"record": "Death", "who": "Mother", "from": 1890, "to": 1880}, {"record": "census", "who":
+                         "person", "from": 1700, "to": 1900}, {"record": "birth", "who": "person"}]}
+    leads = court.parse(answer, 1)["leads"]
+    assert [(x["record"], x["who"], x["from"], x["to"]) for x in leads] == [
+        ("obituary", "father", 1875, 1880), ("death", "mother", 1880, 1890), ("census", "person", None, None)]
+    assert court.parse({"leads": "death"}, 1)["leads"] == []
+
+
+def test_a_ruling_with_slightly_other_years_asks_for_the_same_record() -> None:
+    def key(record: str, given: str, low: int | None, high: int | None) -> str:
+        return Wanted(record, "father", given, "Hawthorne", low, high, "", "").key
+
+    first = key("obituary", "Nathaniel", 1875, 1880)
+    assert same_record(first, key("obituary", "Nathaniel Lee", 1874, 1879))
+    assert same_record(first, key("obituary", "Nathaniel", None, None))
+    assert not same_record(first, key("death", "Nathaniel", 1875, 1880))
+    assert not same_record(first, key("obituary", "Amos", 1875, 1880))
+    assert not same_record(key("census", "Nathaniel", 1860, 1860), key("census", "Nathaniel", 1870, 1870))
+
+
+def test_the_judge_is_told_which_records_it_may_ask_for(world: World) -> None:
+    thin_case(world, [])
+    world.run()
+    [asked] = [p for purpose, p, _ in world.model.prompts if purpose == "judge"]
+    assert ", ".join(court.RECORDS) in asked and "RECORD_KINDS" not in asked
+
+
 def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
     path = tmp_path / "genealogy.sqlite3"
     old = sqlite3.connect(path, isolation_level=None)
~~~~

</details>

<details><summary>Exact change for 2.3: <code>genealogy_agent/proposals.py</code>, <code>tests/test_follow.py</code></summary>

<!-- diff 2.3 -->
~~~~diff
diff --git a/genealogy_agent/proposals.py b/genealogy_agent/proposals.py
--- a/genealogy_agent/proposals.py
+++ b/genealogy_agent/proposals.py
@@ -7,11 +7,11 @@
 from typing import Any
 
 from . import court
-from .court import ORDER, assess
+from .court import ORDER, Wanted, assess, same_record
 from .db import Change, Database, now
 from .matching import Match, agrees, birth_years, parent_name
 from .names import fold, full, words
-from .tree import find_couple, find_partner, is_ancestor, known, link_parent, parents
+from .tree import Known, find_couple, find_partner, is_ancestor, known, link_parent, parents
 
 ROLES = ("father", "mother")
 
@@ -230,14 +230,44 @@
                                           f"{heard['child']}", person_id=p["child_id"], proposal_id=proposal_id) as c:
             c.insert("ruling", proposal_id=proposal_id, docket=heard["docket"], verdict=ruling["verdict"],
                      justification=ruling["justification"], deductive=json.dumps(ruling["deductive"]),
-                     inductive=json.dumps(ruling["inductive"]), missing=ruling["missing"], judge=judge,
-                     created_at=now())
+                     inductive=json.dumps(ruling["inductive"]), missing=ruling["missing"],
+                     leads=json.dumps(ruling["leads"]), judge=judge, created_at=now())
             for claim in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending' "
                                 "ORDER BY id != ?, id", p["child_id"], proposal_id):
                 refresh(db, c, claim["id"])
     return True
 
 
+def wanted(db: Database, person: Known) -> list[Wanted]:
+    """The records that would settle this person's open claims, named so a source can look them up."""
+    found: list[Wanted] = []
+    for p in db.all("SELECT * FROM proposal WHERE child_id = ? AND status IN ('pending', 'approved') "
+                    "AND strength != 'proven' ORDER BY id", person.id):
+        ruling = db.one("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1", p["id"])
+        if ruling is None:
+            continue
+        for x in json.loads(ruling["leads"]):
+            if ruling["verdict"] == "not justified" and x["who"] != "person":
+                continue  # nobody should spend searches on parents the judge has turned away
+            given, surname = _filed_under(person, p, x["who"], x["record"])
+            if fold(given) and surname:
+                w = Wanted(x["record"], x["who"], given, surname, x["from"], x["to"], x["place"], x["why"])
+                if not any(same_record(w.key, other.key) for other in found):
+                    found.append(w)
+    return found
+
+
+def _filed_under(person: Known, p: Any, who: str, record: str) -> tuple[str, str]:
+    """The name a record would carry. Women are usually filed under a husband's surname once married."""
+    if who == "person":
+        given, surname = person.given, person.surname
+        husband = next((s for _, s in person.spouses if s), "") if person.sex == "F" else ""
+    else:
+        given, surname = names(p)[who]
+        husband = p["father_surname"] if who == "mother" else ""
+    return given, surname if record in ("birth", "baptism", "marriage") else husband or surname
+
+
 def _argument(db: Database, p: Any, rows: list[Any], strength: str) -> str:
     child = db.one("SELECT given, surname FROM person WHERE id = ?", p["child_id"])
     records = [r for r in rows if r["kind"] != "clue"]
@@ -465,7 +495,7 @@
     rows = _rows(db, proposal_id)
     standing = standing_ruling(db, p, rows)
     rulings = [{**dict(x), "deductive": json.loads(x["deductive"]), "inductive": json.loads(x["inductive"]),
-                "standing": bool(standing and standing["id"] == x["id"])}
+                "leads": json.loads(x["leads"]), "standing": bool(standing and standing["id"] == x["id"])}
                for x in db.all("SELECT * FROM ruling WHERE proposal_id = ? ORDER BY id DESC", proposal_id)]
     shared = [full(x["given"], x["surname"]) for x in db.all(
         "SELECT DISTINCT q.given, q.surname FROM parent_link l JOIN parent_link o ON o.parent_id = l.parent_id "
diff --git a/tests/test_follow.py b/tests/test_follow.py
--- a/tests/test_follow.py
+++ b/tests/test_follow.py
@@ -8,10 +8,11 @@
 
 from conftest import World, certificate
 
-from genealogy_agent import court
+from genealogy_agent import court, proposals
 from genealogy_agent.court import Wanted, same_record
 from genealogy_agent.db import SCHEMA, Database, now
 from genealogy_agent.migrations import MIGRATIONS
+from genealogy_agent.tree import known
 
 OBITUARY = {"record": "obituary", "who": "father", "from": 1875, "to": "1880", "place": "Ohio",
             "why": "It would list his children."}
@@ -54,6 +55,20 @@
     assert ", ".join(court.RECORDS) in asked and "RECORD_KINDS" not in asked
 
 
+def test_a_mother_is_looked_for_under_the_name_a_record_would_carry(world: World) -> None:
+    child = thin_case(world, [{"record": "death", "who": "mother"}, {"record": "marriage", "who": "mother"}])
+    world.run()
+    found = proposals.wanted(world.db, known(world.db, child))
+    assert [(w.given, w.surname) for w in found] == [("Hannah", "Hawthorne"), ("Hannah", "Pell")]
+
+
+def test_parents_the_judge_turned_away_are_not_looked_for(world: World) -> None:
+    child = thin_case(world, [OBITUARY, {**OBITUARY, "who": "person"}])
+    world.model.ruling["ruling"] = "not justified"
+    world.run()
+    assert [w.who for w in proposals.wanted(world.db, known(world.db, child))] == ["person"]
+
+
 def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
     path = tmp_path / "genealogy.sqlite3"
     old = sqlite3.connect(path, isolation_level=None)
~~~~

</details>

<details><summary>Exact change for 2.4: <code>genealogy_agent/connectors/base.py</code>, <code>genealogy_agent/connectors/open_sources.py</code>, <code>genealogy_agent/connectors/assisted.py</code>, <code>tests/test_follow.py</code></summary>

<!-- diff 2.4 -->
~~~~diff
diff --git a/genealogy_agent/connectors/base.py b/genealogy_agent/connectors/base.py
--- a/genealogy_agent/connectors/base.py
+++ b/genealogy_agent/connectors/base.py
@@ -10,6 +10,7 @@
 import httpx
 
 from .. import __version__
+from ..court import Wanted
 from ..tree import Known
 
 USER_AGENT = f"genealogy-agent/{__version__}"
@@ -129,6 +130,7 @@
     interval: float = 5.0  # seconds between requests
     enabled_by_default: bool = True
     same_for_everyone: bool = False  # True when a lead's content does not depend on who it was found for
+    records: tuple[str, ...] = ()  # kinds of record it is known to hold, from court.RECORDS
     ai_allowed: bool = True  # False keeps this source's records away from every model
 
     def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
@@ -140,6 +142,10 @@
         """Every search worth trying for this person's parents, best first."""
         return []
 
+    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
+        """Searches for one record the judge asked for. Give a search the same key ``plan`` would."""
+        return []
+
     def search(self, query: Query) -> list[Lead]:
         raise NotImplementedError
 
diff --git a/genealogy_agent/connectors/open_sources.py b/genealogy_agent/connectors/open_sources.py
--- a/genealogy_agent/connectors/open_sources.py
+++ b/genealogy_agent/connectors/open_sources.py
@@ -8,6 +8,7 @@
 from urllib.parse import quote
 
 from ..artifacts import passages
+from ..court import Wanted
 from ..names import fold, full, search_forms
 from ..tree import Known
 from .base import Connector, Credential, Found, Lead, Query, SourceError
@@ -48,6 +49,7 @@
     kind = "newspaper"
     order = 40
     interval = 4.0
+    records = ("marriage", "death", "burial", "obituary")
     LAST_YEAR = 1963
 
     def plan(self, person: Known) -> list[Query]:
@@ -79,9 +81,20 @@
                 for form in search_forms(given, surname)[:2]:
                     result.append(Query(f"{fold(form)}|{died}-{died + 1}|", f"“{form}”, {died}–{died + 1} "
                                         "(obituary of a possible parent)",
-                                        {"q": form, "from": died, "to": min(died + 1, self.LAST_YEAR), "state": ""}))
+                                        {"q": form, "from": died, "to": min(died + 1, self.LAST_YEAR), "state": "",
+                                         "names": [[given, surname]]}))
         return result
 
+    def follow(self, person: Known, wanted: Wanted) -> list[Query]:
+        if wanted.record not in self.records or not wanted.low or not wanted.high or wanted.low > self.LAST_YEAR:
+            return []
+        low, high = wanted.low, min(wanted.high + 1, self.LAST_YEAR)  # notices can appear the year after
+        state = (states([wanted.place]) or states(person.places) or [""])[0]
+        return [Query(f"{fold(form)}|{low}-{high}|{state}",
+                      f"“{form}”, {low}–{high}{', ' + state.title() if state else ''} (the judge asked for this)",
+                      {"q": form, "from": low, "to": high, "state": state, "names": [[wanted.given, wanted.surname]]})
+                for form in search_forms(wanted.given, wanted.surname)[:2]]
+
     def search(self, query: Query) -> list[Lead]:
         p = query.params
         params = {"fo": "json", "dl": "page", "searchType": "advanced", "qs": p["q"], "ops": "PHRASE", "c": 10,
@@ -100,7 +113,8 @@
             paper = _first(item.get("partof_title")) or _first(item.get("title")) or "Newspaper"
             date = _first(item.get("date"))
             leads.append(Lead(url.split("&q=")[0].split("?q=")[0], f"{paper}, {date}".strip(", "),
-                              url.replace("http://", "https://"), date))
+                              url.replace("http://", "https://"), date,
+                              {"names": p["names"]} if p.get("names") else {}))
         return leads
 
     def fetch(self, lead: Lead, person: Known) -> Found | None:
@@ -110,7 +124,9 @@
             address = _find(data, "fulltext_file")
             if address.startswith(("https://tile.loc.gov/", "https://www.loc.gov/")):
                 text = self._text(address)
-        near = passages(text, person.names) if text else ""
+        # A notice about a parent may call the children by first name only, so look near whoever was searched for.
+        names = person.names + [(given, surname) for given, surname in lead.data.get("names", [])]
+        near = passages(text, names) if text else ""
         if not near:
             return None
         return Found(lead.title, lead.url, text=f"{lead.title}\n\n{near}")
diff --git a/genealogy_agent/connectors/assisted.py b/genealogy_agent/connectors/assisted.py
--- a/genealogy_agent/connectors/assisted.py
+++ b/genealogy_agent/connectors/assisted.py
@@ -7,6 +7,8 @@
 from ..tree import Known
 from .base import Connector
 
+VITAL = ("birth", "baptism", "marriage", "death", "burial", "census", "probate", "military", "immigration")
+
 
 def _span(person: Known, width: int = 3) -> tuple[int, int] | None:
     if person.birth_year:
@@ -28,6 +30,7 @@
     name = "Your own papers and photos"
     about = "Certificates, Bibles, letters, funeral cards and photos. The best starting proof there is."
     order = 10
+    records = ("birth", "marriage", "death", "obituary", "bible")
 
     def applies(self, person: Known) -> str:
         born = person.birth_year or person.birth_guess
@@ -43,6 +46,7 @@
     limits = "Free account. Its developer rules bar AI use of its content, so you type in what a record says"
     website = "https://www.familysearch.org/en/search/"
     order = 20
+    records = VITAL
     ai_allowed = False
 
     def link(self, person: Known) -> str:
@@ -67,6 +71,7 @@
     limits = "Its terms bar automated copying"
     website = "https://www.findagrave.com/memorial/search"
     order = 35
+    records = ("burial",)
 
     def link(self, person: Known) -> str:
         q: dict[str, object] = {"firstname": (person.given.split() or [""])[0], "lastname": person.surname}
@@ -86,6 +91,7 @@
     limits = "Paid. Its terms bar automated use, so you search in your own browser"
     website = "https://www.ancestry.com/search/"
     order = 70
+    records = (*VITAL, "obituary")
 
     def link(self, person: Known) -> str:
         q: dict[str, object] = {"name": f"{person.given}_{person.surname}"}
@@ -101,6 +107,7 @@
     limits = "Paid. Its terms bar automated and AI access, so its clippings are kept from the model"
     website = "https://www.newspapers.com/search/"
     order = 80
+    records = ("marriage", "death", "burial", "obituary")
     ai_allowed = False
 
     def link(self, person: Known) -> str:
@@ -117,6 +124,7 @@
     limits = "Paid. No public connection for programs"
     website = "https://www.myheritage.com/research"
     order = 90
+    records = VITAL
 
     def link(self, person: Known) -> str:
         # The site joins the words of one name with "/3".
diff --git a/tests/test_follow.py b/tests/test_follow.py
--- a/tests/test_follow.py
+++ b/tests/test_follow.py
@@ -6,9 +6,11 @@
 import sqlite3
 from pathlib import Path
 
+import httpx
 from conftest import World, certificate
 
 from genealogy_agent import court, proposals
+from genealogy_agent.connectors.open_sources import Newspapers
 from genealogy_agent.court import Wanted, same_record
 from genealogy_agent.db import SCHEMA, Database, now
 from genealogy_agent.migrations import MIGRATIONS
@@ -69,6 +71,20 @@
     assert [w.who for w in proposals.wanted(world.db, known(world.db, child))] == ["person"]
 
 
+def test_newspapers_look_in_the_years_the_judge_gave(world: World) -> None:
+    child = known(world.db, world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", death="1910"))
+
+    def follow(record: str, low: int | None, high: int | None, place: str = "") -> list:
+        return Newspapers().follow(child, Wanted(record, "father", "Nathaniel", "Hawthorne", low, high, place, ""))
+
+    [query] = follow("obituary", 1875, 1880, "Indiana")
+    assert query.params == {"q": "Nathaniel Hawthorne", "from": 1875, "to": 1881, "state": "indiana",
+                            "names": [["Nathaniel", "Hawthorne"]]}
+    assert follow("death", 1960, 1990)[0].params["to"] == 1963
+    assert follow("death", 1875, 1880)[0].params["state"] == "ohio"
+    assert not follow("death", None, None) and not follow("census", 1880, 1880) and not follow("death", 1970, 1980)
+
+
 def test_an_older_ruling_can_still_be_undone_after_the_upgrade(tmp_path: Path) -> None:
     path = tmp_path / "genealogy.sqlite3"
     old = sqlite3.connect(path, isolation_level=None)
~~~~

</details>

<details><summary>Exact change for 2.5: <code>genealogy_agent/agent.py</code>, <code>tests/test_follow.py</code></summary>

<!-- diff 2.5 -->
~~~~diff
diff --git a/genealogy_agent/agent.py b/genealogy_agent/agent.py
--- a/genealogy_agent/agent.py
+++ b/genealogy_agent/agent.py
@@ -7,6 +7,7 @@
 import threading
 from collections import Counter
 from collections.abc import Callable, Iterable
+from dataclasses import dataclass, replace
 from datetime import UTC, datetime, timedelta
 from pathlib import Path
 from typing import Any
@@ -19,6 +20,7 @@
 from .backup import Backups
 from .connectors import Registry
 from .connectors.base import Connector, Lead, Query, SourceError
+from .court import Wanted, same_record
 from .dates import years
 from .db import Database, insert, now
 from .llm import Model, ModelError, NotAvailable
@@ -26,12 +28,26 @@
 from .names import full
 from .reading import Reading, in_text, read, save
 from .settings import SecretError, SettingsFile
-from .tree import Known, Slot, known, maybe_living, slots
+from .tree import GENERATION, LIVING_SPAN, Known, Slot, known, maybe_living, slots
 
 log = logging.getLogger(__name__)
 
 MAX_ATTEMPTS = 4
 
+
+@dataclass
+class Ask:
+    """A search to prepare for the user. An empty ``key`` is the general one each source gets once per person."""
+
+    connector: Connector
+    subject: Known  # who to search for
+    title: str
+    why: str
+    key: str = ""
+    years: str = ""
+    for_judge: bool = False
+
+
 CHECK_SYSTEM = """You interrogate a record that is offered as evidence in a genealogy case, and look hard for reasons \
 it is about someone else. Same-name strangers are \
 the most common mistake. Use only the record and the facts given. Never use what you may remember about these \
@@ -470,6 +486,7 @@
         later = False
         if not living:
             person.hints = self._hints(person_id)
+            wanted = self._wanted(person)
             sources = self.registry.ready("automatic")
             for lead in self.db.all("SELECT * FROM lead WHERE person_id = ? AND status = 'new' ORDER BY id", person_id):
                 connector = next((c for c in sources if c.id == lead["source"]), None)
@@ -482,12 +499,14 @@
                 self._fetch(connector, lead, person)
                 return True
             cutoff = (self.clock() - timedelta(days=s.recheck_days)).isoformat(timespec="seconds")
-            for connector in sources:
+            # What the judge asked for comes before the usual searches, whichever source holds it.
+            searches = [(c, [q for w in wanted for q in c.follow(person, w)]) for c in sources]
+            for connector, queries in searches + [(c, c.plan(person)) for c in sources]:
                 recent = {r["key"] for r in self.db.all(
                     "SELECT key FROM search WHERE person_id = ? AND source = ? AND searched_at > ?",
                     person_id, connector.id, cutoff)}
                 # One search the source keeps choking on must not hold up the others.
-                query = min((q for q in connector.plan(person) if q.key not in recent),
+                query = min((q for q in queries if q.key not in recent),
                             key=lambda q: self._stumbles[person_id, connector.id, q.key], default=None)
                 if query is None:
                     continue
@@ -649,14 +668,31 @@
                                    (f"Could not use {row['title']}: {str(exc)[:200]}", c.event_id))
             c.conn.execute("UPDATE lead SET status = ?, attempts = ? WHERE id = ?", (status, attempts, row["id"]))
 
-    def _next_request(self, person: Known, living: bool) -> tuple[Connector, str] | None:
-        asked = {r["source"] for r in self.db.all("SELECT source FROM request WHERE person_id = ?", person.id)}
+    def _wanted(self, person: Known) -> list[Wanted]:
+        """What the judge asked for, leaving out the parents of anyone whose parents may be living."""
+        born = person.birth_year or person.birth_guess
+        old = born is not None and born <= self.clock().year - LIVING_SPAN + 15  # a parent is 15 years older or more
+        return [w for w in proposals.wanted(self.db, person) if w.who == "person" or old]
+
+    def _next_request(self, person: Known, living: bool) -> Ask | None:
+        asked = {(r["source"], r["key"]): r["status"]
+                 for r in self.db.all("SELECT source, key, status FROM request WHERE person_id = ?", person.id)}
+        for w in [] if living else self._wanted(person):
+            tried = {source: status for (source, key), status in asked.items() if key and same_record(key, w.key)}
+            if any(status != "nothing" for status in tried.values()):
+                continue  # already found, or still being looked for in one source
+            connector = next((c for c in self.registry.ready("assisted")
+                              if w.record in c.records and c.id not in tried), None)
+            if connector:
+                span = "" if not w.low else str(w.low) if w.low == w.high else f"{w.low}–{w.high}"
+                return Ask(connector, _subject(person, w), w.title,
+                           w.why or "The judge asked for this record.", w.key, span, True)
         for connector in self.registry.ready("assisted"):
-            if connector.id in asked or (living and connector.id != "own-papers"):
+            if (connector.id, "") in asked or (living and connector.id != "own-papers"):
                 continue
             why = connector.applies(person)
             if why:
-                return connector, why
+                return Ask(connector, person, f"Parents of {person.name}", why)
         return None
 
     def _ask_for_records(self, person: Known, living: bool, limit: int) -> bool:
@@ -664,30 +700,44 @@
         if self.db.value("SELECT count(*) FROM request WHERE status = 'open' AND person_id IN "
                          f"({','.join(str(t.person_id) for t in self.targets())})") >= limit:
             return False
-        if self.db.value("SELECT count(*) FROM request WHERE status = 'open' AND person_id = ?", person.id) >= 2:
-            return False
+        waiting = self.db.value("SELECT count(*) FROM request WHERE status = 'open' AND person_id = ?", person.id)
         chosen = self._next_request(person, living)
-        if chosen is None:
+        # A record the judge asked for need not wait for the general searches to be closed.
+        if chosen is None or waiting >= (3 if chosen.for_judge else 2):
             return False
-        connector, why = chosen
-        terms = [f"Name: {person.name}"]
-        if person.birth_year:
-            terms.append(f"Born: about {person.birth_year}")
-        elif person.birth_guess:
-            terms.append(f"Born: perhaps around {person.birth_guess} (estimated from family)")
-        if person.death_year:
-            terms.append(f"Died: {person.death_year}")
-        if person.places:
-            terms.append(f"Places: {'; '.join(person.places[:3])}")
-        terms += [f"Spouse: {full(*n)}" for n in person.spouses[:2]]
-        title = f"Parents of {person.name}"
+        connector, subject, title = chosen.connector, chosen.subject, chosen.title
+        terms = [f"Name: {subject.name}"]
+        if chosen.years:
+            terms.append(f"Years to look in: {chosen.years}")
+        if subject.birth_year:
+            terms.append(f"Born: about {subject.birth_year}")
+        elif subject.birth_guess:
+            terms.append(f"Born: perhaps around {subject.birth_guess} (estimated from family)")
+        if subject.death_year:
+            terms.append(f"Died: {subject.death_year}")
+        if subject.places:
+            terms.append(f"Places: {'; '.join(subject.places[:3])}")
+        terms += [f"Spouse: {full(*n)}" for n in subject.spouses[:2]]
+        if chosen.key and subject.children:
+            terms.append(f"Child: {', '.join(full(*n) for n in subject.children[:3])}")
         with self.db.change("agent", "request", f"Prepared a search for you on {connector.name}: {title.lower()[:1]}"
                                                 f"{title[1:]}", person_id=person.id, source=connector.name) as c:
-            insert(c.conn, "request", person_id=person.id, source=connector.id, title=title, why=why,
-                   terms="\n".join(terms), url=connector.link(person), created_at=now())
+            insert(c.conn, "request", person_id=person.id, source=connector.id, key=chosen.key, title=title,
+                   why=chosen.why, terms="\n".join(terms), url=connector.link(subject), created_at=now())
         return True
 
 
+def _subject(person: Known, wanted: Wanted) -> Known:
+    """Who a prepared search is for: the person, or a claimed parent of whom little is known."""
+    places = [wanted.place] if wanted.place else []
+    if wanted.who == "person":
+        return replace(person, surname=wanted.surname, places=places + [p for p in person.places if p not in places])
+    born = person.birth_year or person.birth_guess
+    sex = "M" if wanted.who == "father" else "F"
+    return Known(person.id, wanted.given, wanted.surname, sex, [(wanted.given, wanted.surname)], (None, None),
+                 False, (None, None), places or person.places[:1],
+                 children=[(person.given, person.surname)], birth_guess=born - GENERATION if born else None)
+
 
 def _hide(text: str, secrets: Iterable[str]) -> str:
     """Take keys out of an address before it is written down."""
diff --git a/tests/test_follow.py b/tests/test_follow.py
--- a/tests/test_follow.py
+++ b/tests/test_follow.py
@@ -10,6 +10,7 @@
 from conftest import World, certificate
 
 from genealogy_agent import court, proposals
+from genealogy_agent.connectors.base import Connector, Query
 from genealogy_agent.connectors.open_sources import Newspapers
 from genealogy_agent.court import Wanted, same_record
 from genealogy_agent.db import SCHEMA, Database, now
@@ -57,6 +58,46 @@
     assert ", ".join(court.RECORDS) in asked and "RECORD_KINDS" not in asked
 
 
+def test_a_record_the_judge_wants_is_asked_for_first_and_one_source_at_a_time(world: World) -> None:
+    child = thin_case(world, [OBITUARY])
+    for name in ("own-papers", "ancestry"):
+        world.registry.connectors[name].enabled_by_default = True
+
+    def asked() -> list[tuple[str, str]]:
+        return [(r["source"], r["title"]) for r in world.db.all(
+            "SELECT * FROM request WHERE person_id = ? ORDER BY id", child)]
+
+    world.run()
+    first = ("own-papers", "Obituary of Nathaniel Hawthorne")
+    assert asked()[0] == first and ("ancestry", first[1]) not in asked()
+    r = world.db.one("SELECT * FROM request WHERE title = ?", first[1])
+    assert r["why"] == OBITUARY["why"] and "Years to look in: 1875–1880" in r["terms"]
+    with world.db.tx() as conn:
+        conn.execute("UPDATE request SET status = 'nothing'")
+    world.run()
+    assert ("ancestry", first[1]) in asked()
+    assert len(asked()) == len(set(asked()))
+
+
+def test_a_record_that_was_found_is_not_looked_for_elsewhere(world: World) -> None:
+    thin_case(world, [OBITUARY])
+    for name in ("own-papers", "ancestry"):
+        world.registry.connectors[name].enabled_by_default = True
+    world.run()
+    with world.db.tx() as conn:
+        conn.execute("UPDATE request SET status = 'done'")
+    world.run()
+    assert world.db.value("SELECT count(*) FROM request WHERE title LIKE 'Obituary%'") == 1
+
+
+def test_parents_who_may_be_living_are_not_looked_for(world: World) -> None:
+    child = thin_case(world, [OBITUARY, {**OBITUARY, "who": "person"}], born="1950", died="1980")
+    assert proposals.wanted(world.db, known(world.db, child)) == []
+    world.run()
+    assert {w.who for w in proposals.wanted(world.db, known(world.db, child))} == {"father", "person"}
+    assert {w.who for w in world.agent._wanted(known(world.db, child))} == {"person"}
+
+
 def test_a_mother_is_looked_for_under_the_name_a_record_would_carry(world: World) -> None:
     child = thin_case(world, [{"record": "death", "who": "mother"}, {"record": "marriage", "who": "mother"}])
     world.run()
@@ -71,6 +112,43 @@
     assert [w.who for w in proposals.wanted(world.db, known(world.db, child))] == ["person"]
 
 
+class Early(Connector):
+    """A source whose usual searches come before the newspapers."""
+
+    id, name, order, interval = "early", "Early", 1, 1.0
+
+    def plan(self, person):
+        return [Query(f"usual {person.name}", "usual", {})]
+
+    def search(self, query):
+        return []
+
+
+def test_a_parents_obituary_is_found_and_kept_even_if_it_names_the_child_by_first_name_only(world: World) -> None:
+    child = thin_case(world, [OBITUARY])
+    notice = "Nathaniel Hawthorne, farmer, died at Millbrook on Tuesday. His sons Thomas and Caleb survive him. " * 2
+
+    def answer(request: httpx.Request) -> httpx.Response:
+        asked = dict(request.url.params)
+        if "qs" not in asked:
+            return httpx.Response(200, json={"full_text": notice})
+        page = {"id": "https://www.loc.gov/resource/sn1/1877-05-19/ed-1/", "date": "1877-05-19"}
+        return httpx.Response(200, json={"results": [page] if asked["qs"].startswith("Nathaniel") else []})
+
+    source = Newspapers(httpx.MockTransport(answer))
+    source.enabled_by_default = True
+    world.registry.connectors[source.id] = source
+    world.registry.add(Early())
+    world.model.readings.append({"record_type": "obituary"})  # read after the record thin_case added
+    world.run()
+    order = [r["source"] for r in world.db.all("SELECT * FROM search WHERE person_id = ? ORDER BY id", child)]
+    assert order[:2] == ["loc-newspapers", "early"]  # his father's obituary, before the usual searches
+    lead = world.db.one("SELECT * FROM lead WHERE person_id = ?", child)
+    assert lead["status"] == "fetched"
+    assert "His sons Thomas and Caleb" in world.library.text(
+        world.db.one("SELECT * FROM artifact WHERE id = ?", lead["artifact_id"]))
+
+
 def test_newspapers_look_in_the_years_the_judge_gave(world: World) -> None:
     child = known(world.db, world.person("Thomas", "Hawthorne", "M", "1842", "Millbrook, Ohio", death="1910"))
 
~~~~

</details>

<details><summary>Exact change for 2.6: <code>genealogy_agent/static/cases.js</code></summary>

<!-- diff 2.6 -->
~~~~diff
diff --git a/genealogy_agent/static/cases.js b/genealogy_agent/static/cases.js
--- a/genealogy_agent/static/cases.js
+++ b/genealogy_agent/static/cases.js
@@ -60,6 +60,13 @@
   return h("div", { class: "columns gap" }, side("Deductive", "What must be true if the premises are.", deductive), side("Inductive", "What the evidence makes likely.", inductive));
 }
 
+// One record the judge asked for, such as "Death record of the father, 1870–1880, Ohio. It may name his children."
+function wanted(x, p) {
+  const whose = x.who === "person" ? full(p.child) : `the ${x.who}`;
+  const years = x.from && (x.from === x.to ? x.from : `${x.from}–${x.to}`);
+  return `${[`${cap(x.record)} record of ${whose}`, years, x.place].filter(Boolean).join(", ")}. ${x.why}`;
+}
+
 function claim(p) {
   const [ruling, ...earlier] = p.rulings;
   const current = ruling && (ruling.standing || p.status !== "pending");
@@ -70,6 +77,7 @@
     p.shared.length ? h("p", { class: "note" }, `This couple is already known as the parents of ${p.shared.join(", ")}, so they were linked rather than added again.`) : null,
     h("section", { class: "ruling" }, h("div", { class: "row between" }, h("h3", {}, "The ruling"), current && tag(VERDICTS[ruling.verdict])),
       current ? [h("p", { class: "justification" }, ruling.justification), ruling.missing && h("p", {}, h("strong", {}, "What would settle it: "), ruling.missing),
+        ruling.leads.length ? h("div", {}, h("strong", {}, "Records to look for next"), h("ul", {}, ruling.leads.map((x) => h("li", {}, wanted(x, p))))) : null,
         h("p", { class: "soft small" }, `${ruling.judge}, ${when(ruling.created_at)}`),
         h("details", {}, h("summary", {}, "Reasoning"), reasons(ruling.deductive, ruling.inductive))]
         : [h("p", {}, p.argument), p.status === "pending" && h("p", { class: "soft" }, ruling ? "The testimony has changed, so the judge will rule again." : "The judge has not ruled yet."),
~~~~

</details>

<details><summary>Exact change for 2.7: <code>README.md</code>, <code>docs/CONNECTORS.md</code></summary>

<!-- diff 2.7 -->
~~~~diff
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -36,6 +36,7 @@
 | Interrogated | The agent questions the artifact against what is known: dates, places, relatives, and whether this could be someone else of the same name |
 | Testimony | What the artifact says about the parents, with the points for and against |
 | Ruling | The judge finds the claim justified, not justified, or short of evidence, and writes the justification |
+| Next leads | The judge names up to three records that would settle the case, and the agent looks for those first |
 | Your decision | Approve, correct or deny. Your word is final, and it can be undone |
 
 Two kinds of reasoning can justify a claim. **Deductive:** one record made at the time names both the person and the parents. **Inductive:** independent records each point the same way. The judge can hold a claim back, but cannot justify one that meets neither test.
diff --git a/docs/CONNECTORS.md b/docs/CONNECTORS.md
--- a/docs/CONNECTORS.md
+++ b/docs/CONNECTORS.md
@@ -36,6 +36,8 @@
 CONNECTOR = CountyDeaths
 ```
 
+Set `records` to the kinds of record the site holds, such as `records = ("death",)`, and the agent also prepares a search there when the judge asks for one of them. The kinds are listed as `RECORDS` in `genealogy_agent/court.py`. `link` then receives whoever the record is about, who may be a claimed parent.
+
 Set `ai_allowed = False` if the site bars AI use. You then type in what its records say and nothing goes to a model.
 
 ## Automatic
@@ -73,6 +75,7 @@
 ```
 
 - A query's `key` identifies it for good. The agent never repeats a key it has finished, so the same search must always give the same key.
+- To look for a record the judge asked for, add `follow(self, person, wanted)`, which returns searches like `plan` does. `wanted` has `record`, `given`, `surname`, `low` and `high` (years, or `None`) and `place`. Without it, only `plan` is used.
 - `Found` takes `text`, or `file` with the bytes of an image or PDF. Return `None` if the agent may only show you the link.
 - Set `same_for_everyone = True` if a lead holds the same content no matter who it was found for, such as a census page. The agent then reuses the artifact instead of fetching it again.
 - Set `kind = "clue"` for family trees and published books. Clues never count as proof.
~~~~

</details>

**Phase check:** `pytest -q && ruff check .` -> no failures and "All checks passed!".

### Phase 3: Investigate siblings

Records of brothers and sisters count as testimony about the parents, up to probable.

- [x] **3.1** Add database format 4 in `genealogy_agent/migrations.py`, `_siblings()`
  - Details: `evidence.sibling` and `lead.sibling` default to `''`. The `artifact_person` view is made again so a sibling's record is linked with the role `sibling`. Uses `_remember()` from phase 2 for evidence kept for undo.
  - Depends on: none
  - Verify: `pytest -q tests/test_court.py` -> all pass. Restoring testimony from before the upgrade is tested in 3.5
- [x] **3.2** Find siblings in `genealogy_agent/siblings.py` (new), `find(db, person)` and `outline(siblings)`
  - Details: first the children who share a parent in the tree through a link that is not provisional, then people a record lists as children of the same parent as this person. Family trees and books are not used. Anyone with the same name as someone already found, or as the person, is left out. `outline` turns the result into text, so 3.5 can tell when it has changed. `Sibling.living` is true unless a death, or a birth over 110 years ago, is known.
  - Depends on: 3.1
  - Verify: `python -c "import genealogy_agent.siblings"` -> no output
- [x] **3.3** Weigh sibling testimony in `genealogy_agent/court.py`: `_clear()`, `assess()`, `reasoning()`, `prompt()`; and give the test cases the new field in `genealogy_agent/judgetest.py`, `_row()`
  - Details: sibling rows are left out of `_clear`, which both routes to `proven` use. The judge is told which testimony is about a sibling and why it is weaker.
  - Depends on: 3.1
  - Verify: `pytest -q tests/test_judge.py tests/test_court.py` -> all pass
- [x] **3.4** File sibling testimony in `genealogy_agent/proposals.py`: `add()`, `refresh()`, `_rivals()`, `_place()`, `details()`, new `_open_claim()`, `welcome()`, `_own()` and `siblings_changed()`
  - Details: `add()` takes `sibling=""` and returns 0 if the testimony is not welcome. A sibling's dates and places are never added to the person. A claim resting only on siblings does not count as a rival to one with a record of the person's own, and it leaves the tree when such a rival appears. `siblings_changed(db, child_id, siblings)` drops testimony about anyone whose name is not in `siblings`, and clears `silent` and `unnamed` comparisons so records read earlier are compared again.
  - Depends on: 3.1
  - Verify: `pytest -q` -> all pass. This shows that nothing old broke. Nothing files sibling testimony until 3.5, whose tests cover this step
- [x] **3.5** Compare, interrogate and search in `genealogy_agent/agent.py`: `_compare_one()`, `_compare()`, `_interrogate()`, `_rule()`, `_research()`, `_search()`, `_fetch()`, `_next_request()`, new `_check_siblings()`, `_about_a_sibling()`, `_facts()`, `_sibling_queries()` and `_sibling_facts()`, with `tests/test_siblings.py` (new)
  - Details: before comparing, `_check_siblings` compares the person's siblings with those saved under the key `siblings:<person id>` and calls `siblings_changed` if they differ. That one place covers the upgrade, new records, edits, approvals, removed links and undo. It ends the step, because it may have removed people from the tree. A record is tried against siblings only when it says nothing of the person's own parents. Siblings are searched for after the person's own searches are spent, and not at all if they may be living. A prepared search for a sibling comes last, from the first assisted source that holds death records, leaving out "Your own papers". A search the person's own plan already has, such as one for books about the surname, is not repeated. A judge outside your network never hears testimony about a sibling who cannot be shown to have died. The same finding about a record is not logged twice.
  - Depends on: 3.2, 3.3, 3.4
  - Verify: `pytest -q` -> all pass, including `test_the_persons_own_certificate_outranks_a_half_sisters` and `test_testimony_comes_and_goes_with_the_link_that_makes_them_siblings`
- [x] **3.6** Mark sibling testimony in `genealogy_agent/static/cases.js`, `testify()`
  - Details: the tag "About a sibling, Abigail Hawthorne", and "Sibling" instead of "Child" on reading warnings.
  - Depends on: 3.4
  - Verify: `cp genealogy_agent/static/cases.js /tmp/cases.mjs && node --check /tmp/cases.mjs` -> no output
- [x] **3.7** Describe it in `README.md`, "How a case works" and "What it will and will not do"
  - Details: what a sibling's record can and cannot do, and that siblings who may be living are not searched for.
  - Depends on: 3.5
  - Verify: `grep -c "brothers and sisters" README.md` -> `1`

<details><summary>Exact change for 3.1: <code>genealogy_agent/migrations.py</code></summary>

<!-- diff 3.1 -->
~~~~diff
diff --git a/genealogy_agent/migrations.py b/genealogy_agent/migrations.py
--- a/genealogy_agent/migrations.py
+++ b/genealogy_agent/migrations.py
@@ -77,6 +77,25 @@
 """
 
 
+_SIBLINGS = """
+-- Testimony about a brother or sister, and searches made for one. Empty means the person's own.
+ALTER TABLE evidence ADD COLUMN sibling TEXT NOT NULL DEFAULT '';
+ALTER TABLE lead ADD COLUMN sibling TEXT NOT NULL DEFAULT '';
+DROP VIEW artifact_person;
+CREATE VIEW artifact_person AS
+  SELECT r.artifact_id, p.child_id AS person_id, CASE e.sibling WHEN '' THEN 'subject' ELSE 'sibling' END AS role
+    FROM evidence e JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved')
+    JOIN reading r ON r.id = e.reading_id
+  UNION SELECT r.artifact_id, l.parent_id, l.role FROM evidence e
+    JOIN parent_link l ON l.proposal_id = e.proposal_id
+      AND CASE l.role WHEN 'father' THEN e.father_rp ELSE e.mother_rp END IS NOT NULL
+    JOIN reading r ON r.id = e.reading_id
+  UNION SELECT r.artifact_id, f.person_id, 'named' FROM fact f
+    JOIN record_person rp ON rp.id = f.record_person_id JOIN reading r ON r.id = rp.reading_id
+  UNION SELECT artifact_id, person_id, 'linked' FROM artifact_link
+"""
+
+
 def _statements(script: str) -> list[str]:
     """Split a script, because executescript would commit the transaction half way."""
     result, current = [], ""
@@ -129,4 +148,10 @@
     _remember(conn, "ruling", {"leads": "[]"})
 
 
-MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [(2, _court), (3, _follow)]
+def _siblings(conn: sqlite3.Connection) -> None:
+    for sql in _statements(_SIBLINGS):
+        conn.execute(sql)
+    _remember(conn, "evidence", {"sibling": ""})
+
+
+MIGRATIONS: list[tuple[int, Callable[[sqlite3.Connection], None]]] = [(2, _court), (3, _follow), (4, _siblings)]
~~~~

</details>

<details><summary>Exact change for 3.2: <code>genealogy_agent/siblings.py</code></summary>

<!-- diff 3.2 -->
~~~~diff
diff --git a/genealogy_agent/siblings.py b/genealogy_agent/siblings.py
new file mode 100644
--- /dev/null
+++ b/genealogy_agent/siblings.py
@@ -0,0 +1,65 @@
+"""Brothers and sisters, whose records often name the parents when the person's own do not."""
+
+from __future__ import annotations
+
+import json
+from dataclasses import dataclass
+from datetime import UTC, datetime
+
+from .dates import years
+from .db import Database
+from .matching import birth_years
+from .names import fold, full, same_name
+from .tree import LIVING_SPAN, Known, known, maybe_living
+
+@dataclass
+class Sibling:
+    key: str  # stays the same however often the record is read
+    known: Known
+    living: bool  # may be living, so never searched for online
+    because: str  # why they are thought to be a sibling
+
+
+def find(db: Database, person: Known) -> list[Sibling]:
+    """Siblings already in the tree, then those a record lists beside this person under the same parent."""
+    found: list[Sibling] = []
+    for r in db.all("SELECT o.child_id, min(l.parent_id) AS parent_id FROM parent_link l "
+                    "JOIN parent_link o ON o.parent_id = l.parent_id AND o.child_id != l.child_id "
+                    "WHERE l.child_id = ? AND l.status != 'provisional' AND o.status != 'provisional' "
+                    "GROUP BY o.child_id ORDER BY o.child_id", person.id):
+        parent = db.one("SELECT given, surname FROM person WHERE id = ?", r["parent_id"])
+        found.append(Sibling(f"p{r['child_id']}", known(db, r["child_id"]), maybe_living(db, r["child_id"]),
+                             f"The tree has both as children of {full(parent['given'], parent['surname'])}."))
+    for r in db.all(
+        "SELECT DISTINCT rp.*, r.record_date, r.record_place, a.title FROM evidence e "
+        "JOIN proposal p ON p.id = e.proposal_id AND p.status IN ('pending', 'approved') "
+        "JOIN reading r ON r.id = e.reading_id JOIN artifact a ON a.id = r.artifact_id AND a.kind != 'clue' "
+        "JOIN record_relation me ON me.reading_id = r.id AND me.type = 'parent_of' AND me.b_id = e.child_rp "
+        "AND me.quote_ok = 1 AND me.a_id IN (e.father_rp, e.mother_rp) "
+        "JOIN record_relation other ON other.reading_id = r.id AND other.type = 'parent_of' AND other.a_id = me.a_id "
+        "AND other.b_id != e.child_rp AND other.quote_ok = 1 JOIN record_person rp ON rp.id = other.b_id "
+        "WHERE p.child_id = ? AND e.sibling = '' ORDER BY rp.id", person.id
+    ):
+        name = (r["given"], r["surname"] or person.surname)
+        if not all(name) or same_name(name, (person.given, person.surname)):
+            continue
+        low, high, exact = birth_years(r, r["record_date"])
+        if any(same_name(name, (s.known.given, s.known.surname)) for s in found):
+            continue
+        died = years(r["death_date"])
+        places = list(dict.fromkeys(x for x in (r["birth_place"], r["residence"], r["record_place"]) if x))
+        living = died == (None, None) and (high is None or high > datetime.now(UTC).year - LIVING_SPAN)
+        found.append(Sibling(f"{fold(full(*name))}|{high or ''}",
+                             Known(person.id, *name, r["sex"], [name], (low, high), exact and low == high, died, places,
+                                   birth_guess=high),
+                             living, f"{r['title']} lists both as children of the same parent."))
+    return found
+
+
+def outline(found: list[Sibling]) -> str:
+    """Everything a comparison depends on, so a change in any of it is noticed."""
+    return json.dumps([[s.key, s.known.name, s.known.birth, s.known.death, s.known.places, s.known.spouses]
+                       for s in found])
+
+
+__all__ = ["Sibling", "find", "outline"]
~~~~

</details>

<details><summary>Exact change for 3.3: <code>genealogy_agent/court.py</code>, <code>genealogy_agent/judgetest.py</code></summary>

<!-- diff 3.3 -->
~~~~diff
diff --git a/genealogy_agent/court.py b/genealogy_agent/court.py
--- a/genealogy_agent/court.py
+++ b/genealogy_agent/court.py
@@ -113,7 +113,9 @@
 
 def _clear(rows: list[Any]) -> list[Any]:
     # A model's own reading must be interrogated, or checked by a person, before it can prove anything.
-    return [r for r in records(rows) if (r["verdict"] == "yes" or r["checked"]) and not json.loads(r["against"])]
+    # A sibling's record shows the sibling's parents, and half-siblings share only one, so it never proves the link.
+    return [r for r in records(rows) if (r["verdict"] == "yes" or r["checked"]) and not json.loads(r["against"])
+            and not r["sibling"]]
 
 
 def _direct(rows: list[Any]) -> list[Any]:
@@ -138,7 +140,8 @@
         return "possible"
     if _direct(rows) or _corroborated(rows):
         return "proven"
-    if any(not json.loads(r["against"]) or len(json.loads(r["supports"])) > 1 for r in records(rows)):
+    if any(not json.loads(r["against"]) or (len(json.loads(r["supports"])) > 1 and not r["sibling"])
+           for r in records(rows)):
         return "probable"
     return "possible"
 
@@ -157,14 +160,18 @@
     for r in rows:
         against = json.loads(r["against"])
         step("inductive", json.loads(r["supports"]) + against,
-             f"{r['title']} is {'possibly' if against else 'probably'} about {child}, not a stranger of that name.",
-             not against)
+             f"{r['title']} is {'possibly' if against else 'probably'} about {r['sibling'] or child}, not a stranger "
+             "of that name.", not against)
+    for name in dict.fromkeys(r["sibling"] for r in rows if r["sibling"]):
+        step("inductive", [f"{name} is a sibling of {child}.", "Half-siblings share only one parent."],
+             f"The parents of {name} are probably also the parents of {child}, which cannot justify the claim alone.",
+             False)
     direct = _direct(rows)
     if direct:
         r = direct[0]
         step("deductive", [f"{r['title']} is a {r['record_type']} record, which is made to state the parents.",
                            f"It states them, and it is about {child}."], f"The parents were {claim}.")
-    elif stated := [r for r in records(rows) if r["stated"]]:
+    elif stated := [r for r in records(rows) if r["stated"] and not r["sibling"]]:
         step("deductive", [f"{stated[0]['title']} states the relationship.", f"It is about {child}."],
              "What it states about the parents applies here, as far as the record can be trusted.")
     pair = _corroborated(rows)
@@ -200,6 +207,9 @@
     for n, r in enumerate(rows, 1):
         where = ", ".join(x for x in (r["record_type"], r["record_date"], r["record_place"]) if x)
         lines = [f"T{n}. {r['title']} ({where})" + (" [hearsay]" if r not in records(rows) else "")]
+        if r["sibling"]:
+            lines.append(f"  This is about {r['sibling']}, a sibling of {child}. It shows the sibling's parents, and "
+                         f"{child}'s only if they share both.")
         lines += [f'  It says: "{q}"' for q in r["quotes"] if q]
         lines += ["  The relationship is stated outright." if r["stated"] else "  The relationship is inferred."]
         lines += [f"  For: {x}" for x in json.loads(r["supports"])]
diff --git a/genealogy_agent/judgetest.py b/genealogy_agent/judgetest.py
--- a/genealogy_agent/judgetest.py
+++ b/genealogy_agent/judgetest.py
@@ -39,7 +39,7 @@
     return {"id": number, "doc_id": number, "version": 1, "checked": 0, "kind": kind, "record_type": record_type,
             "title": title, "record_date": date, "record_place": place, "quotes": quotes, "stated": 1,
             "transcription": "\n".join(quotes), "supports": json.dumps(supports), "against": json.dumps(against),
-            "verdict": "unsure" if against else "yes", "opinion": opinion}
+            "verdict": "unsure" if against else "yes", "opinion": opinion, "sibling": ""}
 
 
 CASES = [
~~~~

</details>

<details><summary>Exact change for 3.4: <code>genealogy_agent/proposals.py</code></summary>

<!-- diff 3.4 -->
~~~~diff
diff --git a/genealogy_agent/proposals.py b/genealogy_agent/proposals.py
--- a/genealogy_agent/proposals.py
+++ b/genealogy_agent/proposals.py
@@ -58,17 +58,38 @@
                   "WHERE p.child_id = ? AND e.reading_id = ? AND p.status != 'withdrawn'", child_id, reading_id)
 
 
+def _open_claim(db: Database, child_id: int, wanted: dict[str, tuple[str, str]], sibling: str) -> tuple[Any, bool]:
+    """The open claim this testimony belongs to, and whether it may be heard at all.
+
+    A sibling's record may back an open claim, or open the first one. It never starts a rival to a claim made by the
+    person's own records, nor revives one the user denied, because a same-name sibling is an easy mistake.
+    """
+    claims = db.all("SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' ORDER BY status, id", child_id)
+    fits = [p for p in claims if _compatible(p, wanted) and (not sibling or True in _agreement(p, wanted))]
+    live = [p for p in claims if p["status"] != "denied"]
+    claim = next((p for p in fits if p["status"] != "denied"), None)
+    return claim, not sibling or claim is not None or not (live or fits)
+
+
+def welcome(db: Database, child_id: int, m: Match, sibling: str) -> bool:
+    """Whether testimony about a sibling may be heard, asked before a model is troubled with it."""
+    return _open_claim(db, child_id, match_names(m), sibling)[1]
+
+
 def add(db: Database, child: Any, reading: Any, doc: Any, m: Match, verdict: str, opinion: str,
-        questions: list[dict[str, str]] | None = None) -> int:
-    """Hear testimony for an agreeing claim, or open a new claim. The judge rules on it afterwards."""
+        questions: list[dict[str, str]] | None = None, sibling: str = "") -> int:
+    """Hear testimony for an agreeing claim, or open a new claim. The judge rules on it afterwards.
+
+    Returns 0 when a sibling's testimony is not welcome.
+    """
     wanted = match_names(m)
-    existing = db.all("SELECT * FROM proposal WHERE child_id = ? AND status IN ('approved', 'pending') "
-                      "ORDER BY status, id", child["id"])
-    proposal = next((p for p in existing if _compatible(p, wanted)), None)
+    proposal, heard = _open_claim(db, child["id"], wanted, sibling)
+    if not heard:
+        return 0
     who = full(child["given"], child["surname"])
     pair = " and ".join(full(*n) for n in wanted.values() if n[0])
-    message = (f"{doc['title']} also testified that the parents of {who} were {pair}" if proposal
-               else f"{doc['title']} testified that the parents of {who} were {pair}")
+    about = f", about their sibling {sibling}," if sibling else ""
+    message = f"{doc['title']}{about} {'also ' if proposal else ''}testified that the parents of {who} were {pair}"
     with db.change("agent", "evidence" if proposal else "proposal", message, person_id=child["id"],
                    artifact_id=doc["id"], source=doc["source"]) as c:
         if proposal is None:
@@ -90,12 +111,15 @@
         c.insert("evidence", proposal_id=pid, reading_id=reading["id"], child_rp=m.child["id"],
                  father_rp=m.father["id"] if m.father else None, mother_rp=m.mother["id"] if m.mother else None,
                  stated=int(m.stated), supports=json.dumps(m.supports), against=json.dumps(m.against),
-                 verdict=verdict, opinion=opinion, interrogation=json.dumps(questions or []))
+                 verdict=verdict, opinion=opinion, interrogation=json.dumps(questions or []),
+                 sibling=sibling)
         c.conn.execute("UPDATE event SET proposal_id = ? WHERE id = ?", (pid, c.event_id))
-        refresh(db, c, pid)
-        for other in db.all("SELECT id FROM proposal WHERE child_id = ? AND id != ? AND status = 'pending'",
-                            child["id"], pid):
-            refresh(db, c, other["id"])
+        others = [x["id"] for x in db.all("SELECT id FROM proposal WHERE child_id = ? AND id != ? AND status = "
+                                          "'pending'", child["id"], pid)]
+        # Claims without a record of the person's own go first, so any that must yield leave the tree before this one.
+        lesser = [x for x in others if not _own(_rows(db, x))]
+        for x in [*lesser, pid, *(x for x in others if x not in lesser)]:
+            refresh(db, c, x)
     return pid
 
 
@@ -106,6 +130,11 @@
         "JOIN artifact d ON d.id = r.artifact_id WHERE e.proposal_id = ? ORDER BY e.id", proposal_id)
 
 
+def _own(rows: list[Any]) -> bool:
+    """Whether any record here is about the person, rather than a sibling."""
+    return any(r["kind"] != "clue" and not r["sibling"] for r in rows)
+
+
 def by_role(rows: list[Any], conflicts: list[str]) -> dict[str, str]:
     """Strength for each parent, judged only on the records that name that parent."""
     return {role: assess(found, conflicts) for role in ROLES if (found := [r for r in rows if r[f"{role}_rp"]])}
@@ -128,8 +157,11 @@
                         p["child_id"], p["id"]):
         if _compatible(other, names(p)):
             continue
-        if has_record and not any(r["kind"] != "clue" for r in _rows(db, other["id"])):
+        theirs = _rows(db, other["id"])
+        if has_record and not any(r["kind"] != "clue" for r in theirs):
             continue  # a clue does not cast doubt on a record
+        if _own(rows) and other["status"] == "pending" and not _own(theirs):
+            continue  # nor does a sibling's record on the person's own
         found.append(other)
     return found
 
@@ -171,7 +203,9 @@
     strength = _weakest(strengths)
     c.update("proposal", proposal_id, strength=strength, conflicts=json.dumps(conflicts),
              argument=_argument(db, p, rows, strength))
-    if p["placed"] and ruling and ruling["verdict"] == "not justified":
+    yields = p["status"] == "pending" and any(r["sibling"] for r in rows) and not _own(rows) and any(
+        _own(_rows(db, x["id"])) for x in _rivals(db, p, rows))
+    if p["placed"] and (yields or (ruling and ruling["verdict"] == "not justified")):
         _remove_from_tree(db, c, proposal_id)
         c.update("proposal", proposal_id, placed=0)
     elif p["status"] == "approved" or p["placed"]:
@@ -323,7 +357,8 @@
                     proposal_id=proposal_id)
         placed[role] = pid
     for row in _rows(db, proposal_id):
-        _add_facts(db, c, p["child_id"], row, row["child_rp"], proposal_id)
+        if not row["sibling"]:  # a sibling's dates are not this person's
+            _add_facts(db, c, p["child_id"], row, row["child_rp"], proposal_id)
         for role in ROLES:
             if row[f"{role}_rp"] and role in placed:
                 _add_facts(db, c, placed[role], row, row[f"{role}_rp"], proposal_id)
@@ -467,6 +502,25 @@
         refresh(db, c, e["proposal_id"])
 
 
+def siblings_changed(db: Database, child_id: int, siblings: set[str]) -> None:
+    """Drop testimony about anyone no longer known as a sibling, and give silent records another hearing."""
+    gone = [e for e in db.all("SELECT e.*, p.child_id FROM evidence e JOIN proposal p ON p.id = e.proposal_id WHERE "
+                              "p.child_id = ? AND e.sibling != '' AND p.status IN ('pending', 'approved')", child_id)
+            if e["sibling"] not in siblings]
+    if gone:
+        who = db.one("SELECT given, surname FROM person WHERE id = ?", child_id)
+        lost = " and ".join(dict.fromkeys(e["sibling"] for e in gone))
+        with db.change("agent", "evidence", f"Set aside testimony about {lost}, who is no longer known as a sibling of "
+                                            f"{full(who['given'], who['surname'])}", person_id=child_id) as c:
+            for e in gone:
+                c.delete("evidence", e["id"])
+                c.conn.execute("DELETE FROM comparison WHERE reading_id = ? AND person_id = ?",
+                               (e["reading_id"], child_id))
+                refresh(db, c, e["proposal_id"])
+    with db.tx() as conn:
+        conn.execute("DELETE FROM comparison WHERE person_id = ? AND outcome IN ('silent', 'unnamed')", (child_id,))
+
+
 def details(db: Database, proposal_id: int) -> dict[str, Any]:
     """Everything the Cases screen shows for one claim."""
     p = db.one("SELECT * FROM proposal WHERE id = ?", proposal_id)
@@ -485,6 +539,7 @@
         doc = db.one("SELECT * FROM artifact WHERE id = ?", r["doc_id"])
         items.append({"id": r["id"], "stated": bool(r["stated"]), "supports": json.loads(r["supports"]),
                       "against": json.loads(r["against"]), "verdict": r["verdict"], "opinion": r["opinion"],
+                      "sibling": r["sibling"],
                       "interrogation": json.loads(r["interrogation"]),
                       "reading": dict(reading), "artifact": dict(doc), "child": quote(r["child_rp"]),
                       "father": quote(r["father_rp"]), "mother": quote(r["mother_rp"])})
~~~~

</details>

<details><summary>Exact change for 3.5: <code>genealogy_agent/agent.py</code>, <code>tests/test_siblings.py</code></summary>

<!-- diff 3.5 -->
~~~~diff
diff --git a/genealogy_agent/agent.py b/genealogy_agent/agent.py
--- a/genealogy_agent/agent.py
+++ b/genealogy_agent/agent.py
@@ -14,7 +14,7 @@
 from urllib.parse import quote, quote_plus
 from zoneinfo import ZoneInfo
 
-from . import court, proposals
+from . import court, proposals, siblings
 from .actions import ActionLog
 from .artifacts import PAGES_PER_READ, ArtifactError, Library
 from .backup import Backups
@@ -24,15 +24,18 @@
 from .dates import years
 from .db import Database, insert, now
 from .llm import Model, ModelError, NotAvailable
-from .matching import Match, compare
+from .matching import Match, Outcome, compare
 from .names import full
 from .reading import Reading, in_text, read, save
 from .settings import SecretError, SettingsFile
+from .siblings import Sibling
 from .tree import GENERATION, LIVING_SPAN, Known, Slot, known, maybe_living, slots
 
 log = logging.getLogger(__name__)
 
 MAX_ATTEMPTS = 4
+MOST_SIBLINGS = 6  # searched for, for any one person
+SIBLING_SEARCHES = 2  # in each source, for each sibling
 
 
 @dataclass
@@ -296,6 +299,8 @@
     def _compare_one(self) -> bool:
         for slot in self.targets():
             person = known(self.db, slot.person_id)  # type: ignore[arg-type]
+            if self._check_siblings(person):
+                return True  # it may have changed who is in the tree
             for reading in self.db.all(
                 "SELECT r.* FROM reading r WHERE NOT EXISTS (SELECT 1 FROM comparison c "
                 "WHERE c.reading_id = r.id AND c.person_id = ?) ORDER BY r.id", slot.person_id
@@ -307,7 +312,9 @@
     def _compare(self, person: Known, reading: Any) -> bool:
         """Compare one reading with one person. True if anything worth a step happened."""
         done = proposals.evidence_for(self.db, person.id, reading["id"])
-        outcome = compare(self.db, reading, person)
+        outcome, sibling = compare(self.db, reading, person), None
+        if not done and outcome.kind in ("silent", "unnamed"):
+            outcome, sibling = self._about_a_sibling(person, reading) or (outcome, None)
         doc = self.db.one("SELECT * FROM artifact WHERE id = ?", reading["artifact_id"])
         if done or outcome.match is None:
             kind = "match" if done else outcome.kind
@@ -315,18 +322,24 @@
                 self._note_comparison(conn, reading["id"], person.id, kind, outcome.detail)
             if kind in ("different", "weak", "unnamed"):
                 verb = {"different": "Ruled out", "weak": "Set aside", "unnamed": "Checked"}[kind]
-                self.db.log("agent", kind, f"{verb} {doc['title']} for {person.name}: {outcome.detail}",
-                            person_id=person.id, artifact_id=doc["id"], source=doc["source"])
+                message = f"{verb} {doc['title']} for {person.name}: {outcome.detail}"
+                if not self.db.one("SELECT 1 FROM event WHERE person_id = ? AND artifact_id = ? AND message = ?",
+                                   person.id, doc["id"], message):  # a second look may find the same
+                    self.db.log("agent", kind, message, person_id=person.id, artifact_id=doc["id"],
+                                source=doc["source"])
             return False
         match = outcome.match
-        self._doing(f"Interrogating {doc['title']} about {person.name}", person.id)
+        subject = sibling.known if sibling else person
+        if sibling:
+            match.supports.insert(0, sibling.because)
+        self._doing(f"Interrogating {doc['title']} about {subject.name}", person.id)
         verdict, opinion, against, questions = "not asked", "", [], []
         if doc["ai_allowed"] and doc["kind"] != "clue":
             if not self._model_ready():
                 return False
             try:
-                with self.actions.run("Interrogation", f"{doc['title']}: is this {person.name}?", person.id) as action:
-                    verdict, opinion, against, questions = self._interrogate(person, reading, doc, match)
+                with self.actions.run("Interrogation", f"{doc['title']}: is this {subject.name}?", person.id) as action:
+                    verdict, opinion, against, questions = self._interrogate(person, reading, doc, match, sibling)
                     action.detail = {"yes": "It holds up", "no": "It is about someone else"}.get(verdict, "Not sure")
             except NotAvailable as exc:
                 opinion = f"It was not interrogated. {exc}"
@@ -341,22 +354,41 @@
             return True  # corrected or removed meanwhile; it will be compared afresh
         match.against += against
         with self.db.tx() as conn:
+            if verdict != "no" and not proposals.add(self.db, child, reading, doc, match, verdict, opinion, questions,
+                                                     subject.name if sibling else ""):
+                verdict, opinion = "no", "It names other parents than the claim already open."
             if verdict == "no":
                 self._note_comparison(conn, reading["id"], person.id, "different", opinion)
                 self.db.log("agent", "different", f"Ruled out {doc['title']} for {person.name}: {opinion}",
                             person_id=person.id, artifact_id=doc["id"], source=doc["source"])
             else:
-                proposals.add(self.db, child, reading, doc, match, verdict, opinion, questions)
                 self._note_comparison(conn, reading["id"], person.id, "match", "")
         return True
 
+    def _check_siblings(self, person: Known) -> bool:
+        """Notice new, changed or lost siblings however it came about: a record, an edit, an approval or an undo."""
+        found = siblings.find(self.db, person)
+        key, seen = f"siblings:{person.id}", siblings.outline(found)
+        if self.db.get(key, "[]") == seen:
+            return False
+        proposals.siblings_changed(self.db, person.id, {x.known.name for x in found})
+        self.db.set(key, seen)
+        return True
+
+    def _about_a_sibling(self, person: Known, reading: Any) -> tuple[Outcome, Sibling] | None:
+        """Whether a record that says nothing of this person's parents names those of a brother or sister."""
+        for sibling in siblings.find(self.db, person):
+            outcome = compare(self.db, reading, sibling.known)
+            if outcome.match and proposals.welcome(self.db, person.id, outcome.match, sibling.known.name):
+                return outcome, sibling
+        return None
+
     @staticmethod
     def _note_comparison(conn: Any, reading_id: int, person_id: int, outcome: str, detail: str) -> None:
         conn.execute("INSERT OR REPLACE INTO comparison VALUES (?,?,?,?)", (reading_id, person_id, outcome, detail))
 
-    def _interrogate(self, person: Known, reading: Any, doc: Any,
-                     m: Match) -> tuple[str, str, list[str], list[dict[str, str]]]:
-        """Ask the model to argue against the match. It can weaken a link but never strengthen one by itself."""
+    def _facts(self, person: Known) -> list[str]:
+        """What the tree knows of someone, for the interrogation."""
         facts = [f"Name: {person.name}"]
         facts += [f"Also known as: {full(g, s)}" for g, s in person.names[1:4]]
         for f in self.db.all("SELECT type, date, place FROM fact WHERE person_id = ? AND status != 'provisional' "
@@ -364,6 +396,12 @@
             facts.append(f"{f['type'].capitalize()}: {', '.join(x for x in (f['date'], f['place']) if x)}")
         facts += [f"Spouse: {full(*n)}" for n in person.spouses[:3]]
         facts += [f"Child: {full(*n)}" for n in person.children[:8]]
+        return facts
+
+    def _interrogate(self, person: Known, reading: Any, doc: Any, m: Match,
+                     sibling: Sibling | None = None) -> tuple[str, str, list[str], list[dict[str, str]]]:
+        """Ask the model to argue against the match. It can weaken a link but never strengthen one by itself."""
+        facts = _sibling_facts(sibling.known, person) if sibling else self._facts(person)
         # Parents already in the tree are left out on purpose, so the model cannot simply agree with them.
         claim = " and ".join(f"that the {role} was {full(rp['given'], rp['surname'])}"
                              for role, rp in (("father", m.father), ("mother", m.mother)) if rp)
@@ -375,7 +413,8 @@
         answer = self.model.ask("check", CHECK_SYSTEM, CHECK_PROMPT.format(
             person="\n".join(facts), title=doc["title"], record=f"({head})\n{text}",
             who=full(m.child["given"], m.child["surname"]), claim=claim),
-            private=bool(doc["mentions_living"]) or maybe_living(self.db, person.id))
+            private=bool(doc["mentions_living"]) or maybe_living(self.db, person.id)
+            or bool(sibling and sibling.living))
         self._model_failures = 0
         self.blockers.pop("model", None)
         verdict = str(answer.get("same_person", "")).strip().lower()
@@ -417,7 +456,9 @@
         elif not self._model_ready():
             return False
         else:
-            private = maybe_living(self.db, child.id) or any(self.db.value(
+            dead = {"", *(x.known.name for x in siblings.find(self.db, child) if not x.living)}
+            private = maybe_living(self.db, child.id) or any(
+                r["sibling"] not in dead for r in rows) or any(self.db.value(
                 "SELECT mentions_living FROM artifact WHERE id = ?", r["doc_id"]) for r in rows)
             facts = [f"Name: {child.name}"] + [
                 f"{f['type'].capitalize()}: {', '.join(x for x in (f['date'], f['place']) if x)}" for f in self.db.all(
@@ -516,6 +557,19 @@
                 self._touch(person_id)
                 self._search(connector, query, person)
                 return True
+            for sibling in siblings.find(self.db, person)[:MOST_SIBLINGS]:
+                for connector in [] if sibling.living else sources:
+                    query = next((q for q in self._sibling_queries(connector, person, sibling) if not self.db.one(
+                        "SELECT 1 FROM search WHERE person_id = ? AND source = ? AND key = ? AND searched_at > ?",
+                        person_id, connector.id, q.key, cutoff)), None)
+                    if query is None:
+                        continue
+                    if not self._source_ready(connector):
+                        later = True
+                        continue
+                    self._touch(person_id)
+                    self._search(connector, query, person, sibling)
+                    return True
         # A source that is merely pacing itself will be back in seconds. One that is down may not, so ask meanwhile.
         if later and (living or not self._sources_down()):
             self._state(person_id, "searching", "Waiting for a source to be ready again.")
@@ -544,6 +598,14 @@
                         person_id=person_id)
         return False
 
+    def _sibling_queries(self, connector: Connector, person: Known, sibling: Sibling) -> list[Query]:
+        """The best few searches for a sibling, kept apart from the person's own by their keys."""
+        mine = {q.key for q in connector.plan(person)}  # such as one for books about a shared surname
+        fresh = [q for q in connector.plan(sibling.known) if q.key not in mine][:SIBLING_SEARCHES]
+        queries = [replace(q, key=f"sibling|{sibling.key}|{q.key}",
+                           description=f"{q.description}, sibling of {person.name}") for q in fresh]
+        return sorted(queries, key=lambda q: self._stumbles[person.id, connector.id, q.key])
+
     def _hints(self, person_id: int) -> list[tuple[str, str, int | None]]:
         rows = self.db.all(
             "SELECT DISTINCT rp.given, rp.surname, rp.death_date FROM evidence e "
@@ -588,7 +650,7 @@
                 conn.execute("INSERT OR REPLACE INTO source_state VALUES (?,?,?,?,?,?)",
                              (connector.id, next_at, failures, error, month, calls))
 
-    def _search(self, connector: Connector, query: Query, person: Known) -> None:
+    def _search(self, connector: Connector, query: Query, person: Known, sibling: Sibling | None = None) -> None:
         self._doing(f"Investigating {connector.name}: {query.description}", person.id)
         try:
             with self.actions.run("Discovery", f"Search {connector.name} for {query.description}", person.id) as action:
@@ -617,9 +679,9 @@
             for lead in leads:
                 c.conn.execute(
                     "INSERT OR IGNORE INTO lead (person_id, search_id, source, external_id, title, url, detail, data, "
-                    "status) VALUES (?,?,?,?,?,?,?,?,?)",
+                    "status, sibling) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (person.id, search_id, connector.id, lead.external_id, lead.title, lead.url, lead.detail,
-                     json.dumps(lead.data), status))
+                     json.dumps(lead.data), status, sibling.key if sibling else ""))
 
     def _fetch(self, connector: Connector, row: Any, person: Known) -> None:
         self._doing(f"Following a lead: {row['title']}", person.id)
@@ -632,11 +694,17 @@
                 c.conn.execute("UPDATE lead SET status = 'fetched', artifact_id = ? WHERE id = ?",
                                (artifact, row["id"]))
             return
+        subject = person if not row["sibling"] else next(
+            (x.known for x in siblings.find(self.db, person) if x.key == row["sibling"] and not x.living), None)
+        if subject is None:  # the record that named this sibling was corrected or removed
+            with self.db.tx() as conn:
+                conn.execute("UPDATE lead SET status = 'dismissed' WHERE id = ?", (row["id"],))
+            return
         lead = Lead(row["external_id"], row["title"], row["url"], row["detail"], json.loads(row["data"]))
         attempts = row["attempts"] + 1
         try:
             with self.actions.run("Discovery", f"Open {row['title']} on {connector.name}", person.id):
-                found = self.call_source(connector, lambda: connector.fetch(lead, person))
+                found = self.call_source(connector, lambda: connector.fetch(lead, subject))
         except SourceError as exc:
             gone = exc.permanent or attempts >= MAX_ATTEMPTS
             with self.db.change("agent", "source", f"Could not use {row['title']}: {exc}", person_id=person.id,
@@ -693,6 +761,16 @@
             why = connector.applies(person)
             if why:
                 return Ask(connector, person, f"Parents of {person.name}", why)
+        for sibling in [] if living else siblings.find(self.db, person)[:MOST_SIBLINGS]:
+            key = f"sibling|{sibling.key}"
+            if sibling.living or any(status != "nothing" for (_, k), status in asked.items() if k == key):
+                continue
+            connector = next((c for c in self.registry.ready("assisted") if c.id != "own-papers"
+                              and "death" in c.records and (c.id, key) not in asked), None)
+            if connector:
+                return Ask(connector, sibling.known, f"Parents of {sibling.known.name}, sibling of {person.name}",
+                           f"{sibling.because} A death or marriage record of a sibling often names the same parents.",
+                           key)
         return None
 
     def _ask_for_records(self, person: Known, living: bool, limit: int) -> bool:
@@ -727,6 +805,16 @@
         return True
 
 
+def _sibling_facts(sibling: Known, person: Known) -> list[str]:
+    """What is known of a brother or sister, for the interrogation."""
+    facts = [f"Name: {sibling.name}"]
+    for label, (low, high) in (("Birth", sibling.birth), ("Death", sibling.death)):
+        if low or high:
+            facts.append(f"{label}: {low if low == high else f'{low or high}–{high or low}'}")
+    facts += [f"Place: {x}" for x in sibling.places[:3]] + [f"Spouse: {full(*n)}" for n in sibling.spouses[:3]]
+    return [*facts, f"Sibling: {person.name}" + (f", born {person.birth_year}" if person.birth_year else "")]
+
+
 def _subject(person: Known, wanted: Wanted) -> Known:
     """Who a prepared search is for: the person, or a claimed parent of whom little is known."""
     places = [wanted.place] if wanted.place else []
diff --git a/tests/test_siblings.py b/tests/test_siblings.py
new file mode 100644
--- /dev/null
+++ b/tests/test_siblings.py
@@ -0,0 +1,219 @@
+"""Brothers and sisters: their records can name the parents, but never prove the link by themselves."""
+
+from __future__ import annotations
+
+import json
+import sqlite3
+from pathlib import Path
+
+from conftest import World, certificate
+
+from genealogy_agent import proposals, siblings
+from genealogy_agent.connectors.base import Connector, Lead, Query
+from genealogy_agent.db import SCHEMA, Database
+from genealogy_agent.migrations import MIGRATIONS
+from genealogy_agent.tree import known, parents
+
+
+def thomas(world: World, born: str = "12 Mar 1842", died: str = "1910") -> int:
+    return world.person("Thomas", "Hawthorne", "M", born, "Millbrook, Ohio", death=died, root=True)
+
+
+def census(year: str = "1850") -> tuple:
+    """A household with Thomas, 8, and Abigail, 4."""
+    lines = ["Hawthorne, Nathaniel, head, 40", "Hawthorne, Thomas, son, 8", "Hawthorne, Abigail, daughter, 4"]
+    people = [{"id": str(i), "given": line.split(", ")[1], "surname": "Hawthorne", "sex": "MMF"[i],
+               "age": line.split(", ")[3], "quote": line} for i, line in enumerate(lines)]
+    return f"{year} census, Millbrook, Ohio\n" + "\n".join(lines), {
+        "record_type": "census", "record_date": year, "record_place": "Millbrook, Ohio", "people": people,
+        "relations": [{"a": "0", "type": "parent_of", "b": str(i), "stated": True, "quote": lines[i]} for i in (1, 2)]}
+
+
+def abigail(father: str = "Nathaniel Hawthorne", kind: str = "death") -> tuple:
+    text, reading = certificate("Abigail", born="1846", father=father, made="9 June 1921", kind=kind)
+    reading["people"][0]["sex"] = "F"
+    return text, reading
+
+
+def heard(world: World) -> list[str]:
+    return [e["sibling"] for e in world.db.all("SELECT * FROM evidence ORDER BY sibling")]
+
+
+def test_a_sisters_certificate_names_the_mother_but_justifies_nothing(world: World) -> None:
+    child = thomas(world)
+    world.record(*abigail(), title="Certificate")  # read first, before anyone knows who Abigail is
+    world.record(*census(), title="1850 census")
+    world.run()
+    [p] = world.proposals()
+    assert heard(world) == ["", "Abigail Hawthorne"]
+    assert (p["mother_given"], p["mother_surname"], p["strength"]) == ("Hannah", "Pell", "probable")
+    assert {k["strength"] for k in parents(world.db, child).values()} == {"probable"}
+    facts = {f["date"] for f in world.db.all("SELECT * FROM fact WHERE person_id = ?", child)}
+    assert not facts & {"1846", "9 June 1921"}  # her dates are not his
+    assert world.db.value("SELECT count(*) FROM person WHERE given = 'Abigail'") == 0
+    judged = [x for purpose, x, _ in world.model.prompts if purpose == "judge"][-1]
+    assert "This is about Abigail Hawthorne, a sibling of Thomas Hawthorne." in judged
+    checked = [x for purpose, x, _ in world.model.prompts if purpose == "check"][-1]
+    assert "Name: Abigail Hawthorne" in checked and "Sibling: Thomas Hawthorne, born 1842" in checked
+
+
+def test_a_same_name_sibling_with_other_parents_starts_no_rival_claim(world: World) -> None:
+    thomas(world)
+    world.record(*census())
+    world.record(*abigail("Amos Hawthorne"))
+    world.run()
+    [p] = world.proposals()
+    assert proposals.named(p) == "Nathaniel Hawthorne" and heard(world) == [""] and p["conflicts"] == "[]"
+
+
+def test_a_sibling_does_not_revive_a_claim_you_denied(world: World) -> None:
+    child = thomas(world)
+    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
+    father = world.person("Nathaniel", "Hawthorne", "M")
+    for pid in (child, sister):
+        world.parent(pid, father, "father")
+    world.record(*abigail())
+    world.run()
+    [p] = world.proposals()  # a sibling from the tree may open the first claim
+    assert heard(world) == ["Abigail Hawthorne"] and p["strength"] == "probable"
+    proposals.deny(world.db, p["id"])
+    world.record(*abigail(kind="probate"))
+    world.run()
+    assert not world.proposals()
+
+
+def test_correcting_the_record_that_made_them_siblings_withdraws_the_testimony(world: World) -> None:
+    thomas(world)
+    doc = world.record(*census())
+    world.record(*abigail())
+    world.run()
+    assert heard(world) == ["", "Abigail Hawthorne"]
+    with world.db.change("you", "check", "Checked") as c:
+        proposals.withdraw_reading(world.db, c, world.db.value("SELECT id FROM reading WHERE artifact_id = ?", doc))
+    world.run()
+    assert heard(world) == [] and not world.proposals()
+
+
+def test_testimony_comes_and_goes_with_the_link_that_makes_them_siblings(world: World) -> None:
+    child = thomas(world)
+    world.record(*abigail())
+    world.run()
+    assert heard(world) == []  # nobody knows who Abigail is
+    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
+    father = world.person("Nathaniel", "Hawthorne", "M")
+    for pid in (child, sister):
+        world.parent(pid, father, "father")
+    world.run()
+    assert heard(world) == ["Abigail Hawthorne"]
+    with world.db.change("you", "edit", "Removed") as c:
+        c.delete("parent_link", world.db.value("SELECT id FROM parent_link WHERE child_id = ?", sister))
+    world.run()
+    assert heard(world) == [] and not world.proposals()
+
+
+def test_the_persons_own_certificate_outranks_a_half_sisters(world: World) -> None:
+    child = thomas(world)
+    sister = world.person("Abigail", "Hawthorne", "F", "1846", "Millbrook, Ohio", death="1921")
+    father = world.person("Nathaniel", "Hawthorne", "M")
+    for pid in (child, sister):
+        world.parent(pid, father, "father")
+    world.record(*abigail())
+    world.run()
+    assert parents(world.db, child)["mother"]["strength"] == "probable"
+    world.record(*certificate(mother="Ruth Dale"))
+    world.run()
+    mother = parents(world.db, child)["mother"]
+    assert mother["strength"] == "proven"
+    assert world.db.value("SELECT given FROM person WHERE id = ?", mother["parent_id"]) == "Ruth"
+    assert [(proposals.named(p), p["strength"], p["placed"]) for p in world.proposals()] == [
+        ("Nathaniel Hawthorne and Hannah Pell", "possible", 0), ("Nathaniel Hawthorne and Ruth Dale", "proven", 1)]
+
+
+def test_a_sibling_who_cannot_be_found_any_more_is_treated_as_living(world: World) -> None:
+    thomas(world)
+    world.record(*census())
+    world.record(*abigail())
+    world.run()
+    assert not [x for *_, x in world.model.prompts if x]
+    with world.db.tx() as conn:
+        conn.execute("UPDATE evidence SET sibling = 'Someone Else' WHERE sibling != ''")
+    [claim] = world.proposals()
+    world.model.prompts.clear()
+    world.agent._rule(claim)
+    assert [private for *_, private in world.model.prompts] == [True]
+
+
+def test_testimony_from_before_the_upgrade_can_still_be_restored(tmp_path: Path) -> None:
+    path = tmp_path / "genealogy.sqlite3"
+    old = sqlite3.connect(path, isolation_level=None)
+    old.executescript(SCHEMA)
+    old.execute("BEGIN")
+    for _, upgrade in MIGRATIONS[:2]:
+        upgrade(old)
+    old.execute("PRAGMA user_version = 3")
+    old.execute("INSERT INTO person (id, uid, given, status, origin, created_at) "
+                "VALUES (1, 'u', 'Thomas', 'confirmed', 'you', '')")
+    old.execute("INSERT INTO artifact (id, asset_id, sha256, file, mime, title, kind, status, created_at) "
+                "VALUES (1, 'a', 's', 'f', 'text/plain', 'Will', 'record', 'read', '')")
+    old.execute("INSERT INTO reading (id, artifact_id, reader, created_at) VALUES (1, 1, 'm', '')")
+    old.execute("INSERT INTO record_person (id, reading_id, given) VALUES (1, 1, 'Thomas')")
+    old.execute("INSERT INTO proposal (id, child_id, strength, created_at) VALUES (3, 1, 'possible', '')")
+    old.execute("INSERT INTO evidence (id, proposal_id, reading_id, child_rp, stated, supports, against, verdict) "
+                "VALUES (4, 3, 1, 1, 1, '[]', '[]', 'yes')")
+    old.row_factory = sqlite3.Row
+    before = json.dumps(dict(old.execute("SELECT * FROM evidence").fetchone()))
+    old.execute("DELETE FROM evidence")
+    old.execute("INSERT INTO event (id, at, actor, kind, message) VALUES (1, '', 'you', 'edit', 'Deleted the will')")
+    old.execute("INSERT INTO change (event_id, tbl, row_id, before) VALUES (1, 'evidence', 4, ?)", (before,))
+    old.execute("COMMIT")
+    old.close()
+    db = Database(path)
+    db.undo(1)
+    assert db.one("SELECT * FROM evidence")["sibling"] == ""
+
+
+class Shelf(Connector):
+    id, name, interval = "shelf", "Shelf", 1.0
+
+    def __init__(self) -> None:
+        super().__init__()
+        self.searched: list[str] = []
+        self.opened: list[str] = []
+
+    def plan(self, person):
+        return [Query(f"{person.given}-{n}", person.name, {"name": person.given}) for n in range(3)]
+
+    def search(self, query):
+        self.searched.append(query.params["name"])
+        return [Lead(query.key, "Notice")] if query.params["name"] == "Abigail" else []
+
+    def fetch(self, lead, person):
+        self.opened.append(person.given)
+        return None
+
+
+def test_siblings_are_searched_for_after_the_person(world: World) -> None:
+    child = thomas(world)
+    shelf = Shelf()
+    world.registry.add(shelf)
+    world.registry.connectors["familysearch"].enabled_by_default = True
+    world.record(*census())
+    world.run()
+    mine = [x for x in shelf.searched if x != "Nathaniel"]
+    assert mine == ["Thomas"] * 3 + ["Abigail"] * 2 and shelf.opened == ["Abigail"] * 2
+    world.run()
+    assert len([x for x in shelf.searched if x == "Abigail"]) == 2  # dead ends are not repeated
+    asked = [r["title"] for r in world.db.all("SELECT * FROM request WHERE person_id = ? ORDER BY id", child)]
+    assert asked == ["Parents of Thomas Hawthorne", "Parents of Abigail Hawthorne, sibling of Thomas Hawthorne"]
+
+
+def test_a_sibling_who_may_be_living_is_never_searched_for(world: World) -> None:
+    child = thomas(world, "1942", "1980")
+    shelf = Shelf()
+    world.registry.add(shelf)
+    world.registry.connectors["familysearch"].enabled_by_default = True
+    world.record(*census("1950"))
+    world.run()
+    [sister] = siblings.find(world.db, known(world.db, child))
+    assert sister.living and "Abigail" not in shelf.searched
+    assert not world.db.one("SELECT 1 FROM request WHERE title LIKE '%Abigail%'")
~~~~

</details>

<details><summary>Exact change for 3.6: <code>genealogy_agent/static/cases.js</code></summary>

<!-- diff 3.6 -->
~~~~diff
diff --git a/genealogy_agent/static/cases.js b/genealogy_agent/static/cases.js
--- a/genealogy_agent/static/cases.js
+++ b/genealogy_agent/static/cases.js
@@ -95,7 +95,7 @@
   const said = [e.father && ["father", e.father], e.mother && ["mother", e.mother]].filter(Boolean).map(([role, p]) => `${role} ${full(p)}`).join(", ");
   return h("details", { class: "testimony", open: index === 0 },
     h("summary", {}, h("span", { class: "testimony-title" }, d.title), h("span", { class: "soft small" }, ` names ${said}`),
-      h("span", { class: "row" }, d.kind === "clue" ? h("span", { class: "tag warn" }, "Hearsay") : tag(HELD[e.verdict]), h("span", { class: "tag" }, e.reading.checked ? "Deposition checked" : "Deposition not checked"))),
+      h("span", { class: "row" }, e.sibling && h("span", { class: "tag" }, `About a sibling, ${e.sibling}`), d.kind === "clue" ? h("span", { class: "tag warn" }, "Hearsay") : tag(HELD[e.verdict]), h("span", { class: "tag" }, e.reading.checked ? "Deposition checked" : "Deposition not checked"))),
     h("p", { class: "soft small" }, [d.source, e.reading.record_type, e.reading.record_date, e.reading.record_place].filter(Boolean).join(" · "), " ", h("a", { href: `#/artifacts/item/${d.id}` }, "Open the artifact"), " ", outside(d.url, "Open the source")),
     h("div", { class: image ? "compare" : "" }, image, words),
     h("div", { class: "columns gap" },
@@ -105,7 +105,7 @@
     e.interrogation.length || e.opinion ? h("section", {}, h("h4", {}, "Interrogation"),
       e.interrogation.length ? h("dl", { class: "interrogation" }, e.interrogation.flatMap((q) => [h("dt", {}, q.question), h("dd", {}, q.answer, q.quote && h("span", { class: "soft" }, ` “${q.quote}”`))])) : null,
       e.opinion && h("p", {}, e.opinion)) : null,
-    [["Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, p]) => (p?.flags || []).map((f) => h("p", { class: "note small" }, `${label}: ${f}`))));
+    [[e.sibling ? "Sibling" : "Child", e.child], ["Father", e.father], ["Mother", e.mother]].flatMap(([label, p]) => (p?.flags || []).map((f) => h("p", { class: "note small" }, `${label}: ${f}`))));
 }
 
 function decide(p, hearsay) {
~~~~

</details>

<details><summary>Exact change for 3.7: <code>README.md</code></summary>

<!-- diff 3.7 -->
~~~~diff
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -41,6 +41,8 @@
 
 Two kinds of reasoning can justify a claim. **Deductive:** one record made at the time names both the person and the parents. **Inductive:** independent records each point the same way. The judge can hold a claim back, but cannot justify one that meets neither test.
 
+When a person's own records do not name the parents, the agent also looks for the records of brothers and sisters, taken from the tree or from a record that lists the children together. A sibling's record can make a claim probable but never justified by itself, because half-siblings share only one parent. Siblings are not added to the tree.
+
 ## Trees, people and artifacts
 
 - **Trees.** Keep as many as you like. One is active, and that is the one the agent researches.
@@ -85,7 +87,7 @@
 - A claimed ancestor appears in the tree as claimed once the judge has ruled. The agent looks one generation past it and then waits for you.
 - Clues never place anyone in the tree unless you approve them.
 - Denied links are remembered. Approvals and denials can be undone from the research trail.
-- It does not search online for people who may be living, and it keeps them from hosted models unless you change that.
+- It does not search online for people who may be living, siblings included, and it keeps them from hosted models unless you change that.
 - Hosted models do receive the records and family details they are asked about. That includes published pages, such as the 1950 census, which can name strangers who are still living. Local models keep them on your network.
 
 ## Your files
~~~~

</details>

**Phase check:** `pytest -q && ruff check .` -> no failures and "All checks passed!".

## Risks

| Risk | Affects | Mitigation |
|---|---|---|
| A same-name stranger is taken for a sibling | `agent.py`, `_about_a_sibling()` | A date, place or relative must fit, the model interrogates the match, the parents must agree with an open claim (3.4), and the result stops at probable (3.3) |
| A half-sibling's other parent is put forward | `court.py` | The judge is told, the claim stays probable, and the user decides |
| Undo breaks for changes made before the upgrade | `migrations.py` | `_remember()` in 2.1 and 3.1, with tests in 2.1 and 3.5 |
| More model requests and cost | `judgetest.py`, `agent.py` | The test is ten requests and runs only when asked. Leads and sibling searches are capped, and the monthly limit still applies |
| Library of Congress searches are slow, about 45 seconds each | `_research()` | Two searches per sibling in each source, after the person's own |
| A real model may answer `leads` badly | `court.py`, `_leads()` | Anything not on the lists is dropped, and research goes on as today |
| Test cases may be easier than real records | `judgetest.py` | The result says so. A pass is a minimum, not proof |

## Rollback

- **Phase 1:** revert the pull request. The saved results under `judgetest:` keys are ignored by older code.
- **Phases 2 and 3:** older code refuses a newer database. The app saves `data/backups/genealogy-<time>-before-format-<n>.sqlite3` before it upgrades. Stop the app, revert the pull request, delete `data/genealogy.sqlite3-wal` and `-shm`, copy that file over `data/genealogy.sqlite3`, and start again. Work done after the upgrade is lost, so copy the `data` folder before updating as well.

## Review

Reviewed once by an independent reader who had only this file and the code. Every finding was checked against the code.

**Fixed:**
- A half-sister's record read first could stop the person's own certificate from proving the claim (3.4).
- A parent's obituary was searched for, but the page was thrown away when it named the child by first name only (2.4).
- Records read before the upgrade, or before a sibling was known, were not tried again, and testimony stayed after the link between siblings was removed. One check now covers both (3.4, 3.5).
- A sibling who could not be found any more counted as not living (3.5).
- The judge's searches came first only within each source, and its requests could wait behind two general ones (2.5).
- Slightly different years in a new ruling asked for the same record again (2.2).
- Parents the judge had turned away were still looked for (2.3).
- Sibling searches repeated book searches already made for the person (3.5).
- One unusable answer ended the judge test, and its tag did not change until the page was reloaded (1.1, 1.3).
- A second finding about a corrected record was not logged (3.5).
- Several checks passed without touching the new code. Tests were added and moved to the steps they cover (2.1 to 2.5, 3.5).

**Rejected:** none.

There was no second review, because the approach did not change.

**Checked while planning, on a copy outside the repository:** all 18 changes apply in order, and after each one the tests that could run there passed, 114 of them after 3.7. `httpx`, `anthropic` and `fastapi` were not installed, so small stand-ins took their place.

**Not checked:** `tests/test_app.py`, `test_the_judge_test_in_the_app`, two existing tests in `tests/test_parts.py` (`test_openai_style_and_anthropic_calls`, `test_1940_census_page_by_sheet`), `ruff`, the screens in a browser, and any real model. The phase checks cover the first five.

## Change log

- 2026-12-25: Plan created
- 2026-12-25: Revised after an independent review
- 2026-12-25: Phase 1 built as planned, with no departures. All 111 tests and `ruff` pass, including the tests that could not run while planning. The button, progress, result and error were checked in a browser with a scripted model. Waiting on the user: the phase check with a real model.
- 2026-12-25: Phase 2 built as planned, with no departures. All 122 tests and `ruff` pass at the end of the phase; `ruff` alone reported an import warning after 2.1 and after 2.4, which the next step's change cleared. The list "Records to look for next" was checked in a browser with a scripted ruling. Waiting on the user: a ruling from a real model that names records.
- 2026-12-25: Phase 3 built as planned. One departure: a blank line was added after the imports in `siblings.py`, because `ruff` asked for it. All 132 tests and `ruff` pass. A database made by version 3.0.0 opened with every row unchanged and a denial made there could be undone. The sibling tag on the Cases screen and the judge test in Settings were checked in a browser with a scripted model. All "Done when" items pass on that basis. Waiting on the user: the same with a real model.

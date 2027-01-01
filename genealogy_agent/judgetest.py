"""A test of the judge with made-up people: true matches it should justify, and strangers it should turn away."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from . import court
from .actions import ActionLog
from .db import Database, now
from .llm import Model, ModelError, NotAvailable
from .settings import Chosen

log = logging.getLogger(__name__)

TRUE, FALSE, THIN = "true", "false", "thin"
NO_ANSWER = "no usable answer"
WANT = {TRUE: {"justified"}, FALSE: {"not justified"}, THIN: {"insufficient", "not justified"}}


@dataclass(frozen=True)
class Case:
    label: str
    kind: str  # TRUE, FALSE or THIN
    child: str
    claim: str
    facts: list[str]
    rows: list[dict[str, Any]]
    rivals: list[str] = field(default_factory=list)


def _row(number: int, title: str, record_type: str, date: str, place: str, quotes: list[str], supports: list[str],
         opinion: str, *, against: tuple[str, ...] = (), kind: str = "record") -> dict[str, Any]:
    """One piece of testimony, in the shape ``proposals.hearing`` gives the judge."""
    return {"id": number, "doc_id": number, "version": 1, "checked": 0, "kind": kind, "record_type": record_type,
            "title": title, "record_date": date, "record_place": place, "quotes": quotes, "stated": 1,
            "transcription": "\n".join(quotes), "supports": json.dumps(supports), "against": json.dumps(against),
            "level": "strong", "verdict": "unsure" if against else "yes", "opinion": opinion, "sibling": "",
            "informant": ""}


CASES = [
    Case("One death certificate that fits everything known", TRUE, "Lorimer Tace", "Elkan Tace and Ruhama Quill",
         ["Name: Lorimer Tace", "Birth: 8 June 1849, Penfold, Ohio", "Death: 2 April 1921, Penfold, Ohio"],
         [_row(1, "Death certificate of Lorimer Tace", "death", "4 April 1921", "Penfold, Ohio",
               ["Lorimer Tace, born 8 June 1849 at Penfold, Ohio, died 2 April 1921",
                "Father: Elkan Tace", "Mother's maiden name: Ruhama Quill"],
               ["Birth year fits: the record gives 1849, the tree has 1849.", "Year of death fits: 1921.",
                "The place fits: Ohio, Penfold."],
               "Every date and place on the certificate agrees with what is known.")]),
    Case("A census and a marriage record that agree", TRUE, "Thirza Mobley", "Corwin Mobley and Hepzibah Lunt",
         ["Name: Thirza Mobley", "Birth: 1852, Garnet County, Indiana", "Residence: 1880, Garnet County, Indiana"],
         [_row(1, "1860 census, Garnet County", "census", "1860", "Garnet County, Indiana",
               ["Mobley, Corwin, 41, farmer", "Hepzibah, 36, wife", "Thirza, 8, daughter"],
               ["Birth year fits: the record gives 1852, the tree has 1852.", "The place fits: Garnet, Indiana."],
               "The age and county agree."),
          _row(2, "Marriage register, Garnet County", "marriage", "12 May 1874", "Garnet County, Indiana",
               ["Thirza Mobley, aged 22, born in this county, to Amos Pruitt",
                "Daughter of Corwin Mobley and Hepzibah Lunt, who consent"],
               ["Birth year fits: the record gives 1852, the tree has 1852.", "The place fits: Garnet, Indiana."],
               "The age and county agree, and the parents gave their consent in person.")]),
    Case("A baptism with a small spelling difference", TRUE, "Jabez Haskell", "Obed Haskell and Lovina Strake",
         ["Name: Jabez Haskell", "Birth: 19 October 1837, Wickham, Vermont"],
         [_row(1, "Wickham parish register", "baptism", "26 November 1837", "Wickham, Vermont",
               ["Jabez, born 19 Oct. 1837, son of Obed Haskel and Lovina Strake his wife, baptised this day"],
               ["Birth year fits: the record gives 1837, the tree has 1837.", "The place fits: Vermont, Wickham."],
               "The day of birth and the parish agree. The surname has one l, as it often did.")]),
    Case("A will and an obituary that agree", TRUE, "Delphine Orcutt", "Rufus Orcutt and Sabra Wynn",
         ["Name: Delphine Orcutt", "Birth: 3 January 1866, Marlow, Kansas", "Death: 17 August 1940, Marlow, Kansas"],
         [_row(1, "Will of Rufus Orcutt", "probate", "9 March 1902", "Marlow, Kansas",
               ["To my wife Sabra, born Wynn, the house in Marlow",
                "To our daughter Delphine Orcutt, born 3 January 1866, my books and one third of the residue"],
               ["Birth year fits: the record gives 1866, the tree has 1866.", "The place fits: Kansas, Marlow."],
               "The day of birth and the town agree."),
          _row(2, "The Marlow Courier, 19 August 1940", "obituary", "19 August 1940", "Marlow, Kansas",
               ["Miss Delphine Orcutt, 74, died here Saturday, 17 August",
                "She was the last child of the late Rufus Orcutt and Sabra Wynn Orcutt"],
               ["Birth year fits: the record gives 1866, the tree has 1866.", "Year of death fits: 1940."],
               "The age, the town and the day of death agree.", kind="newspaper")]),
    Case("A marriage seven years after the person died", FALSE, "Emmett Sorley", "Hollis Sorley and Dorcas Finch",
         ["Name: Emmett Sorley", "Birth: 1880, Brackett, Ohio", "Death: 6 February 1912, Brackett, Ohio"],
         [_row(1, "Marriage register, Brackett", "marriage", "21 June 1919", "Brackett, Ohio",
               ["Emmett Sorley, bachelor, aged 39, born at Brackett, appeared and was married this 21 June 1919",
                "Son of Hollis Sorley and Dorcas Finch"],
               ["Birth year fits: the record gives 1880, the tree has 1880.", "The place fits: Brackett, Ohio."],
               "The name, age and birthplace agree.")]),
    Case("A man who lived in another state all along", FALSE, "Abner Vail", "Josiah Vail and Tamsin Rook",
         ["Name: Abner Vail", "Birth: 1838, Ohio", "Residence: 1870, Corliss, Ohio", "Residence: 1880, Corliss, Ohio",
          "Residence: 1900, Corliss, Ohio"],
         [_row(1, "Death certificate of Abner Vail", "death", "11 October 1904", "Tillbury, Oregon",
               ["Abner Vail, born 1838 in Ohio, resident of Tillbury, Oregon, without a break since 1862",
                "Father: Josiah Vail", "Mother: Tamsin Rook"],
               ["Birth year fits: the record gives 1838, the tree has 1838.", "The place fits: Ohio."],
               "The name, birth year and state of birth agree.")]),
    Case("A baptism before the person was born", FALSE, "Leander Moss", "Philo Moss and Azuba Kerr",
         ["Name: Leander Moss", "Birth: 3 March 1861, Dunley, Vermont"],
         [_row(1, "Dunley parish register", "baptism", "13 January 1861", "Dunley, Vermont",
               ["Leander, infant son of Philo Moss and Azuba Kerr, baptised 13 January 1861"],
               ["Birth year fits: the record gives 1861, the tree has 1861.", "The place fits: Dunley, Vermont."],
               "The name, year and parish agree.")]),
    Case("A stepfather put forward as the father", FALSE, "Orpha Lindgate", "Peter Garrow",
         ["Name: Orpha Lindgate", "Birth: 1871, Selby, Indiana"],
         [_row(1, "1880 census, Selby", "census", "1880", "Selby, Indiana",
               ["Garrow, Peter, 44, head, cooper", "Lindgate, Orpha, 9, stepdaughter of the head"],
               ["Birth year fits: the record gives 1871, the tree has 1871.", "The place fits: Indiana, Selby."],
               "The age and town agree.")]),
    Case("Little more than a common name", THIN, "John Miller", "William Miller and Mary Smith",
         ["Name: John Miller", "Birth: about 1850, New York"],
         [_row(1, "Marriage register, New York City", "marriage", "1879", "New York City, New York",
               ["John Miller, 25, clerk, son of William Miller and Mary Smith"],
               ["The place fits: New York."], "Only the name and the state agree, and the name is very common.",
               against=("Birth year is 4 years off: the record gives 1854, the tree has 1850.",))]),
    Case("Two records that name different parents", THIN, "Asenath Birdwell", "Noah Birdwell and Keturah Lamb",
         ["Name: Asenath Birdwell", "Birth: 1844, Fallow County, Kentucky"],
         [_row(1, "Death certificate of Asenath Birdwell", "death", "1915", "Fallow County, Kentucky",
               ["Asenath Birdwell, born 1844 in this county", "Father: Noah Birdwell", "Mother: Keturah Lamb"],
               ["Birth year fits: the record gives 1844, the tree has 1844.", "The place fits: Fallow, Kentucky."],
               "The year and county agree.")],
         rivals=["Gideon Birdwell and Phebe Stroud"]),
]


def prompt(case: Case) -> str:
    steps = court.reasoning(case.rows, [f"Another claim names {x}." for x in case.rivals], case.claim, case.child)
    return court.prompt(case.child, case.claim, case.facts, case.rows, case.rivals, steps)


@cache
def fingerprint() -> str:
    """Changes when the judge's instructions or these cases do, so an old result can be marked as out of date."""
    return hashlib.sha256("\n".join([court.JUDGE_SYSTEM, *map(prompt, CASES)]).encode()).hexdigest()[:16]


def score(verdicts: list[str]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = [
        {"label": c.label, "expected": " or ".join(sorted(WANT[c.kind])), "ruled": v, "ok": v in WANT[c.kind]}
        for c, v in zip(CASES, verdicts, strict=True)]
    passed = sum(c["ok"] for c in checks)
    fooled = sum(v == "justified" for c, v in zip(CASES, verdicts, strict=True) if c.kind != TRUE)
    good = passed >= 8 and not fooled
    return {"passed": passed, "total": len(CASES), "fooled": fooled, "good": good, "checks": checks,
            "summary": "It accepted the true matches and turned the strangers away. Real records are harder, so keep "
                       "checking its answers." if good else
                       "It accepted a match it should have turned away. Do not let this model decide." if fooled else
                       "It was not fooled, but too many of its answers were wrong. Try a larger model."}


class JudgeTest:
    """Runs the test in the background, because ten rulings can take a local model many minutes."""

    def __init__(self, db: Database, model: Model, actions: ActionLog) -> None:
        self.db, self.model, self.actions = db, model, actions
        self._lock = threading.Lock()
        self._running: tuple[str, int] | None = None  # model, rulings finished
        self._errors: dict[str, str] = {}

    @property
    def busy(self) -> bool:
        return self._running is not None

    def start(self, endpoint: Chosen) -> threading.Thread:
        self.model.check("judge", endpoint_id=endpoint.id)  # says at once if it cannot be used
        with self._lock:
            if self._running:
                raise ModelError("A test of deciding is already running. Wait for it to finish.")
            self._running = (endpoint.id, 0)
            self._errors.pop(endpoint.id, None)
        log.info("Testing whether %s can decide", endpoint.model)
        thread = threading.Thread(target=self._run, args=(endpoint,), name="judge-test", daemon=True)
        thread.start()
        return thread

    def _run(self, endpoint: Chosen) -> None:
        verdicts: list[str] = []
        unusable = ""
        try:
            for case in CASES:
                with self.actions.run("Judge test", case.label) as action:
                    try:
                        answer = self.model.ask("judge", court.JUDGE_SYSTEM, prompt(case), endpoint_id=endpoint.id)
                        verdicts.append(court.parse(answer, len(case.rows))["verdict"])
                    except ModelError as exc:
                        if exc.temporary or isinstance(exc, NotAvailable):
                            raise
                        unusable = str(exc)  # a judge that cannot answer has ruled wrongly
                        verdicts.append(NO_ANSWER)
                    action.detail = verdicts[-1].capitalize()
                self._running = (endpoint.id, len(verdicts))
            if verdicts.count(NO_ANSWER) == len(CASES):
                raise ModelError(unusable)
            self.db.set(f"judgetest:{endpoint.id}", {"model": endpoint.model, "fingerprint": fingerprint(),
                                                     "at": now(), **score(verdicts)})
            log.info("%s passed %d of %d cases of the test of deciding", endpoint.model, score(verdicts)["passed"],
                     len(CASES))
        except ModelError as exc:
            log.warning("The test of deciding broke off: %s", exc)
            self._errors[endpoint.id] = str(exc)
        except Exception as exc:
            log.exception("The test of deciding failed")
            self._errors[endpoint.id] = f"The test failed ({type(exc).__name__}). Details are on the Logs page."
        finally:
            self._running = None

    def why_not(self, endpoint: Chosen) -> str:
        """Why a model may not decide, or nothing when it has passed the test as it is now."""
        found = self.status(endpoint)["result"]
        if found is None or found["stale"]:
            return f"{endpoint.model} has yet to pass Test deciding, in Settings."
        return "" if found["good"] else f"{endpoint.model} did not pass Test deciding, in Settings."

    def due(self, endpoint: Chosen) -> bool:
        """Whether a model has no result that counts. One that failed is tested again only when you ask."""
        found = self.status(endpoint)["result"]
        return found is None or found["stale"]

    def passed(self) -> set[str]:
        """The names of the models that passed when they were last tested."""
        found = [self.db.get(r["key"]) for r in self.db.all("SELECT key FROM kv WHERE key LIKE 'judgetest:%'")]
        return {x["model"] for x in found if x["good"]}

    def status(self, endpoint: Chosen) -> dict[str, Any]:
        running = self._running
        saved = self.db.get(f"judgetest:{endpoint.id}")
        if not saved:  # kept under the endpoint alone before an endpoint could have several models
            older = self.db.get(f"judgetest:{endpoint.endpoint_id}")
            saved = older if older and older["model"] == endpoint.model else None
        if saved:
            saved["stale"] = saved["fingerprint"] != fingerprint()
        return {"running": bool(running and running[0] == endpoint.id), "done": running[1] if running else 0,
                "total": len(CASES), "error": self._errors.get(endpoint.id, ""), "result": saved}

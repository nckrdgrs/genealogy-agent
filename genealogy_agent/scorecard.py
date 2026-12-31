"""What the tests say of the models now in use, so that nobody has to remember which passed which."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from . import __version__
from .db import Database
from .judgetest import JudgeTest
from .settings import Chosen, Settings

ENOUGH = 0.7  # of the hidden parents a benchmark must find again. It may get none wrong and let no stranger in


@dataclass
class Line:
    job: str
    model: str
    state: str  # good, bad, or empty where nothing current is known
    text: str


def reading_key(model: Chosen) -> str:
    return f"readtest:{model.id}"


def passed(run: dict[str, Any]) -> bool:
    """Whether a benchmark speaks for the models that ran it."""
    return not run["wrong"] and run["right"] >= ENOUGH * run["total"] and not let_in(run)


def let_in(run: dict[str, Any]) -> int:
    return sum(x["outcome"] == "let in" for x in run.get("strangers") or [])


def _reading(db: Database, model: Chosen) -> Line:
    found = db.get(reading_key(model))
    if not found:
        return Line("Reads records", model.model, "", "Not tested yet. Press Test reading in Settings.")
    return Line("Reads records", model.model, "good" if found["good"] else "bad",
                f"{found['passed']} of {found['total']} details right in the test of reading.")


def _deciding(test: JudgeTest, model: Chosen) -> Line:
    job, found = "Decides the answer", test.status(model)["result"]
    if not found:
        return Line(job, model.model, "", "Not tested yet. Press Test deciding in Settings.")
    if found["stale"]:
        return Line(job, model.model, "", "The questions have changed since its test. Press Test deciding again.")
    told = f"{found['passed']} of {found['total']} answers right in the test of deciding"
    if found["fooled"]:
        what = "a match" if found["fooled"] == 1 else f"{found['fooled']} matches"
        return Line(job, model.model, "bad", f"{told}, but it accepted {what} it should have turned away. Let another "
                                             "model decide.")
    return Line(job, model.model, "good" if found["good"] else "bad", f"{told}. It was not fooled.")


def _together(db: Database, models: dict[str, Chosen]) -> Line:
    names = {k: m.model for k, m in models.items()}
    job, shown = "All of them together", " / ".join(dict.fromkeys(names.values()))
    runs = db.get("benchmark:made-up", [])
    run = next((r for r in runs if all(r["models"].get(k) == names[k] for k in names)), None)
    if run is None:
        return Line(job, shown, "", "These models have not run the benchmark on the made-up family yet.")
    strangers = let_in(run)
    text = (f"{run['right']} of {run['total']} hidden parents found again, {run['wrong']} wrong, "
            f"{strangers or 'no'} stranger{'' if strangers == 1 else 's'} let in.")
    if run["version"] != __version__:
        text += f" That was version {run['version']}, so run it again."
    return Line(job, shown, "good" if passed(run) else "bad", text)


def lines(db: Database, settings: Settings, test: JudgeTest) -> list[Line]:
    """One line for each job that has a model, and one for the whole loop. Empty while no model is set."""
    read = settings.chosen(settings.reading_endpoint) if settings.reading_endpoint else None
    check = settings.chosen(settings.reasoning_endpoint) if settings.reasoning_endpoint else None
    judge = settings.chosen(settings.judge_endpoint) if settings.judge_endpoint else check
    found = [*([_reading(db, read)] if read else []), *([_deciding(test, judge)] if judge else [])]
    if read and check and judge:
        found.append(_together(db, {"read": read, "check": check, "judge": judge}))
    return found


def summary(db: Database, settings: Settings, test: JudgeTest) -> list[dict[str, Any]]:
    return [asdict(x) for x in lines(db, settings, test)]


def warning(db: Database, settings: Settings, test: JudgeTest) -> str:
    """What Home says while the model that decides has not shown that it can."""
    line = next((x for x in lines(db, settings, test) if x.job.startswith("Decides")), None)
    if line is None or line.state == "good":
        return ""
    return f"The model that decides, {line.model}, has not passed its test" + (
        f", but you let it decide. {line.text}" if settings.untested_judge else
        ", so the fixed rules decide and no parents are proven yet. " + (
            line.text if line.state else f"{line.text} Otherwise the agent does so once there is something to decide."))

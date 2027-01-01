"""A short reading test with made-up people, so no model can answer from memory."""

from __future__ import annotations

import io
import logging
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .llm import Model, ModelError
from .names import fold
from .reading import PROMPT, SYSTEM, Reading, in_text

log = logging.getLogger(__name__)

CERTIFICATE = [
    "STATE OF OHIO - CERTIFICATE OF DEATH", "", "County of Harlan        Registered No. 2219", "",
    "Full name ............ Wendell Orrin Prath", "Sex .................. Male",
    "Date of birth ........ 14 February 1861", "Birthplace ........... Tolliver, Indiana",
    "Occupation ........... Cooper", "Date of death ........ 3 November 1927", "",
    "Name of father ....... Ansel Prath", "Birthplace of father . Vermont",
    "Maiden name of mother  Keziah Dunmore", "Informant ............ Mrs. Lottie Prath Vickery"]
CENSUS = [
    "TWELFTH CENSUS - 1900      Tolliver Township, Indiana", "",
    "Name                 Relation   Sex  Age  Birthplace  Occupation", "-" * 66,
    "Skerritt, Barnabas   Head       M    44   Kentucky    Miller",
    "   \"     Ottilie     Wife       F    39   Indiana",
    "   \"     Floyd       Son        M    16   Indiana     Farm hand",
    "   \"     Hester      Daughter   F    11   Indiana     At school",
    "Quillan, Josiah      Boarder    M    27   Ohio        Teamster"]


def render(lines: list[str]) -> bytes:
    """An aged, slightly tilted page image. Printed text only: handwriting is harder than this."""
    page = Image.new("L", (1500, 160 + 62 * len(lines)), 232)
    font = ImageFont.load_default(34)
    draw = ImageDraw.Draw(page)
    for i, line in enumerate(lines):
        x = 80
        for char in line:  # fixed columns, so the census lines up
            draw.text((x, 80 + 62 * i), char, fill=52, font=font)
            x += 20
    page = page.rotate(0.7, fillcolor=214, resample=Image.Resampling.BICUBIC)
    out = io.BytesIO()
    page.convert("RGB").save(out, "JPEG", quality=70)
    return out.getvalue()


def _person(reading: Reading, given: str) -> Any:
    return next((p for p in reading.people if fold(p.given).split()[:1] == [fold(given)]), None)


def _linked(reading: Reading, parent: str, child: str) -> bool:
    ids = {p.id: fold(p.given).split()[:1] for p in reading.people}
    return any(r.type == "parent_of" and ids.get(r.a) == [fold(parent)] and ids.get(r.b) == [fold(child)]
               for r in reading.relations)


def _checks(first: Reading, second: Reading) -> list[tuple[str, bool]]:
    def field(reading: Reading, given: str, name: str, *wanted: str) -> bool:
        p = _person(reading, given)
        return bool(p) and all(w in fold(getattr(p, name)).split() for w in wanted)

    quotes = [in_text(p.quote, r.transcription) for r in (first, second) for p in r.people]
    return [
        ("Certificate: name of the person", field(first, "Wendell", "surname", "prath")),
        ("Certificate: birth date", field(first, "Wendell", "birth_date", "1861")),
        ("Certificate: father", field(first, "Ansel", "surname", "prath")),
        ("Certificate: father is linked as a parent", _linked(first, "Ansel", "Wendell")),
        ("Certificate: mother's maiden name", field(first, "Keziah", "surname", "dunmore")),
        ("Certificate: mother is linked as a parent", _linked(first, "Keziah", "Wendell")),
        ("Census: head of household", field(second, "Barnabas", "age", "44")),
        ("Census: surname carried down to a child", field(second, "Hester", "surname", "skerritt")),
        ("Census: child's age", field(second, "Floyd", "age", "16")),
        ("Census: child linked to the head", _linked(second, "Barnabas", "Hester")),
        ("Census: boarder not made part of the family",
         bool(_person(second, "Josiah")) and not _linked(second, "Barnabas", "Josiah")),
        ("Certificate: number of the record kept as another detail",
         any("2219" in d.text for d in first.details)),
        ("Quotes match the copied text", bool(quotes) and sum(quotes) >= 0.8 * len(quotes))]


def run(model: Model, endpoint_id: str) -> dict[str, Any]:
    readings = []
    for lines in (CERTIFICATE, CENSUS):
        data = model.ask("read", SYSTEM, PROMPT, [render(lines)], endpoint_id=endpoint_id)
        try:
            readings.append(Reading.model_validate(data))
        except ValueError as exc:
            raise ModelError("The model answered, but not in the form the app needs. Try a larger model.") from exc
    checks = _checks(*readings)
    passed = sum(ok for _, ok in checks)
    good = passed >= 11
    log.info("%s passed %d of %d checks of reading", endpoint_id, passed, len(checks))
    return {"passed": passed, "total": len(checks), "good": good,
            "checks": [{"label": label, "ok": ok} for label, ok in checks],
            "summary": ("Good enough to read clear printed records. Handwriting is harder, so check its first few "
                        "readings closely." if good else
                        "Not reliable enough for reading records. Try a larger model that accepts images.")}

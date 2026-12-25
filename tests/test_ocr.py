from __future__ import annotations

import hashlib
import io
import tarfile
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import World
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pydantic import ValidationError
from test_app import client, inside  # noqa: F401 - fixtures

from genealogy_agent import ocr
from genealogy_agent.actions import ActionLog
from genealogy_agent.llm import ModelClient, ModelError, Reply
from genealogy_agent.ocr import OcrError, SecondReader, compare, plain, strips
from genealogy_agent.ocrmodels import MODELS, File, prompt_for
from genealogy_agent.reading import Reading, save
from genealogy_agent.settings import Endpoint, Settings, SettingsFile

LIGHT = "lightonocr-2"


def picture(rows: int = 12) -> bytes:
    image = Image.new("RGB", (900, rows * 100), "white")
    draw = ImageDraw.Draw(image)
    for n in range(rows):
        draw.rectangle((40, n * 100 + 30, 860, n * 100 + 70), fill="black")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def person(given: str, surname: str, age: str = "", born: str = "", died: str = "") -> dict[str, str]:
    return {"given": given, "surname": surname, "age": age, "birth_date": born, "death_date": died}


class Fixture:
    """A second reader whose downloaded model is a function, with one deposed scan waiting."""

    def __init__(self, world: World, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.world, self.answer, self.asked = world, "Egan | Bartholomew | 48", 0
        self.resting = False
        self.model = ModelClient(world.db, world.settings, world.secrets)
        self.reader = SecondReader(world.db, world.settings, world.library, self.model, ActionLog(world.db), folder,
                                   lambda: self.resting)
        self.fetched: list[str] = []
        outer = self

        class Local:
            def __init__(self, engine: Path, model: Any, folder: Path) -> None:
                self.model = model
                self.process = type("P", (), {"terminate": lambda self: None})()

            def wait(self, active: Any) -> None:
                pass

            def read(self, image: bytes) -> str:
                outer.asked += 1
                if isinstance(outer.answer, Exception):
                    raise outer.answer
                return outer.answer

            def stop(self) -> None:
                pass

        monkeypatch.setattr(ocr, "LocalModel", Local)
        monkeypatch.setattr(self.reader, "_fetch_all", lambda m: self.fetched.append(m.id))
        monkeypatch.setattr(self.reader, "_engine", lambda: folder)
        self.reading = self.scan()

    def scan(self, rows: int = 12, *, checked: bool = False, **kept: bool) -> int:
        with self.world.db.change("you", "artifact", "Uploaded") as c:
            doc, _ = self.world.library.add(c, picture(rows), "Census", **kept)
            return save(c.conn, doc, Reading.model_validate({"transcription": "Egan", "people": [
                {"id": "p1", "given": "Bartholomew", "surname": "Egan", "age": "48", "quote": "Egan"}]}), "vision",
                checked=checked)

    def row(self, rid: int = 0) -> Any:
        return self.world.db.one("SELECT * FROM reading WHERE id = ?", rid or self.reading)


@pytest.fixture
def second(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fixture:
    return Fixture(world, tmp_path / "models", monkeypatch)


# Pages and text


def test_a_page_is_cut_between_its_lines() -> None:
    pieces = [Image.open(io.BytesIO(p)) for p in strips(picture())]
    assert len(pieces) > 1 and all(p.height < 600 for p in pieces)
    for p in pieces:  # no line of writing lies across the edge of a piece
        grey = p.convert("L")
        assert grey.getpixel((450, 0)) > 200 and grey.getpixel((450, p.height - 1)) > 200


def test_the_black_edge_of_a_microfilm_is_left_out() -> None:
    frame = Image.new("RGB", (1000, 500), "black")
    frame.paste("white", (100, 50, 900, 450))
    out = io.BytesIO()
    frame.save(out, "PNG")
    (piece,) = strips(out.getvalue())
    assert Image.open(io.BytesIO(piece)).size == (800, 400)


def test_a_page_with_nothing_but_black_can_be_cut() -> None:
    out = io.BytesIO()
    Image.new("RGB", (60, 40), "black").save(out, "PNG")
    assert len(strips(out.getvalue())) == 1


def test_markup_and_runaway_repeats_are_removed() -> None:
    table = ("<table border=\"1\">\n<tr>\n<td>Egan</td>\n<td>48 &amp; up</td>\n</tr><tr><td>—</td><td>Ellen</td></tr>"
             "</table>")
    assert plain(table) == "Egan | 48 & up\nEllen"
    assert plain("<td>County</td>" * 50).count("County") == 2
    assert plain("Same line\n" * 50) == "Same line\nSame line"
    assert plain("<p>One<br/>two</p><think>hm</think>") == "One\ntwo"
    assert plain("born 1842 < 1850") == "born 1842 < 1850"


def test_comparing_a_person_with_the_ocr_reading() -> None:
    text = "Egan | Bartholomew | 48\nFarnell | Maude | 76"
    assert compare(person("Bartholomew", "Egan", "48"), text) == {"agrees": True, "notes": []}
    assert compare(person("Maude", "Farwell", "76"), text)["notes"] == [
        "OCR read “Farnell” where this says “Farwell”."]
    assert compare(person("Zebulon", "", "33"), text)["notes"] == [
        "OCR did not find “Zebulon” on the page.", "OCR did not find the age 33 on the page."]
    assert compare(person("Bartholomew", "Egan", born="12 March 1842"), text)["notes"] == [
        "OCR did not find the birth year 12 March 1842 on the page."]
    assert compare(person("Bartholomew", "Egan"), "") == {"agrees": False, "notes": []}
    assert compare(person("J", ""), text)["agrees"] is False  # an initial proves nothing


# Settings


def test_ocr_is_off_and_has_no_model_by_default() -> None:
    assert (Settings().ocr, Settings().ocr_model) == (False, "")
    with pytest.raises(ValidationError):
        Settings(ocr_model="made-up")
    with pytest.raises(ValidationError):
        Settings(ocr_model="ollama/glm-ocr")  # no such endpoint


def test_the_environment_can_turn_it_on(tmp_path: Path) -> None:
    s = SettingsFile(tmp_path / "c.yaml", env={"OCR": "true", "OCR_MODEL": LIGHT})
    assert s.get().ocr and s.get().ocr_model == LIGHT and s.env.fixed["ocr"] == "OCR"
    bad = SettingsFile(tmp_path / "d.yaml", env={"OCR_MODEL": "made-up"})
    assert bad.get().ocr_model == "" and "OCR_MODEL" in bad.env.errors[0]


def test_every_model_says_what_the_user_needs_to_know() -> None:
    for m in MODELS.values():
        assert m.license and m.license_url.startswith("https://") and m.memory and m.size > 1e9
        assert all(len(f.sha256) == 64 and "/resolve/main/" not in f.url for f in m.files)
    assert [m.id for m in MODELS.values() if m.terms] == ["chandra-ocr-2", "churro-3b"]


def test_an_ocr_model_on_an_endpoint_gets_its_own_wording() -> None:
    assert prompt_for("glm-ocr:q8_0") == "Text Recognition:"
    assert prompt_for("LightOnOCR-2") == ""
    assert "exactly as written" in prompt_for("qwen3-vl:8b")


# Working


@pytest.mark.parametrize("settings", [{}, {"ocr": True}, {"ocr_model": LIGHT}])
def test_nothing_is_fetched_until_it_is_on_and_has_a_model(second: Fixture, settings: dict[str, Any]) -> None:
    second.world.settings.update(settings)
    second.reader.step()
    assert second.fetched == [] and second.asked == 0 and second.row()["ocr_by"] == ""


def test_it_reads_what_is_waiting_once(second: Fixture) -> None:
    second.scan(3, checked=True)
    second.scan(4, ai_allowed=False)
    second.world.settings.update({"ocr": True, "ocr_model": LIGHT})
    second.reader.step()
    assert second.fetched == [LIGHT]
    row = second.row()
    assert row["ocr_by"] == "LightOnOCR-2 1B" and row["ocr_text"].splitlines()[0] == second.answer
    assert row["transcription"] == "Egan"  # the deposition itself is untouched
    before = second.asked
    second.reader.step()
    assert second.asked == before and second.reader.status()["waiting"] == 0


def test_it_rests_when_the_agent_does(second: Fixture) -> None:
    second.world.settings.update({"ocr": True, "ocr_model": LIGHT})
    second.resting = True
    second.reader.step()
    assert second.fetched == [LIGHT] and second.asked == 0


def test_turning_it_off_part_way_keeps_nothing(second: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    second.world.settings.update({"ocr": True, "ocr_model": LIGHT})
    second.answer = "Egan"
    seen = second.reader._wanted

    def wanted(ref: str) -> bool:
        if second.asked:
            second.world.settings.update({"ocr": False})
        return seen(ref)

    monkeypatch.setattr(second.reader, "_wanted", wanted)
    with pytest.raises(ocr._Stopped):
        second.reader.step()
    assert second.asked == 1 and second.row()["ocr_by"] == ""


def test_a_model_that_dies_is_reported_and_the_record_stays_waiting(second: Fixture) -> None:
    second.world.settings.update({"ocr": True, "ocr_model": LIGHT})
    second.answer = OcrError("It stopped.")  # type: ignore[assignment]
    with pytest.raises(OcrError):
        second.reader.step()
    assert second.reader.status()["waiting"] == 1 and second.row()["ocr_error"] == ""


def endpoint(world: World, *, hosted: bool) -> None:
    e = Endpoint(id="mine", name="Mine", base_url="http://x/v1", hosted=hosted,
                 models=[{"name": "glm-ocr", "price_in": 1}])  # type: ignore[list-item]
    world.settings.update({"endpoints": [e.model_dump()], "ocr": True, "ocr_model": "mine/glm-ocr"})


def test_a_model_on_an_endpoint_downloads_nothing(second: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str, bool]] = []

    def call(e: Any, key: str, system: str, prompt: str, images: list[bytes], *, as_json: bool = True) -> Reply:
        sent.append((system, prompt, as_json))
        return Reply("Egan Bartholomew", 10, 5, truncated=True)

    monkeypatch.setattr("genealogy_agent.llm._openai", call)
    endpoint(second.world, hosted=False)
    second.reader.step()
    assert second.fetched == [] and second.row()["ocr_by"] == "glm-ocr"
    assert set(sent) == {("", "Text Recognition:", False)}
    assert second.world.db.value("SELECT count(*) FROM usage WHERE purpose = 'ocr'") == len(sent)


def test_records_about_the_living_stay_away_from_a_hosted_ocr_model(
        second: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    private = second.scan(5, mentions_living=True)
    sent = []
    monkeypatch.setattr("genealogy_agent.llm._openai", lambda *a, **k: sent.append(1) or Reply("Egan", 1, 1))
    endpoint(second.world, hosted=True)
    second.reader.step()
    assert second.row()["ocr_by"] == "glm-ocr" and second.row(private)["ocr_by"] == ""


def test_an_endpoint_that_is_down_is_tried_again_later(second: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*a: Any, **k: Any) -> Reply:
        raise ModelError("Mine could not be reached.", temporary=True)

    monkeypatch.setattr("genealogy_agent.llm._openai", down)
    endpoint(second.world, hosted=False)
    with pytest.raises(ModelError):
        second.reader.step()
    assert second.row()["ocr_error"] == ""


# Downloads


@pytest.fixture
def fetching(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A second reader that downloads small made-up files from a made-up server."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        info = tarfile.TarInfo("llama-x/llama-server")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"prog"))
    served = {"/engine": archive.getvalue(), "/weights": b"w" * 5000, "/eyes": b"e" * 300}

    def made(name: str) -> File:
        body = served["/" + name]
        return File(name + (".tar.gz" if name == "engine" else ""), f"https://models.test/{name}", len(body),
                    hashlib.sha256(body).hexdigest())

    asked: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.path, request.headers.get("range", "")))
        body = served[request.url.path]
        if r := request.headers.get("range"):
            return httpx.Response(206, content=body[int(r[6:-1]):])
        return httpx.Response(200, content=body)

    real = httpx.Client
    monkeypatch.setattr(ocr.httpx, "Client", lambda **k: real(**k, transport=httpx.MockTransport(answer)))
    model = replace(MODELS[LIGHT], files=(made("weights"), made("eyes")))
    monkeypatch.setitem(MODELS, LIGHT, model)
    reader = SecondReader(world.db, world.settings, world.library, ModelClient(world.db, world.settings,
                          world.secrets), ActionLog(world.db), tmp_path / "models")
    monkeypatch.setattr(SecondReader, "_engine_file", staticmethod(lambda: made("engine")))
    world.settings.update({"ocr": True, "ocr_model": LIGHT})
    return reader, model, served, asked, tmp_path / "models"


def test_the_download_is_checked_and_unpacked_once(fetching: Any) -> None:
    reader, model, _, asked, folder = fetching
    assert not folder.exists()
    reader.step()
    assert reader.downloaded(model) and (folder / "engine" / "engine" / "llama-server").read_bytes() == b"prog"
    assert not list(folder.rglob("*.partial")) and not list(folder.rglob("*.tar.gz"))
    reader.step()
    assert len(asked) == 3


def test_an_interrupted_download_carries_on(fetching: Any) -> None:
    reader, model, _, asked, folder = fetching
    (folder / LIGHT).mkdir(parents=True)
    (folder / LIGHT / "weights.partial").write_bytes(b"w" * 2000)
    reader.step()
    assert reader.downloaded(model) and ("/weights", "bytes=2000-") in asked


def test_a_file_that_is_not_the_expected_one_is_thrown_away(fetching: Any) -> None:
    reader, model, served, _, folder = fetching
    served["/weights"] = b"x" * 5000
    with pytest.raises(OcrError, match="did not arrive as expected"):
        reader.step()
    assert not reader.downloaded(model) and not (folder / LIGHT / "weights.partial").exists()


def test_a_full_disk_is_left_alone(fetching: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    reader, _, _, asked, _ = fetching
    monkeypatch.setattr(ocr.shutil, "disk_usage", lambda p: type("U", (), {"free": 100})())
    with pytest.raises(OcrError, match="not enough disk space"):
        reader.step()
    assert asked == []


def test_only_a_model_that_is_not_in_use_can_be_deleted(fetching: Any, world: World) -> None:
    reader, model, *_ = fetching
    reader.step()
    with pytest.raises(OcrError, match="in use"):
        reader.delete(model)
    world.settings.update({"ocr": False})
    reader.delete(model)
    assert not reader.downloaded(model)


def test_the_thread_reports_a_failure_and_stops_when_told(second: Fixture) -> None:
    second.world.settings.update({"ocr": True, "ocr_model": LIGHT})
    second.answer = OcrError("It stopped.")  # type: ignore[assignment]
    second.reader.start()
    for _ in range(100):
        if second.reader.error:
            break
        threading.Event().wait(0.05)
    assert second.reader.status()["state"] == "error" and second.reader.error == "It stopped."
    second.reader.stop()
    assert not second.reader._thread.is_alive()  # type: ignore[union-attr]


# Through the app


def test_the_switch_and_the_license(inside: TestClient) -> None:  # noqa: F811
    first = inside.get("/api/ocr").json()
    assert first["state"] == "off" and not any(m["downloaded"] for m in first["models"])
    assert inside.post("/api/ocr", json={"on": True}).json()["state"] == "choose"
    r = inside.post("/api/ocr", json={"model": "churro-3b"})
    assert r.status_code == 422 and "license" in r.json()["detail"]
    assert inside.post("/api/ocr", json={"model": "churro-3b", "accept": True}).json()["model"] == "churro-3b"
    assert inside.post("/api/ocr", json={"model": "nope"}).status_code == 422
    assert inside.delete("/api/ocr/churro-3b").status_code == 422
    assert inside.post("/api/ocr", json={"on": False}).json()["state"] == "off"


def test_an_artifact_shows_where_the_readers_differ_until_it_is_checked(inside: TestClient) -> None:  # noqa: F811
    s = inside.app.state.services  # type: ignore[attr-defined]
    inside.post("/api/artifacts", files={"files": ("c.png", picture(3), "image/png")})
    people = [{"id": "p1", "given": "Maude", "surname": "Farwell", "quote": "Maude"}]
    body = {"transcription": "Farwell Maude", "people": people}
    inside.put("/api/artifact/1/reading/0", json=body)
    with s.db.tx() as conn:
        conn.execute("UPDATE reading SET checked = 0, ocr_by = 'LightOnOCR-2 1B', ocr_text = 'Farnell Maude'")
    r = inside.get("/api/artifact/1").json()["readings"][0]
    assert r["people"][0]["ocr"]["notes"] == ["OCR read “Farnell” where this says “Farwell”."]
    inside.put(f"/api/artifact/1/reading/{r['id']}", json=body)
    r = inside.get("/api/artifact/1").json()["readings"][0]
    assert "ocr" not in r["people"][0] and r["ocr_text"] == "Farnell Maude"
    inside.post("/api/artifact/1/ocr")
    assert inside.get("/api/artifact/1").json()["readings"][0]["ocr_by"] == ""

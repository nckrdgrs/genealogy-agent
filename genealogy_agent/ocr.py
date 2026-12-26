"""OCR as a second reader: an OCR model copies each record image, to compare with what the deposition says.

Off unless the user turns it on. The work runs beside the research, on its own thread, because one page can take many
minutes without a graphics card. A deposition never waits for it.
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from difflib import get_close_matches
from pathlib import Path
from typing import IO, Any

import httpx
from PIL import Image

from .actions import ActionLog
from .artifacts import Library
from .db import Database
from .llm import ModelClient, ModelError, NotAvailable
from .names import words
from .ocrmodels import ENGINES, MODELS, File, OcrModel, prompt_for
from .settings import SettingsFile

log = logging.getLogger(__name__)

SPARE = 1024**3  # a download never leaves the disk with less than this
STRIP = 400  # height of the pieces a page is cut into: OCR models are quicker and read better on small pieces
LONGEST = 1500  # tokens for one piece
RETRY = 300  # seconds before trying again after a failure that may pass


class OcrError(Exception):
    """OCR cannot go on. The message is shown to the user."""


class _Stopped(Exception):
    """OCR was turned off, or the app is closing."""

    def __str__(self) -> str:  # shown in the action log
        return "Stopped, because OCR was turned off, its model was changed or the app closed."


# Preparing pages and text --------------------------------------------------------


def _means(image: Image.Image, size: tuple[int, int]) -> list[int]:
    return list(image.resize(size, Image.Resampling.BOX).tobytes())


def _paper(means: list[int]) -> tuple[int, int]:
    """Where the page starts and ends, without the black surround of a microfilm frame."""
    first, last, most = 0, len(means), len(means) // 4
    while first < most and means[first] < 70:
        first += 1
    while last > len(means) - most and means[last - 1] < 70:
        last -= 1
    return first, last


def strips(page: bytes, tall: int = STRIP) -> list[bytes]:
    """Cut a page image across into pieces, each cut made where there is the least ink."""
    image = Image.open(io.BytesIO(page)).convert("L")
    (left, right), (top, bottom) = _paper(_means(image, (image.width, 1))), _paper(_means(image, (1, image.height)))
    image = image.crop((left, top, right, bottom))
    rows = _means(image, (1, image.height))
    light = [sum(rows[max(0, y - 8):y + 9]) for y in range(len(rows))]  # so a cut falls inside a gap, not at its edge
    cuts = [0]
    while image.height - cuts[-1] > tall * 1.4:
        cuts.append(max(range(cuts[-1] + int(tall * .7), cuts[-1] + int(tall * 1.2)), key=light.__getitem__))
    result = []
    for a, b in zip(cuts, [*cuts[1:], image.height], strict=True):
        out = io.BytesIO()
        image.crop((0, max(0, a - 8), image.width, min(image.height, b + 8))).convert("RGB").save(
            out, "JPEG", quality=92)
        result.append(out.getvalue())
    return result


def plain(text: str) -> str:
    """The words in an OCR model's answer, one table row to a line, without markup or runaway repeats."""
    text = re.sub(r"<think>.*?</think>|<thead>\s*</thead>|```\w*", "", text, flags=re.S)
    text = re.sub(r"\s*\n\s*(?=</?t[dhr]\b)", "", text)
    text = re.sub(r"</t[dh]>\s*", " | ", text)
    text = re.sub(r"<br\s*/?>|</(?:tr|p|div|table|h\d|li)>", "\n", text)
    text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>?", "", text))
    lines: list[str] = []
    for line in text.splitlines():
        cells = [" ".join(c.split()) for c in line.split("|")]
        kept: list[str] = []
        for cell in cells:
            if re.search(r"\w", cell) and kept[-2:] != [cell, cell]:
                kept.append(cell)
        line = " | ".join(kept)
        if line and lines[-2:] != [line, line]:
            lines.append(line)
    return "\n".join(lines)


def compare(person: Any, text: str) -> dict[str, Any]:
    """Whether the OCR reading has the same name, age and years as the deposition gives one person.

    A difference means one of the two readers slipped. It does not say which, so it is something to look at.
    """
    if not text.strip():
        return {"agrees": False, "notes": []}
    seen = words(text)
    notes, exact, looked = [], 0, 0
    for word in dict.fromkeys(words(f"{person['given']} {person['surname']}")):
        if len(word) < 3:
            continue
        looked += 1
        if word in seen:
            exact += 1
        elif close := get_close_matches(word, seen, 1, 0.7):
            notes.append(f"OCR read “{close[0].capitalize()}” where this says “{word.capitalize()}”.")
        else:
            notes.append(f"OCR did not find “{word.capitalize()}” on the page.")
    numbers = set(re.findall(r"\d+", text))
    for label, value in (("age", person["age"]), ("birth year", person["birth_date"]),
                         ("death year", person["death_date"])):
        pattern = r"\d+" if label == "age" else r"\b\d{4}\b"
        if any(n not in numbers for n in re.findall(pattern, value or "")):
            notes.append(f"OCR did not find the {label} {value} on the page.")
    return {"agrees": bool(looked) and exact == looked and not notes, "notes": notes}


# Running a downloaded model --------------------------------------------------------


class LocalModel:
    """llama.cpp's server, running one downloaded model for as long as there are pages to read."""

    def __init__(self, engine: Path, model: OcrModel, folder: Path) -> None:
        self.model, self.folder = model, folder
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.output: IO[bytes] = open(folder / "last-run.log", "wb")  # noqa: SIM115 - closed in stop
        weights, eyes = (folder / model.id / f.name for f in model.files)
        # One processor is left for the app, and the keys in this process's environment are not passed on.
        command = [str(engine / "llama-server"), "-m", str(weights), "--mmproj", str(eyes), "--host", "127.0.0.1",
                   "--port", str(self.port), "-c", "8192", "-np", "1", "-t", str(max(1, (os.cpu_count() or 2) - 1))]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=self.output,
                                            stderr=self.output, cwd=engine,
                                            env={"PATH": os.environ.get("PATH", ""), "HOME": "/tmp"})
        except OSError as exc:
            self.output.close()
            raise OcrError(f"The OCR program could not start: {exc.strerror or exc}.") from exc
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=1800, trust_env=False)

    def wait(self, active: Callable[[], bool]) -> None:
        for _ in range(600):
            if not active():
                raise _Stopped
            if self.process.poll() is not None:
                raise OcrError(f"{self.model.name} could not start. It needs about {self.model.memory} of free "
                               f"memory. {self._why()}")
            try:
                if self.client.get("/health", timeout=5).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise OcrError(f"{self.model.name} took too long to start.")

    def _why(self) -> str:
        self.output.flush()
        lines = (self.folder / "last-run.log").read_text(errors="replace").splitlines()
        return next((x.strip()[-200:] for x in reversed(lines) if "error" in x.lower()), "")

    def read(self, image: bytes) -> str:
        content: list[dict[str, Any]] = [{"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.b64encode(image).decode()}}]
        if self.model.prompt:
            content.append({"type": "text", "text": self.model.prompt})
        try:
            r = self.client.post("/v1/chat/completions", json={
                "messages": [{"role": "user", "content": content}], "temperature": 0, "max_tokens": LONGEST,
                "chat_template_kwargs": {"enable_thinking": False}})
            r.raise_for_status()
            return r.json()["choices"][0]["message"].get("content") or ""
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            if self.process.poll() is not None:
                raise OcrError(f"{self.model.name} stopped while reading. It needs about {self.model.memory} of "
                               "free memory.") from exc
            raise OcrError(f"{self.model.name} could not read a page ({type(exc).__name__}).") from exc

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.client.close()
        self.output.close()


# The second reader ------------------------------------------------------------------


class SecondReader:
    """Downloads the chosen model when OCR is on, then reads the images that have a deposition but no OCR."""

    def __init__(self, db: Database, settings: SettingsFile, library: Library, model: ModelClient,
                 actions: ActionLog, folder: Path, resting: Callable[[], bool] = lambda: False) -> None:
        self.db, self.settings, self.library, self.model = db, settings, library, model
        self.actions, self.folder, self.resting = actions, folder, resting
        self.error = ""
        self.progress: tuple[int, int] | None = None  # bytes fetched, of
        self.reading = ""  # title of the artifact being read
        self._closing = threading.Event()
        self._wake = threading.Event()
        self._using = ""  # the model whose files are being fetched or run
        self._thread: threading.Thread | None = None
        self._local: LocalModel | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="ocr", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._closing.set()
        self._wake.set()
        if local := self._local:
            local.process.terminate()  # ends the request it is waiting for
        if self._thread:
            self._thread.join(8)

    def changed(self) -> None:
        """The settings changed, or the user asked to try again."""
        self.error = ""
        if (local := self._local) and not self._wanted(local.model.id):
            local.process.terminate()
        self._wake.set()

    def _wanted(self, ref: str) -> bool:
        s = self.settings.get()
        return s.ocr and s.ocr_model == ref and not self._closing.is_set()

    # What the screens show

    def downloaded(self, model: OcrModel) -> bool:
        return all((self.folder / model.id / f.name).is_file() for f in model.files)

    def status(self) -> dict[str, Any]:
        s = self.settings.get()
        state = ("off" if not s.ocr else "choose" if not s.ocr_model else "error" if self.error
                 else "downloading" if self.progress else "reading" if self.reading
                 else "ready" if "/" in s.ocr_model or self.downloaded(MODELS[s.ocr_model]) else "starting")
        done, total = self.progress or (0, 0)
        return {"on": s.ocr, "model": s.ocr_model, "state": state, "error": self.error, "reading": self.reading,
                "done": done, "total": total, "waiting": len(self._waiting()) if s.ocr else 0,
                "fixed": {k: v for k, v in self.settings.env.fixed.items() if k in ("ocr", "ocr_model")},
                "models": [{"id": m.id, "name": m.name, "about": m.about, "size": m.size, "memory": m.memory,
                            "license": m.license, "license_url": m.license_url, "terms": m.terms,
                            "downloaded": self.downloaded(m), "held": (self.folder / m.id).exists()}
                           for m in MODELS.values()]}

    def delete(self, model: OcrModel) -> None:
        if self._wanted(model.id):
            raise OcrError("This model is in use. Turn OCR off or choose another model first.")
        if self._using == model.id:
            raise OcrError("The model is still being put away. Try again in a moment.")
        shutil.rmtree(self.folder / model.id, ignore_errors=True)

    # The work

    def _waiting(self) -> list[Any]:
        """Depositions of images that no one has checked and OCR has not read. Newest first."""
        return self.db.all(
            "SELECT r.id AS reading_id, r.page_from, r.page_to, a.* FROM reading r "
            "JOIN artifact a ON a.id = r.artifact_id WHERE r.checked = 0 AND r.ocr_by = '' AND r.ocr_error = '' "
            "AND a.ai_allowed = 1 AND a.mime != 'text/plain' ORDER BY r.id DESC")

    def _run(self) -> None:
        while not self._closing.is_set():
            pause = 20.0
            try:
                self.step()
            except _Stopped:
                pause = 0.5
            except (OcrError, ModelError) as exc:
                self.error, pause = str(exc), RETRY
            except Exception as exc:  # OCR is an extra, so it must never take the app down with it
                log.exception("OCR failed")
                self.error, pause = f"OCR failed ({type(exc).__name__}). Details are in the container log.", RETRY
            self._wake.wait(pause)
            self._wake.clear()

    def step(self) -> None:
        """Fetch the chosen model if it is missing, then read everything that is waiting."""
        s = self.settings.get()
        if not s.ocr or not s.ocr_model:
            return
        ref = self._using = s.ocr_model
        try:
            if "/" not in ref:
                self._fetch_all(MODELS[ref])
            self.error = ""
            if self.resting() or ("/" in ref and self.model.share_spent(ref)) or not self._waiting():
                return
            with self._reader(ref) as (name, read):
                tried: set[int] = set()
                while not self.resting():
                    if not self._wanted(ref):
                        raise _Stopped
                    doc = next((d for d in self._waiting() if d["reading_id"] not in tried), None)
                    if doc is None:
                        return
                    tried.add(doc["reading_id"])
                    self._read(ref, name, read, doc)
        finally:
            self._using = ""

    @contextmanager
    def _reader(self, ref: str) -> Iterator[tuple[str, Callable[[bytes, bool], str]]]:
        """Something that turns an image into text, and the name to sign it with."""
        if "/" in ref:
            name = ref.split("/", 1)[1]
            yield name, lambda image, private: self.model.transcribe(prompt_for(name), image, private=private,
                                                                     endpoint_id=ref)
            return
        self._local = local = LocalModel(self._engine(), MODELS[ref], self.folder)
        try:
            local.wait(lambda: self._wanted(ref))
            yield local.model.name, lambda image, private: local.read(image)
        finally:
            self._local = None
            local.stop()

    def _read(self, ref: str, name: str, read: Callable[[bytes, bool], str], doc: Any) -> None:
        self.reading = doc["title"]
        try:
            with self.actions.run("OCR", f"{doc['title']} · {name}") as action:
                found = []
                for page in range(doc["page_from"], doc["page_to"] + 1):
                    for piece in strips(self.library.page_image(doc, page)):
                        try:
                            found.append(read(piece, bool(doc["mentions_living"])))
                        except (OcrError, ModelError):
                            if not self._wanted(ref):
                                raise _Stopped from None
                            raise
                        if not self._wanted(ref):
                            raise _Stopped
                text = plain("\n".join(found))
                action.detail = f"{len(text.split())} words" if text else "No text found"
            self._keep(doc, ocr_text=text, ocr_by=name)
        except NotAvailable:  # this record may not go to that model, or not now; it stays waiting
            return
        except ModelError as exc:
            if exc.temporary:
                raise
            self._keep(doc, ocr_error=str(exc))
        except (OSError, ValueError) as exc:
            self._keep(doc, ocr_error=f"The image could not be opened ({type(exc).__name__}).")
        finally:
            self.reading = ""

    def _keep(self, doc: Any, **values: str) -> None:
        with self.db.tx() as conn:
            conn.execute(f"UPDATE reading SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                         (*values.values(), doc["reading_id"]))

    # Downloads

    def _engine(self) -> Path:
        return self.folder / "engine" / self._engine_file().name.removesuffix(".tar.gz")

    @staticmethod
    def _engine_file() -> File:
        found = ENGINES.get(platform.machine().lower())
        if found is None or sys.platform != "linux":
            raise OcrError("A downloaded model runs only in the Docker image or on Linux. Choose a model on one of "
                           "your endpoints instead.")
        return found

    def _fetch_all(self, model: OcrModel) -> None:
        engine, program = self._engine(), self._engine_file()
        needed = [] if (engine / "llama-server").is_file() else [(program, self.folder / "engine" / program.name)]
        needed += [(f, path) for f in model.files if not (path := self.folder / model.id / f.name).is_file()]
        if not needed:
            return
        total, before = sum(f.size for f, _ in needed), 0
        try:
            with self.actions.run("OCR download", f"{model.name}, {total / 1e9:.1f} GB") as action:
                self.progress = (0, total)
                for file, path in needed:
                    self._fetch(file, path, model.id, before, total)
                    before += file.size
                if not (engine / "llama-server").is_file():
                    self._unpack(self.folder / "engine" / program.name, engine)
                action.detail = "Downloaded and checked"
        except OSError as exc:
            raise OcrError(f"The model could not be saved in the models folder: {exc.strerror or exc}.") from exc
        finally:
            self.progress = None

    def _fetch(self, file: File, path: Path, ref: str, before: int, total: int) -> None:
        """Download one file, carrying on from where an earlier try stopped."""
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".partial")
        have = partial.stat().st_size if partial.exists() else 0
        if shutil.disk_usage(path.parent).free < file.size - have + SPARE:
            raise OcrError(f"There is not enough disk space. {file.name} needs {file.size / 1e9:.1f} GB, with 1 GB "
                           "left over.")
        if have < file.size:
            try:
                with httpx.Client(timeout=60, follow_redirects=True) as client, client.stream(
                        "GET", file.url, headers={"Range": f"bytes={have}-"} if have else {}) as r:
                    if r.status_code not in (200, 206):
                        raise OcrError(f"{r.url.host} answered with error {r.status_code} for {file.name}.")
                    if r.status_code == 200:
                        have = 0
                    with open(partial, "ab" if have else "wb") as out:
                        for chunk in r.iter_bytes(1 << 20):
                            if not self._wanted(ref):
                                raise _Stopped
                            out.write(chunk)
                            have += len(chunk)
                            self.progress = (before + have, total)
                            if have > file.size:
                                break
            except httpx.HTTPError as exc:
                raise OcrError(f"The download of {file.name} was interrupted ({type(exc).__name__}). It carries on "
                               "from there in a few minutes.") from exc
        with open(partial, "rb") as done:
            digest = hashlib.file_digest(done, "sha256").hexdigest()
        if digest != file.sha256:
            partial.unlink()
            raise OcrError(f"{file.name} did not arrive as expected, so it was thrown away.")
        partial.replace(path)

    @staticmethod
    def _unpack(archive: Path, target: Path) -> None:
        fresh = target.with_name(target.name + ".partial")
        shutil.rmtree(fresh, ignore_errors=True)
        with tarfile.open(archive) as tar:
            tar.extractall(fresh, filter="data")
        (inner,) = fresh.iterdir()
        inner.replace(target)
        fresh.rmdir()
        archive.unlink()


def notes(row: Any, people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What OCR makes of each person, for a deposition no one has checked yet."""
    if row["checked"] or not row["ocr_by"]:
        return people
    return [{**p, "ocr": compare(p, row["ocr_text"])} for p in people]

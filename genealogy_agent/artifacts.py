"""Storing artifacts and turning them into page images or text a model can read.

Files are laid out the way Immich lays out its assets: every artifact has a permanent random assetId, the original
is kept untouched under that id, and smaller copies made from it sit in a separate folder that can be rebuilt.

    library/originals/ab/cd/abcd….jpg
    library/thumbs/ab/cd/abcd…_thumbnail.jpg
    library/thumbs/ab/cd/abcd…_preview_1.jpg
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageOps, ImageSequence

from .db import Change, Database, now

log = logging.getLogger(__name__)
logging.getLogger("pdfminer").setLevel(logging.ERROR)  # it warns about every odd font

MAX_BYTES = 60 * 1024 * 1024
MAX_PAGES = 200
MAX_TEXT = 60_000
WHOLE_PAGE = 12_000  # bytes of a web page the agent found that are kept complete
CHOSEN_PAGE = 50_000  # and of one the user chose
PAGES_PER_READ = 3  # kept together as one reading, though each page is asked about by itself
SKIM_SIDE = 1100
BAND_SIDE = 4000
THUMB_SIDE = 360
MODEL_SIDE = 2400  # long side sent to a model; enough for census handwriting
WHITE_PAGES = "white pages cleared"  # kept in the database once done
Image.MAX_IMAGE_PIXELS = 250_000_000


class ArtifactError(ValueError):
    pass


def sniff(data: bytes) -> str:
    if data.startswith(b"%PDF"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data[:4] in (b"II*\0", b"MM\0*"):
        return "image/tiff"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc"):
        raise ArtifactError("HEIC photos are not supported. Save the photo as JPEG and try again.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text or not text.strip():
        raise ArtifactError("This file type is not supported. Use JPEG, PNG, TIFF, WebP, PDF or plain text.")
    if re.match(r"\ufeff?\s*0 HEAD\b", text):
        raise ArtifactError("This is a GEDCOM family tree, not a record. Import it on the Trees page.")
    return "text/plain"


EXTENSION = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/tiff": "tif",
             "image/webp": "webp", "image/gif": "gif", "text/plain": "txt"}


def eight_bit(image: Image.Image) -> Image.Image:
    """A scan with 16 bits for each pixel, brought down to 8. Converted as it is, nearly all of it would be white."""
    if not image.mode.startswith("I"):
        return image
    deep = image.convert("I")
    if image.mode == "I" and deep.getextrema()[1] <= 255:  # type: ignore[operator]
        return deep.convert("L")
    return deep.point(lambda v: v / 256).convert("L")


def count_pages(data: bytes, mime: str) -> int:
    try:
        if mime == "application/pdf":
            with pdfium.PdfDocument(data) as pdf:
                return len(pdf)
        if mime.startswith("image/"):
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                return getattr(image, "n_frames", 1) if mime == "image/tiff" else 1
    except Exception as exc:
        raise ArtifactError("This file is damaged or locked with a password.") from exc
    return 1


def nested(folder: str, asset_id: str, name: str) -> str:
    """Two levels of folders from the start of the id, so no folder grows huge."""
    return f"{folder}/{asset_id[:2]}/{asset_id[2:4]}/{name}"


def original_path(asset_id: str, mime: str) -> str:
    return nested("originals", asset_id, f"{asset_id}.{EXTENSION[mime]}")


class Library:
    """Files under /data/library. The checksum of the content collapses duplicates."""

    def __init__(self, db: Database, folder: Path, old: Path | None = None) -> None:
        self.db, self.folder = db, folder
        folder.mkdir(parents=True, exist_ok=True)
        if old and old.is_dir():
            self._move_in(old)
        self._clear_white_pages()

    def _clear_white_pages(self) -> None:
        """Remove, once, the previews of scans with 16 bits a pixel. Before version 4.22.1 they came out white."""
        if self.db.get(WHITE_PAGES):
            return
        for a in self.db.all("SELECT * FROM artifact WHERE mime IN ('image/tiff', 'image/png')"):
            try:
                with Image.open(self.folder / a["file"]) as image:
                    deep = any(frame.mode.startswith("I") for frame in ImageSequence.Iterator(image))
            except Exception as exc:  # a file that is missing or damaged has no preview to put right
                log.info("The previews of %s were not checked: %s", a["asset_id"], exc)
                continue
            if deep:
                self._remove_previews(a)
        self.db.set(WHITE_PAGES, True)

    def _move_in(self, old: Path) -> None:
        """Bring files over from the version 2 folder. Safe to stop and repeat at any point."""
        for a in self.db.all("SELECT * FROM artifact WHERE file NOT LIKE 'originals/%'"):
            name = original_path(a["asset_id"], a["mime"])
            source, target = old / a["file"], self.folder / name
            if source.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                source.replace(target)
            if target.exists():
                with self.db.tx() as conn:
                    conn.execute("UPDATE artifact SET file = ? WHERE id = ?", (name, a["id"]))
        for folder in [*old.iterdir(), old]:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()

    def add(self, c: Change, data: bytes, title: str, *, source: str = "", url: str = "", kind: str = "record",
            ai_allowed: bool = True, mentions_living: bool = False, manual: bool = False,
            original_name: str = "") -> tuple[int, bool]:
        """Store a file. Returns its id and whether it is new."""
        if len(data) > MAX_BYTES:
            raise ArtifactError(f"Files can be up to {MAX_BYTES // 1024 // 1024} MB.")
        mime = sniff(data)
        if mime == "text/plain" and len(data) > MAX_TEXT:
            raise ArtifactError(f"Text files can be up to {MAX_TEXT // 1000} KB. Keep only the part about the family.")
        digest = hashlib.sha256(data).hexdigest()
        existing = self.db.value("SELECT id FROM artifact WHERE sha256 = ?", digest)
        if existing:
            log.info("%s is already here", title)
            return existing, False
        pages = count_pages(data, mime)
        if pages > MAX_PAGES:
            raise ArtifactError(f"This file has {pages} pages. Split it into parts of up to {MAX_PAGES}.")
        asset_id = str(uuid4())
        name = original_path(asset_id, mime)
        self._write(self.folder / name, data)
        doc_id = c.insert("artifact", asset_id=asset_id, original_name=(original_name or title)[:200], sha256=digest,
                          file=name, mime=mime, title=title.strip()[:200] or "Untitled",
                          source=source, url=url, kind=kind, ai_allowed=int(ai_allowed),
                          mentions_living=int(mentions_living), pages=pages,
                          status="manual" if manual or not ai_allowed else "new", created_at=now())
        log.info("Stored %s: %s, %s KB, %d pages%s", title, mime, f"{len(data) / 1024:,.0f}", pages,
                 "" if ai_allowed else ". No model may read it")
        return doc_id, True

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(f"{path.name}.{uuid4().hex[:8]}.partial")
        with partial.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())  # the inbox deletes its copy next, so this one must outlast a power cut
        partial.replace(path)

    def write(self, name: str, data: bytes) -> None:
        """Store a file under a name of its own."""
        self._write(self.folder / name, data)

    def attach(self, c: Change, artifact_id: int, name: str, data: bytes, url: str = "") -> bool:
        """Keep a file beside an artifact. Returns whether it is new there."""
        mime, digest = sniff(data), hashlib.sha256(data).hexdigest()
        if len(data) > MAX_BYTES or c.conn.execute(
                "SELECT 1 FROM attachment WHERE artifact_id = ? AND (sha256 = ? OR name = ?) UNION "
                "SELECT 1 FROM artifact WHERE id = ? AND sha256 = ?",
                (artifact_id, digest, name, artifact_id, digest)).fetchone():
            return False
        uid = str(uuid4())
        file = original_path(uid, mime)
        self._write(self.folder / file, data)
        log.info("Stored %s beside record %d, %s KB", name, artifact_id, f"{len(data) / 1024:,.0f}")
        c.insert("attachment", uid=uid, artifact_id=artifact_id, name=name, file=file, mime=mime, sha256=digest,
                 size=len(data), url=url, created_at=now())
        return True

    def attached(self, artifact_id: int) -> list[Any]:
        return self.db.all("SELECT * FROM attachment WHERE artifact_id = ? ORDER BY id", artifact_id)

    def delete(self, doc: Any, attached: Iterable[Any] = ()) -> None:
        """Remove an artifact's original, everything made from it and the files kept beside it."""
        log.info("Deleting the files of %s", doc["title"])
        for x in (doc, *attached):
            (self.folder / x["file"]).unlink(missing_ok=True)
        self._remove_previews(doc)

    def _remove_previews(self, doc: Any) -> None:
        thumbs = (self.folder / nested("thumbs", doc["asset_id"], "x")).parent
        for path in thumbs.glob(f"{doc['asset_id']}_*"):
            path.unlink(missing_ok=True)

    def text(self, doc: Any) -> str:
        return (self.folder / doc["file"]).read_text(encoding="utf-8")

    def _made(self, doc: Any, kind: str, page: int, side: int) -> bytes:
        path = self.folder / nested("thumbs", doc["asset_id"], f"{doc['asset_id']}_{kind}.jpg")
        if path.exists():
            return path.read_bytes()
        log.debug("Drawing %s of %s", kind.replace("_", " "), doc["title"])
        data = self._render(doc, page, side)
        self._write(path, data)
        return data

    def thumbnail(self, doc: Any) -> bytes:
        return self._made(doc, "thumbnail", 1, THUMB_SIDE)

    def page_image(self, doc: Any, page: int) -> bytes:
        """One page as an upright JPEG, counted from 1."""
        return self._made(doc, f"preview_{page}", page, MODEL_SIDE)

    def small_image(self, doc: Any, page: int) -> bytes:
        """A page just large enough to make out the names on it."""
        return self._render(doc, page, SKIM_SIDE)

    def band(self, doc: Any, page: int, centre: float) -> bytes:
        """An enlarged strip across a page, a quarter of it tall, around a place given from 0 at the top to 1."""
        with Image.open(io.BytesIO(self._render(doc, page, BAND_SIDE))) as image:
            half = image.height // 8
            middle = min(max(int(centre * image.height), half), image.height - half)
            out = io.BytesIO()
            image.crop((0, middle - half, image.width, middle + half)).save(out, "JPEG", quality=92)
        return out.getvalue()

    def strip(self, doc: Any, page: int, top: float, bottom: float) -> bytes:
        """The part of a page between two heights, from 0 at the top to 1, larger than on the image of the page."""
        with Image.open(io.BytesIO(self._render(doc, page, BAND_SIDE))) as image:
            part = image.crop((0, int(top * image.height), image.width, max(int(bottom * image.height), 1)))
            part.thumbnail((MODEL_SIDE, MODEL_SIDE))
            out = io.BytesIO()
            part.save(out, "JPEG", quality=90)
        return out.getvalue()

    def page_texts(self, doc: Any) -> list[str]:
        """The text inside a PDF, page by page. Empty for scans and for anything else."""
        if doc["mime"] != "application/pdf":
            return []
        with pdfium.PdfDocument(self.folder / doc["file"]) as pdf:
            return [pdf[n].get_textpage().get_text_bounded() for n in range(len(pdf))]

    def marks(self, doc: Any, page: int, quotes: list[str]) -> list[list[float]]:
        """Where words stand on a PDF page, as left, top, width and height in parts of the page.

        Empty for a scan, which has no text to look in, and for a page that is turned.
        """
        if doc["mime"] != "application/pdf":
            return []
        found: list[list[float]] = []
        with pdfium.PdfDocument(self.folder / doc["file"]) as pdf:
            p = pdf[page - 1]
            if p.get_rotation():
                return []
            left, bottom, right, top = p.get_cropbox()
            width, height = right - left, top - bottom
            text = p.get_textpage()
            words = text.get_text_range()
            for quote in quotes:
                parts = [re.escape(x) for x in quote.split()]
                if not parts or not (m := re.search(r"\s+".join(parts), words, re.I)):
                    continue
                for n in range(text.count_rects(m.start(), m.end() - m.start())):
                    x1, y1, x2, y2 = text.get_rect(n)
                    found.append([round(v, 4) for v in ((x1 - left) / width, (top - y2) / height,
                                                        (x2 - x1) / width, (y2 - y1) / height)])
        return found

    def page_text(self, doc: Any, page: int) -> tuple[str, str, bool]:
        """The text stored in a PDF for one page, its ruled tables, and whether that text is the page itself.

        It is not when the page is a scan, where the text is only what some program made of the picture.
        """
        if doc["mime"] != "application/pdf":
            return "", "", False
        path = self.folder / doc["file"]
        with pdfium.PdfDocument(path) as pdf:
            p = pdf[page - 1]
            text = p.get_textpage().get_text_bounded().replace("\r\n", "\n").replace("\r", "\n").strip()
            if len(text) < 40 or sum(c.isalnum() or c.isspace() for c in text) < 0.6 * len(text) or "\ufffd" in text:
                return "", "", False
            width, height = p.get_size()
            pictures = [o.get_bounds() for o in p.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
        drawn = all((r - x) * (t - b) < 0.4 * width * height for x, b, r, t in pictures)
        return text, _tables(path, page) if drawn else "", drawn

    def _render(self, doc: Any, page: int, side: int) -> bytes:
        path, mime = self.folder / doc["file"], doc["mime"]
        if mime == "application/pdf":
            with pdfium.PdfDocument(path) as pdf:
                p = pdf[page - 1]
                width, height = p.get_size()
                image = p.render(scale=min(side / max(width, height), 8)).to_pil()
        else:
            with Image.open(path) as opened:
                if page > 1:
                    opened.seek(page - 1)
                image = ImageOps.exif_transpose(opened)
                image.load()
        image = eight_bit(image)
        if image.mode not in ("RGB", "L"):
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        image.thumbnail((side, side))
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue()


def _tables(path: Path, page: int) -> str:
    """The ruled tables of a PDF page, one row to a line. Unlike the plain text, they keep the cells left empty."""
    try:
        with pdfplumber.open(path, pages=[page]) as pdf:
            found = pdf.pages[0].extract_tables()
    except Exception as exc:  # it raises all kinds of errors on odd files, and the text and the image are enough
        log.info("No tables could be read from page %s of %s: %s", page, path.name, exc)
        return ""
    return "\n\n".join("\n".join(" | ".join(" ".join((cell or "").split()) for cell in row) for row in table)
                       for table in found if len(table) > 1 and len(table[0]) > 1)


def passages(text: str, names: list[tuple[str, str]], *, around: int = 1500, limit: int = 9000,
             whole: int = 0) -> str:
    """The parts of a long page or book near a name, so a model is not sent the whole thing.

    A page of up to ``whole`` characters that has the name is given complete.
    """
    patterns = []
    for given, surname in names:
        if given.split() and surname:
            first, last = re.escape(given.split()[0]), re.escape(surname)
            patterns.append(rf"\b{first}\b[^;,]{{0,25}}\s+{last}\b|\b{last},?\s+{first}\b")
    if not patterns:
        return ""
    if len(text.encode()) <= whole:
        return text if re.search("|".join(patterns), text, re.I) else ""
    spans: list[list[int]] = []
    for m in re.finditer("|".join(patterns), text, re.I):
        start, end = max(0, m.start() - around), min(len(text), m.end() + around)
        if spans and start <= spans[-1][1]:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    out, used = [], 0
    for start, end in spans:
        piece = text[start:end][: limit - used]
        if len(piece) < 80:
            break
        out.append(piece)
        used += len(piece)
    return "\n[...]\n".join(out)

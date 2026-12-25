"""Storing records and turning them into page images or text a model can read."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from .db import Change, Database, now

MAX_BYTES = 60 * 1024 * 1024
MAX_PAGES = 200
MAX_TEXT = 60_000
PAGES_PER_READ = 3
MODEL_SIDE = 2400  # long side sent to a model; enough for census handwriting
Image.MAX_IMAGE_PIXELS = 250_000_000


class DocumentError(ValueError):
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
        raise DocumentError("HEIC photos are not supported. Save the photo as JPEG and try again.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text or not text.strip():
        raise DocumentError("This file type is not supported. Use JPEG, PNG, TIFF, WebP, PDF or plain text.")
    return "text/plain"


EXTENSION = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/tiff": "tif",
             "image/webp": "webp", "image/gif": "gif", "text/plain": "txt"}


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
        raise DocumentError("This file is damaged or locked with a password.") from exc
    return 1


class Library:
    """Files under /data/documents, named by their content so duplicates collapse."""

    def __init__(self, db: Database, folder: Path) -> None:
        self.db, self.folder = db, folder
        folder.mkdir(parents=True, exist_ok=True)

    def add(self, c: Change, data: bytes, title: str, *, source: str = "", url: str = "", kind: str = "record",
            ai_allowed: bool = True, mentions_living: bool = False, manual: bool = False) -> tuple[int, bool]:
        """Store a file. Returns its id and whether it is new."""
        if len(data) > MAX_BYTES:
            raise DocumentError(f"Files can be up to {MAX_BYTES // 1024 // 1024} MB.")
        mime = sniff(data)
        if mime == "text/plain" and len(data) > MAX_TEXT:
            raise DocumentError(f"Text files can be up to {MAX_TEXT // 1000} KB. Keep only the part about the family.")
        digest = hashlib.sha256(data).hexdigest()
        existing = self.db.value("SELECT id FROM document WHERE sha256 = ?", digest)
        if existing:
            return existing, False
        pages = count_pages(data, mime)
        if pages > MAX_PAGES:
            raise DocumentError(f"This file has {pages} pages. Split it into parts of up to {MAX_PAGES}.")
        name = f"{digest[:2]}/{digest}.{EXTENSION[mime]}"
        path = self.folder / name
        path.parent.mkdir(exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_bytes(data)
        partial.replace(path)
        doc_id = c.insert("document", sha256=digest, file=name, mime=mime, title=title.strip()[:200] or "Untitled",
                          source=source, url=url, kind=kind, ai_allowed=int(ai_allowed),
                          mentions_living=int(mentions_living), pages=pages,
                          status="manual" if manual or not ai_allowed else "new", created_at=now())
        return doc_id, True

    def text(self, doc: object) -> str:
        return (self.folder / doc["file"]).read_text(encoding="utf-8")  # type: ignore[index]

    def page_image(self, doc: object, page: int, side: int = MODEL_SIDE) -> bytes:
        """One page as an upright JPEG, counted from 1."""
        path = self.folder / doc["file"]  # type: ignore[index]
        mime = doc["mime"]  # type: ignore[index]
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
        if image.mode not in ("RGB", "L"):
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        image.thumbnail((side, side))
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue()


def passages(text: str, names: list[tuple[str, str]], *, around: int = 1500, limit: int = 9000) -> str:
    """The parts of a long page or book near a name, so a model is not sent the whole thing."""
    patterns = []
    for given, surname in names:
        if given.split() and surname:
            first, last = re.escape(given.split()[0]), re.escape(surname)
            patterns.append(rf"\b{first}\b[^;,]{{0,25}}\s+{last}\b|\b{last},?\s+{first}\b")
    if not patterns:
        return ""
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

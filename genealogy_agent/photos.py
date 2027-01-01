"""Pictures of people, kept apart from the records because no model is to read them.

A picture is saved again as an upright JPEG of modest size, without the data a camera adds, such as where it was taken.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image, ImageOps

from .artifacts import MAX_BYTES, ArtifactError, Library, eight_bit, nested, sniff
from .db import Change, Database, now

SIDE = 1600  # the longest side kept
SMALL = 320  # and that of the copy shown beside a name


def _path(uid: str) -> str:
    return nested("photos", uid, f"{uid}.jpg")


def _small(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as image:
        face = ImageOps.fit(image, (SMALL, SMALL), centering=(0.5, 0.3))  # a face is seldom in the lower half
        out = io.BytesIO()
        face.save(out, "JPEG", quality=85)
    return out.getvalue()


def prepare(data: bytes) -> bytes:
    if len(data) > MAX_BYTES:
        raise ArtifactError(f"Files can be up to {MAX_BYTES // 1024 // 1024} MB.")
    if not sniff(data).startswith("image/"):
        raise ArtifactError("Choose a picture, such as a JPEG or PNG. Add papers under Records instead.")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = eight_bit(ImageOps.exif_transpose(opened)).convert("RGB")
            image.thumbnail((SIDE, SIDE))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=88)
    except Exception as exc:
        raise ArtifactError("This picture is damaged.") from exc
    return out.getvalue()


def add(library: Library, c: Change, person_id: int, data: bytes, title: str = "") -> bool:
    """Keep a picture of someone. The first one becomes their portrait. Returns whether it is new."""
    kept = prepare(data)
    digest = hashlib.sha256(kept).hexdigest()
    before = c.conn.execute("SELECT sha256 FROM photo WHERE person_id = ?", (person_id,)).fetchall()
    if any(r["sha256"] == digest for r in before):
        return False
    uid = str(uuid4())
    library.write(_path(uid), kept)
    library.write(small(uid), _small(kept))
    c.insert("photo", uid=uid, person_id=person_id, title=title.strip()[:200], file=_path(uid), sha256=digest,
             portrait=int(not before), created_at=now())
    return True


def small(uid: str) -> str:
    return nested("thumbs", uid, f"{uid}_portrait.jpg")


def file(library: Library, photo: Any, *, little: bool = False) -> Path:
    """Where a picture is. The small copy is made again if it was lost, as after a restored backup."""
    whole = library.folder / photo["file"]
    if not little:
        return whole
    path = library.folder / small(photo["uid"])
    if not path.is_file():
        library.write(small(photo["uid"]), _small(whole.read_bytes()))
    return path


def choose(db: Database, c: Change, photo: Any) -> None:
    """Make this the portrait."""
    for other in db.all("SELECT id FROM photo WHERE person_id = ? AND portrait = 1", photo["person_id"]):
        c.update("photo", other["id"], portrait=0)
    c.update("photo", photo["id"], portrait=1)


def remove(db: Database, c: Change, photo: Any) -> None:
    """Take a picture off a profile. Its file stays, so that this can be undone."""
    c.delete("photo", photo["id"])
    if photo["portrait"] and (rest := db.one("SELECT * FROM photo WHERE person_id = ? ORDER BY id",
                                             photo["person_id"])):
        c.update("photo", rest["id"], portrait=1)


def portraits(db: Database) -> dict[int, str]:
    return {r["person_id"]: r["uid"] for r in db.all("SELECT person_id, uid FROM photo WHERE portrait = 1")}

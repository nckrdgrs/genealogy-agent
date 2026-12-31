"""Portraits, and the family report that shows them."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from conftest import World
from numbers_client import TestClient
from PIL import Image
from test_merging import app, person  # noqa: F401

from genealogy_agent import photos, report
from genealogy_agent.artifacts import ArtifactError
from genealogy_agent.backup import Backups


def picture(color: str = "red", size: tuple[int, int] = (3000, 2000)) -> bytes:
    out = io.BytesIO()
    image = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x0112] = 6  # turned on its side by the camera
    exif[0x010E] = "Taken at home"
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def family(world: World) -> tuple[int, int, int]:
    child = world.person("Oren", "Tallis", "M", "14 Feb 1902", "Harlow, Ohio", death="1964", root=True)
    father = world.person("Amos", "Tallis", "M", "1870", death="1931")
    mother = world.person("Lettie", "Quimby", "F", "1874", death="1950")
    world.parent(child, father, "father")
    world.parent(child, mother, "mother")
    return child, father, mother


def test_a_photo_is_stored_upright_and_without_camera_data(world: World) -> None:
    child, *_ = family(world)
    with world.db.change("you", "edit", "Photo") as c:
        assert photos.add(world.library, c, child, picture()) and not photos.add(world.library, c, child, picture())
        assert photos.add(world.library, c, child, picture("blue"))
    first, second = world.db.all("SELECT * FROM photo ORDER BY id")
    assert (first["portrait"], second["portrait"]) == (1, 0)
    with Image.open(photos.file(world.library, first)) as image:
        assert image.size == (1067, 1600) and not image.getexif()
    small = photos.file(world.library, first, little=True)
    small.unlink()
    with Image.open(photos.file(world.library, first, little=True)) as image:  # made again
        assert image.size == (photos.SMALL, photos.SMALL)
    with world.db.change("you", "edit", "Removed") as c:
        photos.remove(world.db, c, first)
    assert photos.portraits(world.db) == {child: second["uid"]}
    world.db.undo(c.event_id)
    assert photos.portraits(world.db) == {child: first["uid"]} and photos.file(world.library, first).is_file()


@pytest.mark.parametrize("data", [b"just words", b"\xff\xd8\xff damaged"])
def test_only_pictures_are_taken(world: World, data: bytes) -> None:
    child, *_ = family(world)
    with world.db.change("you", "edit", "Photo") as c, pytest.raises(ArtifactError):
        photos.add(world.library, c, child, data)


def test_photos_are_backed_up_and_restored(world: World) -> None:
    child, *_ = family(world)
    with world.db.change("you", "edit", "Photo") as c:
        photos.add(world.library, c, child, picture())
    backups = Backups(world.db, world.library)
    backups.run("daily")
    path = photos.file(world.library, world.db.one("SELECT * FROM photo"))
    path.unlink()
    assert backups.restore_missing() == 1 and path.is_file()


def test_the_report_numbers_ancestors_and_sources(world: World) -> None:
    child, father, mother = family(world)
    with world.db.change("you", "edit", "Facts") as c:
        for who in (child, father):
            c.insert("fact", person_id=who, type="residence", date="1910", place="Harlow", source="1910 census",
                     note="Rented", status="confirmed")
        c.insert("fact", person_id=child, type="occupation", value="Cooper", source="Guess", status="provisional")
        c.update("couple", world.db.value("SELECT id FROM couple"), date="1895", source="Penfold register")
    made = report.build(world.db, child)
    assert [[p["number"] for p in row] for row in made["generations"]] == [[1], [2, 3]]
    oren, (amos, _) = made["generations"][0][0], made["generations"][1]
    assert [f["type"] for f in oren["facts"]] == ["birth", "residence", "death"]  # nothing that is only suggested
    assert oren["facts"][1]["source"] == amos["facts"][1]["source"] == 1 and oren["facts"][1]["note"] == "Rented"
    assert amos["marriages"][0]["name"] == "Lettie Quimby" and amos["children"] == ["Oren Tallis"]
    assert [s["title"] for s in made["sources"]] == ["1910 census", "Penfold register"]
    assert len(report.build(world.db, child, generations=1)["generations"]) == 2
    assert mother


def test_the_living_are_left_out_unless_asked_for(world: World) -> None:
    child, father, _ = family(world)
    avery = world.person("Avery", "Tallis", "", "1990", "Harlow, Ohio")
    world.parent(avery, child, "father")
    assert "Avery" not in str(report.build(world.db, avery)) and "1990" not in str(report.build(world.db, avery))
    assert report.build(world.db, child)["generations"][0][0]["children"] == ["Living"]
    assert report.build(world.db, avery, living=True)["name"] == "Avery Tallis"
    assert father


def test_photos_and_report_on_the_pages(app: TestClient, tmp_path: Path) -> None:  # noqa: F811
    amos = person(app, "Amos", birth_date="1870", death_date="1931")
    sent = app.post(f"/api/person/{amos}/photos", files=[("files", ("a.jpg", picture())),
                                                        ("files", ("b.jpg", picture("blue")))])
    assert sent.json() == {"added": 2}
    shown = app.get(f"/api/person/{amos}").json()
    second = shown["photos"][1]["uid"]
    assert app.post(f"/api/photo/{second}/portrait").status_code == 200
    page = app.get(f"/api/tree/{shown['trees'][0]['id']}/report").json()
    assert page["generations"][0][0]["photo"] == second and page["name"] == "Amos Reed"
    assert app.delete(f"/api/photo/{second}").status_code == 200
    assert app.get(f"/api/photo/{second}").status_code == 404
    assert app.post(f"/api/person/{amos}/photos", files=[("files", ("a.txt", b"words"))]).status_code == 422

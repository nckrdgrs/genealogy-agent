"""What a family file from another program says, down to notes, pictures and more than one set of parents."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from conftest import World
from numbers_client import TestClient
from PIL import Image

from genealogy_agent import gedcom
from genealogy_agent.app import create_app

FILE = """0 HEAD
1 GEDC
2 VERS 5.5.1
0 @S1@ SOUR
1 TITL Penfold register
0 @N1@ NOTE Married in the rain.
0 @O1@ OBJE
1 FILE C:\\photos\\Oren.PNG
1 TITL Oren in 1920
0 @I1@ INDI
1 NAME Oren /Tallis/
2 SOUR @S1@
1 SEX M
1 BIRT
2 DATE 14 FEB 1902
2 PLAC Harlow, Ohio
2 NOTE One of twins
2 SOUR @S1@
3 PAGE 12
1 DEAT Y
2 CAUS Fever
1 RESI
2 DATE 1930
2 ADDR 12 Mill Street
3 CITY Harlow
1 GRAD
2 DATE 1920
1 EVEN Second prize
2 TYPE County fair
1 SSN 000-00-0000
1 OBJE @O1@
1 OBJE
2 FILE lost.jpg
1 ASSO @I5@
2 RELA cousin
1 FAMC @F2@
2 PEDI adopted
1 FAMC @F1@
0 @I2@ INDI
1 NAME Amos /Tallis/
1 SEX M
0 @I3@ INDI
1 NAME Lettie /Quimby/
1 SEX F
0 @I4@ INDI
1 NAME Hugh /Marsh/
1 SEX M
0 @I5@ INDI
1 NAME Ira /Marsh/
1 SEX M
0 @F2@ FAM
1 HUSB @I4@
1 CHIL @I1@
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I3@
1 CHIL @I1@
1 MARR
2 DATE 12 JUN 1895
2 PLAC Harlow, Ohio
2 SOUR @S1@
3 PAGE 4
2 NOTE @N1@
1 ENGA
2 DATE 1894
0 TRLR
"""


def load(world: World, text: str) -> dict[str, Any]:
    with world.db.change("you", "tree", "Import") as c:
        return gedcom.import_file(world.db, c, text.encode())


def told(world: World) -> dict[str, tuple[str, ...]]:
    return {f["type"]: tuple(f[k] for k in ("date", "place", "value", "note", "source"))
            for f in world.db.all("SELECT * FROM fact ORDER BY id DESC")}


def test_nothing_is_dropped_without_a_word(world: World) -> None:
    result = load(world, FILE)
    facts = told(world)
    assert facts["birth"] == ("14 FEB 1902", "Harlow, Ohio", "", "One of twins", "Penfold register, 12")
    assert facts["death"][2] == "Fever" and facts["residence"][2] == "12 Mill Street, Harlow"
    others = {f["value"] for f in world.db.all("SELECT value FROM fact WHERE type = 'other'")}
    assert others == {"Graduation", "County fair: Second prize"}
    [couple] = world.db.all("SELECT * FROM couple")
    assert (couple["source"], couple["note"]) == ("Penfold register, 4", "Married in the rain.")
    assert "Penfold register" in world.db.value("SELECT notes FROM person WHERE given = 'Oren'")
    assert world.db.value("SELECT type FROM kin") == "cousin_of"
    warned = " ".join(result["warnings"])
    assert "SSN: 1" in warned and "ENGA of a couple: 1" in warned and "kept beside" in warned
    assert [(m.path, m.title) for m in result["media"]] == [("C:\\photos\\Oren.PNG", "Oren in 1920"), ("lost.jpg", "")]


def test_the_parents_by_birth_are_researched_and_the_others_kept(world: World) -> None:
    load(world, FILE)
    name = "SELECT p.given, k.role, k.kind FROM {} k JOIN person p ON p.id = k.parent_id ORDER BY k.id"
    assert [tuple(r) for r in world.db.all(name.format("parent_link"))] == [
        ("Amos", "father", ""), ("Lettie", "mother", "")]
    assert [tuple(r) for r in world.db.all(name.format("other_parent"))] == [("Hugh", "father", "adoptive")]


def test_only_a_step_mother_is_set_apart(world: World) -> None:
    load(world, FILE.replace("0 @F2@ FAM\n1 HUSB @I4@\n1 CHIL @I1@\n", "").replace(
        "1 CHIL @I1@\n1 MARR", "1 CHIL @I1@\n2 _FREL Natural\n2 _MREL Step\n1 MARR"))
    assert world.db.value("SELECT role FROM parent_link") == "father"
    assert tuple(world.db.one("SELECT role, kind FROM other_parent")) == ("mother", "step")


def test_all_of_it_survives_an_export_and_a_new_import(world: World, tmp_path: Path) -> None:
    load(world, FILE)
    with world.db.change("you", "edit", "Swap") as c:  # the line that is researched is remembered, birth or not
        from genealogy_agent import families
        families.follow(world.db, c, world.db.value("SELECT id FROM other_parent"))
    new = World(tmp_path / "new")
    load(new, gedcom.export(world.db, living=True))
    assert told(new) == told(world)
    for table in ("parent_link", "other_parent", "kin"):
        columns = "type" if table == "kin" else "role || kind"
        assert [r[0] for r in new.db.all(f"SELECT {columns} FROM {table} ORDER BY 1")] == [
            r[0] for r in world.db.all(f"SELECT {columns} FROM {table} ORDER BY 1")], table
    rows = [w.db.need("SELECT date, place, source, note FROM couple") for w in (world, new)]
    assert tuple(rows[0]) == tuple(rows[1])


def picture(color: str = "red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 90), color).save(out, "PNG")
    return out.getvalue()


def packed(**files: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            archive.writestr(name.replace("__", "/").replace("_", "."), data)
    return out.getvalue()


@pytest.fixture
def app(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False,
                                   hosts=["testserver"]), headers={"X-Genealogy": "1"})
    assert client.post("/api/setup", json={"password": "long enough"}).status_code == 200
    return client


def test_pictures_come_along_in_a_zip(app: TestClient) -> None:
    data = packed(tree_ged=FILE.encode(), media__oren_png=picture())
    made = app.post("/api/trees/import", files={"file": ("tallis.zip", data)})
    assert made.status_code == 200, made.text
    assert made.json()["photos"] == 1 and any("1 picture or paper" in w for w in made.json()["warnings"])
    oren = app.get(f"/api/person/{made.json()['first'][0]['id']}").json()
    assert [(p["title"], p["portrait"]) for p in oren["photos"]] == [("Oren in 1920", 1)]
    for size in ("", "?small=true"):
        shown = app.get(f"/api/photo/{oren['photos'][0]['uid']}{size}")
        assert shown.headers["content-type"] == "image/jpeg" and shown.content[:2] == b"\xff\xd8"


@pytest.mark.parametrize(("data", "why"), [
    (packed(notes_txt=b"x"), "no family file"), (packed(a_ged=b"0 HEAD", b_ged=b"0 HEAD"), "one family file"),
    (b"PK\x03\x04 not really", "damaged")])
def test_a_zip_that_cannot_be_used_says_why(app: TestClient, data: bytes, why: str) -> None:
    answer = app.post("/api/trees/import", files={"file": ("x.zip", data)})
    assert answer.status_code == 422 and why in answer.json()["detail"]


def test_a_plain_file_says_which_pictures_are_missing(app: TestClient) -> None:
    made = app.post("/api/trees/import", files={"file": ("tallis.ged", FILE.encode())}).json()
    assert made["photos"] == 0 and any("2 pictures or papers" in w and "zip" in w for w in made["warnings"])

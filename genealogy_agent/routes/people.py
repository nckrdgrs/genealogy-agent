"""People: their facts, marriages, names and relatives."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from .. import conflicts, deductions, families, marital, merging, photos, proposals, relatives, stated, tree
from ..addresses import PersonPath, PhotoPath
from ..artifacts import MAX_BYTES
from ..dates import years
from ..forms import (
    FactEdit,
    FactIn,
    MarriageEdit,
    MarriageIn,
    MergeIn,
    NameIn,
    OtherParentIn,
    ParentIn,
    ParentKind,
    PersonEdit,
    RelativeIn,
)
from ..names import full, same_name
from . import Context

FACT_TYPES = ("birth", "baptism", "death", "burial", "residence", "occupation", "immigration", "naturalization",
              "military", "divorce", "probate", "education", "religion", "other")


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, review, s = ctx.db, ctx.review, ctx.s
    add_person, check_date, life, person_name = ctx.add_person, ctx.check_date, ctx.life, ctx.person_name
    public_id, recheck, row, told = ctx.public_id, ctx.recheck, ctx.row, ctx.told

    @router.post("/api/people")
    def add_relative(body: RelativeIn) -> dict[str, Any]:
        """Add someone from the tree itself, with what they are to people already in it."""
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "edit", "") as c:
            pid: int = add_person(c, body.person) if body.person else body.person_id  # type: ignore[assignment]
            relatives.relate(db, c, pid, [(r.type, r.person_id) for r in body.relations])
            to = person_name(body.relations[0].person_id)
            c.conn.execute("UPDATE event SET message = ?, person_id = ? WHERE id = ?",
                           (f"Added {person_name(pid)}, a relative of {to}" if body.person else
                            f"Tied {person_name(pid)} to {to}", pid, c.event_id))
        for x in {pid, *(r.person_id for r in body.relations)}:
            recheck(x)
        return {"person_id": pid, "personId": public_id(pid), "name": person_name(pid)}

    @router.get("/api/people")
    def people(q: str = "", limit: int = Query(100, le=500)) -> dict[str, Any]:
        like = "%" + "%".join(q.split()) + "%"
        rows = db.all("SELECT * FROM person WHERE given || ' ' || surname LIKE ? OR surname || ' ' || given LIKE ? "
                      "ORDER BY surname, given LIMIT ?", like, like, limit)
        belongs: dict[int, list[str]] = {}
        for t in db.all("SELECT name, root_id FROM tree ORDER BY name"):
            for i in tree.members(db, t["root_id"]):
                belongs.setdefault(i, []).append(t["name"])
        return {"people": [{"id": p["id"], "personId": p["uid"], "name": full(p["given"], p["surname"]),
                            "status": p["status"], "life": life(p["id"]), "trees": belongs.get(p["id"], []),
                            "artifacts": db.value("SELECT count(DISTINCT artifact_id) FROM artifact_person "
                                                  "WHERE person_id = ?", p["id"])} for p in rows],
                "total": db.value("SELECT count(*) FROM person")}

    @router.get("/api/people/alike")
    def alike(given: str = "", surname: str = "", birth_date: str = "") -> list[dict[str, Any]]:
        """People already here who may be the one being typed in."""
        born = years(birth_date)[0]
        result = []
        for p in db.all("SELECT id, given, surname FROM person WHERE given != '' AND surname != ''"):
            if given.strip() and surname.strip() and same_name((given, surname), (p["given"], p["surname"])):
                theirs = tree.known(db, p["id"]).birth_year
                if not born or not theirs or abs(born - theirs) <= 3:
                    result.append({"id": p["id"], "name": full(p["given"], p["surname"]), "life": life(p["id"])})
        return result[:10]

    def life_told(pid: int, facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What can be said of someone's life in general: each subject with its choices, and what the tree has on it."""
        used = [f for f in facts if not f["set_aside"]]
        couples = db.all("SELECT CASE WHEN a_id = ?1 THEN b_id ELSE a_id END AS o, date, place FROM couple "
                         "WHERE a_id = ?1 OR b_id = ?1", pid)
        have = {
            "marriage": [person_name(k["o"]) for k in couples],
            "children": [person_name(r[0]) for r in db.all(
                "SELECT child_id FROM parent_link WHERE parent_id = ?", pid)],
            "siblings": [person_name(r["person_id"]) for r in relatives.relatives(db, pid)
                         if r["type"] in ("sibling_of", "half_sibling_of", "shares_parent")]}

        def told(kinds: set[str] | tuple[str, ...]) -> list[str]:
            return [", ".join(v for v in (f["date"], f["value"], f["place"]) if v) or f["type"] for f in used
                    if f["type"] in kinds]

        def short(found: list[str]) -> str:
            return "; ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")

        def against(c: stated.Choice, topic: str) -> str:
            """What the tree has that this would contradict."""
            found = told(c.denies)
            if c.type == "partner, never married":
                found += [person_name(k["o"]) for k in couples if k["date"] or k["place"]]
            elif c.type in stated.NONE.get(topic, ()):
                found += have[topic]
            return short(found)

        return [{"id": t.id, "label": t.label, "after_death": t.after_death,
                 "have": short(have[t.id] if t.id in have else told({"immigration", "naturalization"} if
                                                                    t.id == "immigration" else {t.id})),
                 "held": next((f["type"] for f in used if stated.TOPIC.get(f["type"]) is t), ""),
                 "choices": [{"type": c.type, "label": c.label, "text": c.text, "effect": c.effect,
                              "against": against(c, t.id)} for c in t.choices]} for t in stated.TOPICS]

    @router.get("/api/person/{pid}")
    def person(pid: PersonPath) -> dict[str, Any]:
        p = row("SELECT * FROM person WHERE id = ?", pid)
        facts = [dict(f) for f in db.all(
            "SELECT f.*, r.artifact_id, rp.quote FROM fact f LEFT JOIN record_person rp ON rp.id = f.record_person_id "
            "LEFT JOIN reading r ON r.id = rp.reading_id WHERE f.person_id = ? ORDER BY f.id", pid)]
        check = s.settings.get().check_known
        links = [{**dict(k), "settled": tree.is_settled(k, check), "origin": tree.origin(db, k),
                  "word": families.word(k["kind"], k["role"]),
                  "name": person_name(k["parent_id"]), "personId": public_id(k["parent_id"]),
                  "life": life(k["parent_id"])}
                 for k in db.all("SELECT * FROM parent_link WHERE child_id = ? ORDER BY role", pid)]
        research = db.one("SELECT * FROM research WHERE person_id = ?", pid)
        return {**dict(p), "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
                "facts": facts, "estimates": told(review.estimates().get(pid, [])),
                "artifacts": [dict(a) for a in db.all(
                    "SELECT a.id, a.asset_id, a.title, a.source, a.mime, a.kind, group_concat(x.role) AS roles "
                    "FROM artifact_person x JOIN artifact a ON a.id = x.artifact_id WHERE x.person_id = ? "
                    "GROUP BY a.id ORDER BY a.id", pid)],
                "trees": [{"id": t["id"], "treeId": t["uid"], "name": t["name"], "active": t["active"]}
                          for t in db.all("SELECT * FROM tree ORDER BY name") if pid in tree.members(db, t["root_id"])],
                "photos": [dict(x) for x in db.all(
                    "SELECT uid, title, portrait FROM photo WHERE person_id = ? ORDER BY portrait DESC, id", pid)],
                "other_parents": [{**dict(k), "word": families.word(k["kind"], k["role"]),
                                   "name": person_name(k["parent_id"]), "personId": public_id(k["parent_id"]),
                                   "life": life(k["parent_id"])} for k in families.others(db, pid)],
                "other_children": [{"word": families.word(k["kind"], k["role"]), "name": person_name(k["child_id"]),
                                    "personId": public_id(k["child_id"]), "life": life(k["child_id"])}
                                   for k in db.all("SELECT * FROM other_parent WHERE parent_id = ? ORDER BY id", pid)],
                "names": [dict(n) for n in db.all("SELECT * FROM person_name WHERE person_id = ?", pid)],
                "parents": links, "is_root": db.one("SELECT 1 FROM tree WHERE root_id = ?", pid) is not None,
                "maybe_living": tree.maybe_living(db, pid),
                "off_limits": tree.off_limits(db, pid),
                "stated": life_told(pid, facts),
                "marital": [{"status": x.status, "year": str(x.last), "title": x.title, "artifact_id": x.artifact_id}
                            for x in marital.found(db).get(pid, [])],
                "conflicts": [{"title": x.title, "key": x.key if x.pick else "", "case": x.case}
                              for x in review.conflicts("all") if pid in x.people],
                "relatives": [{**x, "name": person_name(x["person_id"]), "personId": public_id(x["person_id"]),
                               "life": life(x["person_id"])}
                              for x in [*relatives.relatives(db, pid), *deductions.accepted(db, pid)]],
                "children": [{"id": r["child_id"], "personId": public_id(r["child_id"]),
                              "name": person_name(r["child_id"]), "life": life(r["child_id"]),
                              "with": [k["parent_id"] for k in tree.parents(db, r["child_id"]).values()
                                       if k["parent_id"] != pid]} for r in db.all(
                    "SELECT child_id FROM parent_link WHERE parent_id = ?", pid)],
                "spouses": [{"id": r["o"], "personId": public_id(r["o"]), "name": person_name(r["o"]),
                             "life": life(r["o"]), "couple": r["id"], "date": r["date"], "place": r["place"],
                             "source": r["source"], "note": r["note"]}
                            for r in db.all("SELECT id, date, place, source, note, CASE WHEN a_id = ?1 THEN b_id ELSE "
                                            "a_id END AS o FROM couple WHERE a_id = ?1 OR b_id = ?1", pid)],
                "research": dict(research) if research else None,
                "claims": len(proposals.open_claims(db, pid, check))}

    @router.delete("/api/person/{pid}")
    def delete_person(pid: PersonPath) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if t := db.one("SELECT name FROM tree WHERE root_id = ?", pid):
            raise HTTPException(422, f"They are the starting person of “{t['name']}”. Change that first.")
        if db.one("SELECT 1 FROM parent_link WHERE parent_id = ? AND status = 'provisional'", pid):
            raise HTTPException(422, "They are here because a record suggests them as a parent. "
                                     "Reject that on their child’s question instead.")
        with db.change("you", "edit", f"Deleted {person_name(pid)}") as c:
            c.delete_person(pid)
        return {"ok": True}

    @router.patch("/api/person/{pid}")
    def edit_person(pid: PersonPath, body: PersonEdit) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        changes = {k: v.strip() if isinstance(v, str) else int(v)
                   for k, v in body.model_dump(exclude_none=True, exclude={"stated"}).items()}
        chosen = [stated.TOPIC[k].id for k, on in body.stated.items() if on and k in stated.TOPIC]
        if set(body.stated) - set(stated.KINDS) or len(chosen) != len(set(chosen)):
            raise HTTPException(422, "Choose one from the list.")
        held = {f["type"]: f["id"] for f in db.all(
            "SELECT id, type FROM fact WHERE person_id = ? AND set_aside = 0", pid) if f["type"] in stated.KINDS}
        # A choice takes the place of the one before it on the same subject.
        say = {k: False for k in held if stated.TOPIC[k].id in chosen} | body.stated
        said = {kind: on for kind, on in say.items() if on != (kind in held)}
        vital: dict[str, dict[str, Any]] = {
            kind: {k: changes.pop(f"{kind}_{k}") for k in ("date", "place") if f"{kind}_{k}" in changes}
            for kind in ("birth", "death")}
        if changes or said or any(vital.values()):
            message = f"Edited {person_name(pid)}"
            if said and not changes and not any(vital.values()):
                message = f"{person_name(pid)}: " + "; ".join(
                    f"{'entered' if on else 'took back'} “{stated.spoken(kind)}”" for kind, on in said.items())
            if set(changes) == {"research_living"}:
                message = (f"Allowed research on {person_name(pid)}, who is not known to have died"
                           if body.research_living else f"Stopped research on {person_name(pid)}, who may be living")
            with db.change("you", "edit", message, person_id=pid) as c:
                for kind, given in vital.items():
                    if given:
                        set_vital(c, pid, kind, given)
                for kind, on in said.items():
                    if on:
                        c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you")
                    else:
                        c.delete("fact", held[kind])
                if any(vital["death"].values()):
                    changes["living"] = "no"
                if changes:
                    c.update("person", pid, **changes)
            recheck(pid)
        return {"ok": True}

    def set_vital(c: Any, pid: int, kind: str, given: dict[str, str]) -> None:
        """Set the birth or death shown for someone."""
        check_date(given.get("date", ""))
        old = db.one("SELECT * FROM fact WHERE person_id = ? AND type = ? AND set_aside = 0 ORDER BY "
                     "CASE status WHEN 'confirmed' THEN 0 WHEN 'imported' THEN 1 ELSE 2 END, id", pid, kind)
        if old is None:
            if any(given.values()):
                c.insert("fact", person_id=pid, type=kind, status="confirmed", source="Entered by you", **given)
            return
        if all(old[k] == v for k, v in given.items()):
            return
        change_fact(c, old, {**given, "source": "Entered by you"})

    def change_fact(c: Any, old: Any, new: dict[str, str]) -> int:
        """Change a fact. One taken from a record is evidence, so it is set aside and yours is entered beside it."""
        if old["status"] == "provisional":
            raise HTTPException(422, f"The {old['type']} is only suggested, by {old['source'] or 'a record'}. Approve "
                                     "or reject the suggestion first.")
        told = {k: new.get(k, old[k]) for k in ("date", "place", "value")}
        given = any(told.values())
        note = new.get("note", old["note"])
        if old["record_person_id"] or old["proposal_id"]:
            if told == {k: old[k] for k in told}:
                if note != old["note"]:
                    c.update("fact", old["id"], note=note)
                return old["id"]
            c.update("fact", old["id"], set_aside=1)
            source = new.get("source", "")
            return c.insert("fact", person_id=old["person_id"], type=old["type"], status="confirmed", **told, note=note,
                            source=source if source and source != old["source"] else "Entered by you") if given else 0
        if not given:
            c.delete("fact", old["id"])
            return 0
        c.update("fact", old["id"], status="confirmed", **new)
        return old["id"]

    @router.post("/api/person/{pid}/facts")
    def add_fact(pid: PersonPath, body: FactIn) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.type not in FACT_TYPES:
            raise HTTPException(422, "Choose a kind of fact from the list.")
        given = {k: v.strip() for k, v in body.model_dump().items()}
        if not (given["date"] or given["place"] or given["value"]):
            raise HTTPException(422, "Give a date, a place or a detail.")
        check_date(given["date"])
        with db.change("you", "edit", f"Added a fact for {person_name(pid)}: {body.type}", person_id=pid) as c:
            fact = c.insert("fact", person_id=pid, status="confirmed",
                            **{**given, "source": given["source"] or "Entered by you"})
        recheck(pid)
        return {"id": fact}

    @router.delete("/api/fact/{fid}")
    def delete_fact(fid: int) -> dict[str, bool]:
        f = row("SELECT * FROM fact WHERE id = ?", fid)
        with db.change("you", "edit", f"Removed a fact from {person_name(f['person_id'])}: "
                                      f"{stated.spoken(f['type']).lower()}",
                       person_id=f["person_id"]) as c:
            c.delete("fact", fid)
        recheck(f["person_id"])
        return {"ok": True}

    @router.patch("/api/fact/{fid}")
    def edit_fact(fid: int, body: FactEdit) -> dict[str, bool]:
        """Correct a fact, set it aside, or go by it again."""
        f = row("SELECT * FROM fact WHERE id = ?", fid)
        new = {k: v.strip() for k, v in body.model_dump(exclude_none=True, exclude={"set_aside"}).items()}
        if new:
            if f["type"] in stated.KINDS:
                raise HTTPException(422, "There is nothing to change about this. Remove it if it is not so.")
            if not any({k: new.get(k, f[k]) for k in ("date", "place", "value")}.values()):
                raise HTTPException(422, "Give a date, a place or a detail. To take the fact away, choose Remove.")
            if new.get("date", f["date"]) != f["date"]:  # one from a file or a record may be in words
                check_date(new["date"])
            with db.change("you", "edit", f"Changed a fact of {person_name(f['person_id'])}: {f['type']}",
                           person_id=f["person_id"]) as c:
                change_fact(c, f, new)
            recheck(f["person_id"])
            return {"ok": True}
        if body.set_aside is not None and bool(f["set_aside"]) != body.set_aside:
            what = f"“{stated.spoken(f['type'])}” of {person_name(f['person_id'])} " \
                   f"from {f['source'] or 'an unnamed source'}"
            with db.change("you", "edit", f"{'Set aside' if body.set_aside else 'Went back to using'} {what}",
                           person_id=f["person_id"]) as c:
                c.update("fact", fid, set_aside=int(body.set_aside))
            recheck(f["person_id"])
        return {"ok": True}

    @router.post("/api/person/{pid}/marriage")
    def add_marriage(pid: PersonPath, body: MarriageIn) -> dict[str, int]:
        """Record a marriage, to someone in the tree or someone new."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if (body.person is None) == (body.person_id is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id == pid:
            raise HTTPException(422, "Choose someone else.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        date, place = body.date.strip(), body.place.strip()
        check_date(date)
        with db.change("you", "edit", "", person_id=pid) as c:
            other: int = add_person(c, body.person) if body.person else body.person_id  # type: ignore[assignment]
            relatives.relate(db, c, pid, [("spouse_of", other)])
            pair = db.need("SELECT * FROM couple WHERE (a_id = ?1 AND b_id = ?2) OR (a_id = ?2 AND b_id = ?1)", pid,
                           other)
            if date or place:
                c.update("couple", pair["id"], date=date, place=place)
            c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                           (f"Entered the marriage of {person_name(pid)} and {person_name(other)}", c.event_id))
        for x in (pid, other):
            recheck(x)
        return {"person_id": other}

    @router.patch("/api/couple/{kid}")
    def edit_marriage(kid: int, body: MarriageEdit) -> dict[str, bool]:
        k = row("SELECT * FROM couple WHERE id = ?", kid)
        if body.date.strip() != k["date"]:
            check_date(body.date.strip())
        with db.change("you", "edit", f"Changed the marriage of {person_name(k['a_id'])} and {person_name(k['b_id'])}",
                       person_id=k["a_id"]) as c:
            c.update("couple", kid, date=body.date.strip(), place=body.place.strip(),
                     **{k: v.strip() for k in ("source", "note") if (v := getattr(body, k)) is not None})
        for x in (k["a_id"], k["b_id"]):
            recheck(x)
        return {"ok": True}

    @router.delete("/api/couple/{kid}")
    def delete_marriage(kid: int) -> dict[str, bool]:
        k = row("SELECT * FROM couple WHERE id = ?", kid)
        with db.change("you", "edit", f"Removed the marriage of {person_name(k['a_id'])} and {person_name(k['b_id'])}",
                       person_id=k["a_id"]) as c:
            conflicts.part(db, c, k)
        for x in (k["a_id"], k["b_id"]):
            recheck(x)
        return {"ok": True}

    @router.post("/api/person/{pid}/names")
    def add_name(pid: PersonPath, body: NameIn) -> dict[str, int]:
        """Another name they went by. Searches and comparisons with records use it."""
        p = row("SELECT * FROM person WHERE id = ?", pid)
        given, surname = body.given.strip() or p["given"], body.surname.strip() or p["surname"]
        if (given, surname) == (p["given"], p["surname"]):
            raise HTTPException(422, "Give a name that differs from the one they have.")
        with db.change("you", "edit", f"Added another name of {person_name(pid)}: {full(given, surname)}",
                       person_id=pid) as c:
            made = c.insert("person_name", person_id=pid, given=given, surname=surname, kind=body.kind)
        recheck(pid)
        return {"id": made}

    @router.delete("/api/name/{nid}")
    def delete_name(nid: int) -> dict[str, bool]:
        n = row("SELECT * FROM person_name WHERE id = ?", nid)
        with db.change("you", "edit", f"Removed another name of {person_name(n['person_id'])}: "
                                      f"{full(n['given'], n['surname'])}", person_id=n["person_id"]) as c:
            c.delete("person_name", nid)
        recheck(n["person_id"])
        return {"ok": True}

    @router.post("/api/person/{pid}/parent")
    def add_parent(pid: PersonPath, body: ParentIn) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.role in tree.parents(db, pid):
            raise HTTPException(409, f"There is already a {body.role} here. Remove that link first.")
        body.sex = "M" if body.role == "father" else "F"
        with db.change("you", "edit", f"Added {full(body.given, body.surname)} as the {body.role} of "
                                      f"{person_name(pid)}", person_id=pid) as c:
            parent = add_person(c, body)
            tree.link_parent(db, c, pid, parent, body.role, status="confirmed")
            for p in db.all("SELECT id FROM proposal WHERE child_id = ? AND status = 'pending'", pid):
                proposals.refresh(db, c, p["id"])
        recheck(pid)
        return {"person_id": parent}

    @router.post("/api/person/{pid}/other-parent")
    def add_other_parent(pid: PersonPath, body: OtherParentIn) -> dict[str, int]:
        """Add an adoptive, foster, step or other parent beside the two whose line is researched."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if (body.person_id is None) == (body.person is None):
            raise HTTPException(422, "Choose someone already here, or add someone new.")
        if body.person_id is not None:
            row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "edit", "", person_id=pid) as c:
            if body.person:
                body.person.sex = "M" if body.role == "father" else "F"
            other: int = add_person(c, body.person) if body.person else body.person_id  # type: ignore[assignment]
            families.add(db, c, pid, other, body.role, body.kind)
            c.conn.execute("UPDATE event SET message = ? WHERE id = ?", (
                f"Added {person_name(other)} as the {families.word(body.kind, body.role)} of {person_name(pid)}",
                c.event_id))
        recheck(pid)
        return {"person_id": other}

    @router.post("/api/other-parent/{oid}/follow")
    def follow_parents(oid: int) -> dict[str, bool]:
        """Research the line of these parents instead."""
        k = row("SELECT * FROM other_parent WHERE id = ?", oid)
        with db.change("you", "edit", "", person_id=k["child_id"]) as c:
            chosen = families.follow(db, c, oid)
            names = " and ".join(person_name(x["parent_id"]) for x in chosen)
            c.conn.execute("UPDATE event SET message = ? WHERE id = ?",
                           (f"Research on {person_name(k['child_id'])} now follows the line of {names}", c.event_id))
        recheck(k["child_id"])
        return {"ok": True}

    @router.patch("/api/link/{lid}")
    def edit_link(lid: int, body: ParentKind) -> dict[str, bool]:
        """Say whether a parent is one by birth, by adoption or otherwise."""
        k = row("SELECT * FROM parent_link WHERE id = ?", lid)
        with db.change("you", "edit", f"Made {person_name(k['parent_id'])} the "
                                      f"{families.word(body.kind, k['role'])} of {person_name(k['child_id'])}",
                       person_id=k["child_id"]) as c:
            c.update("parent_link", lid, kind=body.kind)
        return {"ok": True}

    @router.delete("/api/other-parent/{oid}")
    def delete_other_parent(oid: int) -> dict[str, bool]:
        k = row("SELECT * FROM other_parent WHERE id = ?", oid)
        with db.change("you", "edit", f"Removed {person_name(k['parent_id'])} as the "
                                      f"{families.word(k['kind'], k['role'])} of {person_name(k['child_id'])}",
                       person_id=k["child_id"]) as c:
            c.delete("other_parent", oid)
        recheck(k["child_id"])
        return {"ok": True}

    # Two entries for one person -------------------------------------------------------------

    def entry(pid: int) -> dict[str, Any]:
        info = tree.known(db, pid)
        return {"id": pid, "personId": public_id(pid), "name": info.name or "No name", "life": life(pid),
                "places": info.places[:2], "facts": db.value("SELECT count(*) FROM fact WHERE person_id = ?", pid),
                "relatives": sorted({full(*n) for n in (*info.spouses, *info.children)} | {
                    person_name(k["parent_id"]) for k in tree.parents(db, pid).values()})[:6]}

    @router.get("/api/people/twins")
    def twins() -> list[dict[str, Any]]:
        """Entries that may be one person."""
        return [{"a": entry(a), "b": entry(b), "problem": merging.problem(db, a, b)} for a, b in merging.alike(db)[:50]]

    @router.post("/api/person/{pid}/merge")
    def merge(pid: PersonPath, body: MergeIn) -> dict[str, Any]:
        """Make one person of two. The one in the address stays."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        other = person_name(body.person_id)
        with db.change("you", "edit", f"Merged {other} into {person_name(pid)}", person_id=pid) as c:
            merging.merge(db, c, pid, body.person_id)
        recheck(pid)
        return {"personId": public_id(pid), "conflicts": sum(pid in x.people for x in review.conflicts("all"))}

    @router.post("/api/person/{pid}/apart")
    def two_people(pid: PersonPath, body: MergeIn) -> dict[str, bool]:
        row("SELECT 1 FROM person WHERE id = ?", body.person_id)
        with db.change("you", "conflict", f"Said that {person_name(pid)} and {person_name(body.person_id)} are two "
                                          "people", person_id=pid) as c:
            merging.tell_apart(db, c, pid, body.person_id)
        return {"ok": True}

    # Photos -----------------------------------------------------------------------------------

    @router.post("/api/person/{pid}/photos")
    def add_photos(pid: PersonPath, files: Annotated[list[UploadFile], File()]) -> dict[str, int]:
        row("SELECT 1 FROM person WHERE id = ?", pid)
        with db.change("you", "edit", f"Added a photo of {person_name(pid)}", person_id=pid) as c:
            added = sum(photos.add(s.library, c, pid, f.file.read(MAX_BYTES + 1)) for f in files[:20])
        return {"added": added}

    @router.get("/api/photo/{uid}")
    def photo(uid: PhotoPath, small: bool = False) -> FileResponse:
        path = photos.file(s.library, row("SELECT * FROM photo WHERE id = ?", uid), little=small)
        if not path.is_file():
            raise HTTPException(404, "This photo is missing from the library.")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @router.post("/api/photo/{uid}/portrait")
    def choose_portrait(uid: PhotoPath) -> dict[str, bool]:
        x = row("SELECT * FROM photo WHERE id = ?", uid)
        with db.change("you", "edit", f"Chose the portrait of {person_name(x['person_id'])}",
                       person_id=x["person_id"]) as c:
            photos.choose(db, c, x)
        return {"ok": True}

    @router.delete("/api/photo/{uid}")
    def delete_photo(uid: PhotoPath) -> dict[str, bool]:
        x = row("SELECT * FROM photo WHERE id = ?", uid)
        with db.change("you", "edit", f"Removed a photo of {person_name(x['person_id'])}",
                       person_id=x["person_id"]) as c:
            photos.remove(db, c, x)
        return {"ok": True}

    @router.delete("/api/link/{lid}")
    def delete_link(lid: int) -> dict[str, bool]:
        k = row("SELECT * FROM parent_link WHERE id = ?", lid)
        with db.change("you", "edit", f"Removed {person_name(k['parent_id'])} as the {k['role']} of "
                                      f"{person_name(k['child_id'])}", person_id=k["child_id"]) as c:
            proposals.remove_link(db, c, k)
        s.agent.wake()
        return {"ok": True}

    @router.delete("/api/kin/{kid}")
    def delete_kin(kid: int) -> dict[str, bool]:
        k = row("SELECT * FROM kin WHERE id = ?", kid)
        with db.change("you", "edit", f"Removed the relationship between {person_name(k['a_id'])} and "
                                      f"{person_name(k['b_id'])}", person_id=k["a_id"]) as c:
            c.delete("kin", kid)
        s.agent.wake()
        return {"ok": True}

    return router

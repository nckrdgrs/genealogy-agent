"""What waits for a decision: parents, other questions, conflicts and deductions."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import (
    advice,
    candidates,
    circle,
    conflicts,
    coverage,
    deductions,
    proposals,
    questions,
    relatives,
    reopen,
    strategy,
    tree,
    waiting,
)
from ..addresses import PersonPath
from ..forms import (
    Appeal,
    Approval,
    CasesOpen,
    DeductionIn,
    Denial,
    NamedIn,
    PersonIn,
    QuestionIn,
    RecordUse,
    RelationIn,
    SettleIn,
    WaitingIn,
)
from ..names import full
from . import Context


def routes(ctx: Context) -> APIRouter:
    router = APIRouter(dependencies=[Depends(ctx.login)])
    db, review, s = ctx.db, ctx.review, ctx.s
    add_named_person, check_date, decided, latest = ctx.add_named_person, ctx.check_date, ctx.decided, ctx.latest
    life, person_name, public_id, recheck = ctx.life, ctx.person_name, ctx.public_id, ctx.recheck
    row, told, tree_people = ctx.row, ctx.told, ctx.tree_people

    # Cases ------------------------------------------------------------------------------

    @router.get("/api/cases")
    def cases(trees: Literal["active", "all"] = "active") -> list[dict[str, Any]]:
        """One case for each person whose parents are, or were, in question."""
        here, doubted, check = tree_people(trees), set(reopen.waiting(db)), s.settings.get().check_known
        result = []
        for p in db.all("SELECT p.*, r.state, r.reason, r.worked_at FROM person p LEFT JOIN research r "
                        "ON r.person_id = p.id WHERE r.person_id NOT NULL OR EXISTS "
                        "(SELECT 1 FROM proposal x WHERE x.child_id = p.id AND x.status != 'withdrawn')"):
            if here is not None and p["id"] not in here:
                continue
            claims = db.all("SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' ORDER BY id", p["id"])
            still = [c for c in claims if c["status"] == "pending" and not proposals.moot(db, c, check)]
            shown = next((c for c in claims if c["status"] == "approved"), None) or next(iter(still), None)
            ruling = db.one("SELECT verdict FROM ruling WHERE proposal_id = ? ORDER BY id DESC LIMIT 1",
                            shown["id"]) if shown else None
            result.append({
                "person_id": p["id"], "name": full(p["given"], p["surname"]), "life": life(p["id"]),
                "state": p["state"] or "", "reason": p["reason"] or "", "worked_at": p["worked_at"] or "",
                "pending": len(still), "settled": not tree.sought(db, p["id"], check), "claims": len(claims),
                "claim": proposals.named(shown) if shown else "", "strength": shown["strength"] if shown else "",
                "decided": bool(shown and shown["status"] == "approved"), "doubted": p["id"] in doubted,
                "ruling": ruling["verdict"] if ruling else "",
                "on_appeal": any(proposals.open_appeal(db, c["id"]) for c in claims if c["status"] != "denied")})
        return sorted(result, key=lambda c: (not c["doubted"], not c["pending"], c["decided"], -c["person_id"]))

    @router.get("/api/case/{pid}")
    def case(pid: PersonPath) -> dict[str, Any]:
        p = row("SELECT * FROM person WHERE id = ?", pid)
        research = db.one("SELECT * FROM research WHERE person_id = ?", pid)

        def every(sql: str) -> list[dict[str, Any]]:
            return [dict(x) for x in db.all(sql, pid)]

        return {
            "person_id": pid, "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
            "sought": tree.sought(db, pid, s.settings.get().check_known), "parents": [
                {"role": k["role"], "name": person_name(k["parent_id"]), "personId": public_id(k["parent_id"]),
                 "status": k["status"], "origin": tree.origin(db, k)} for k in tree.parents(db, pid).values()],
            "research": dict(research) if research else None, "maybe_living": tree.maybe_living(db, pid),
                "off_limits": tree.off_limits(db, pid),
            "searches": every("SELECT source, description, results, outcome, searched_at FROM search WHERE "
                              "person_id = ? ORDER BY searched_at DESC LIMIT 100"),
            "leads": every("SELECT id, title, url, source, status, artifact_id FROM lead WHERE person_id = ? "
                           "ORDER BY id DESC LIMIT 100"),
            "requests": every("SELECT id, source, title, status FROM request WHERE person_id = ? ORDER BY id"),
            "coverage": coverage.shown(tree.known(db, pid), s.registry),
            "review": strategy.details(db, pid), "circle": circle.shown(db, tree.known(db, pid)),
            "candidates": candidates.shown(candidates.find(db, tree.known(db, pid, apart=True))),
            "examined": every("SELECT a.id, a.asset_id, a.title, c.outcome, c.detail FROM comparison c JOIN reading r "
                              "ON r.id = c.reading_id JOIN artifact a ON a.id = r.artifact_id WHERE c.person_id = ? "
                              "AND c.outcome != 'silent' ORDER BY a.id DESC LIMIT 200"),
            "claims": [{**compared(x["id"]), "doubt": reopen.standing(db, x["id"]),
                        "moot": proposals.moot(db, x, s.settings.get().check_known)} for x in db.all(
                "SELECT * FROM proposal WHERE child_id = ? AND status != 'withdrawn' "
                "ORDER BY status = 'denied', status = 'pending', id", pid)]}

    def compared(proposal_id: int) -> dict[str, Any]:
        """A claim, with the tree beside what its records say."""
        p = proposals.details(db, proposal_id)
        return {**p, "lines": waiting.claim_lines(db, p)}

    @router.get("/api/proposal/{pid}")
    def get_proposal(pid: int) -> dict[str, Any]:
        return {**compared(pid), "doubt": reopen.standing(db, pid)}

    @router.post("/api/proposal/{pid}/approve")
    def approve(pid: int, body: Approval) -> dict[str, Any]:
        before = latest()
        with db.tx():
            proposals.approve(db, proposals.about(db, pid, body.only), {} if body.only else body.corrections,
                              replace=body.replace)
        s.agent.tidy()
        s.agent.wake()
        return decided(before)

    @router.post("/api/proposal/{pid}/deny")
    def deny(pid: int, body: Denial) -> dict[str, Any]:
        before = latest()
        with db.tx():
            chosen = proposals.about(db, pid, body.only)
            if body.code == "reading":
                proposals.misread(db, chosen, body.reason)
            else:
                proposals.deny(db, chosen, body.reason, body.code)
        s.agent.wake()
        return decided(before)

    @router.post("/api/proposal/{pid}/later")
    def later(pid: int) -> dict[str, Any]:
        """Leave it undecided until another record speaks to it."""
        before = latest()
        proposals.put_off(db, pid)
        s.agent.wake()
        return decided(before)

    @router.post("/api/proposal/{pid}/keep")
    def keep(pid: int) -> dict[str, Any]:
        """Stand by parents you approved, although something new speaks against them."""
        before = latest()
        reopen.keep(db, pid)
        return decided(before)

    @router.post("/api/proposal/{pid}/reopen")
    def open_again(pid: int) -> dict[str, Any]:
        """Take back an approval that is in doubt, so that the case is heard and decided again."""
        before = latest()
        reopen.reopen(db, pid)
        s.agent.wake()
        return decided(before)

    @router.post("/api/proposal/{pid}/appeal")
    def file_appeal(pid: int, body: Appeal) -> dict[str, bool]:
        proposals.appeal(db, pid, body.grounds)
        s.agent.wake()
        return {"ok": True}

    @router.delete("/api/proposal/{pid}/appeal")
    def withdraw_appeal(pid: int) -> dict[str, bool]:
        proposals.withdraw_appeals(db, [row("SELECT * FROM proposal WHERE id = ?", pid)])
        return {"ok": True}

    def on_appeal(trees: str) -> list[Any]:
        here = tree_people(trees)
        return [p for p in proposals.appealed(db) if here is None or p["child_id"] in here]

    @router.get("/api/appeals")
    def appeals(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        """How many older rulings could be appealed together, and how many appeals are waiting."""
        check = s.settings.get().check_known
        return {"older": len(proposals.older(db, tree_people(trees), check)), "waiting": len(on_appeal(trees))}

    @router.post("/api/appeals")
    def appeal_older(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        filed = proposals.appeal_older(db, tree_people(trees), s.settings.get().check_known)
        s.agent.wake()
        return {"filed": filed}

    @router.delete("/api/appeals")
    def withdraw_appeals(trees: Literal["active", "all"] = "active") -> dict[str, int]:
        return {"withdrawn": proposals.withdraw_appeals(db, on_appeal(trees))}

    # Other questions ----------------------------------------------------------------------

    def all_questions(trees: str) -> dict[int, list[questions.Question]]:
        """Everyone who is asked about, with their questions."""
        asked = dict(s.agent.questions())
        for t in db.all("SELECT root_id FROM tree WHERE active = 0") if trees == "all" else []:
            for x in questions.people(db, s.settings.get().generations, t["root_id"]):
                if x not in asked:
                    asked[x] = questions.of(db, x)
        return asked

    @router.get("/api/questions")
    def get_questions(trees: Literal["active", "all"] = "active") -> list[dict[str, Any]]:
        """The cases about births, deaths, homes, brothers and sisters, and marriages, by person."""
        asked = all_questions(trees)
        return [{"person_id": x, "name": person_name(x), "life": life(x), "off_limits": tree.off_limits(db, x),
                 "questions": [{"kind": q.kind, "title": q.title, "status": q.status, "known": q.known,
                                "answers": [a.text for a in q.answers], "ruling": q.answers[0].verdict
                                if len(q.answers) == 1 else ""} for q in found]} for x, found in asked.items()]

    @router.get("/api/questions/{pid}")
    def person_questions(pid: PersonPath) -> dict[str, Any]:
        """Every question about one person. Outside their tree's direct line, nobody works on them until asked to."""
        p = row("SELECT * FROM person WHERE id = ?", pid)
        found, working = questions.of(db, pid), pid in s.agent.questions()
        named = relatives.alike(db, {a.id for q in found if q.kind not in questions.FACTS for a in q.answers})

        def told_of(q: questions.Question, a: questions.Answer) -> dict[str, Any]:
            first = a.findings[0]
            return {"id": a.id, "text": a.text, "strength": a.strength, "verdict": a.verdict, "differs": a.differs,
                    "relation": first.relation, "artifact_id": first.artifact_id, "alike": who(named.get(a.id, [])),
                    "person": None if q.kind in questions.FACTS else waiting.named_as(db, q, a),
                    "findings": [{k: getattr(f, k) for k in ("artifact_id", "title", "made", "text", "quote", "words",
                                                             "note", "stated", "supports", "against", "hearsay")}
                                 for f in a.findings]}

        return {"person_id": pid, "personId": p["uid"], "name": full(p["given"], p["surname"]), "life": life(pid),
                "off_limits": tree.off_limits(db, pid), "working": working,
                "chosen": bool(db.one("SELECT 1 FROM question WHERE person_id = ? AND kind = 'all'", pid)),
                "questions": [{
                    "kind": q.kind, "title": q.title, "status": q.status, "known": q.known, "claimed": q.claimed,
                    "answers": [told_of(q, a) for a in q.answers],
                    "ruling": {k: q.ruling[k] for k in ("justification", "judge", "created_at")} if q.ruling else None,
                    "why_not": "" if q.ruling else q.barred or s.agent.unheard.get((pid, q.kind), ""),
                    "looking": [{"title": w.title, "why": w.why, "years": "–".join(dict.fromkeys(
                        str(y) for y in (w.low, w.high) if y))} for w in q.looking],
                    "closed": {k: q.closed[k] for k in ("note", "created_at")} if q.closed else None} for q in found]}

    @router.post("/api/questions/{pid}")
    def open_cases(pid: PersonPath, body: CasesOpen) -> dict[str, bool]:
        """Research someone who is not a direct ancestor, or stop."""
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.open and pid not in (tree_people() or set()):
            raise HTTPException(422, "They are not in the active tree, so the agent cannot work on them.")
        questions.follow(db, pid, body.open)
        s.agent.wake()
        return {"ok": True}

    @router.post("/api/questions/{pid}/{kind}")
    def decide_question(pid: PersonPath, kind: str, body: QuestionIn) -> dict[str, Any]:
        before = latest()
        row("SELECT 1 FROM person WHERE id = ?", pid)
        if body.action == "close":
            questions.close(db, pid, kind, body.note)
        elif body.action == "reopen":
            questions.reopen(db, pid, kind)
        else:
            (questions.accept if body.action == "accept" else questions.reject)(db, pid, kind, body.answer)
        recheck(pid)
        return decided(before)

    # Everything that waits ----------------------------------------------------------------

    def waiting_items(page: str, trees: str = "active", about: str = "start") -> list[waiting.Item]:
        w = waiting.Waiting(db, review, check_known=s.settings.get().check_known)
        found: list[waiting.Item] = []
        if page in ("", "cases"):
            found += w.claims(tree_people(trees)) + w.answers(all_questions(trees))
        if page in ("", "conflicts"):
            # Among everything, parents in question are listed once, as the question.
            found += [x for x in w.conflicts(trees) if page or not x.more["href"]]
        if page in ("", "deductions"):
            found += w.deductions(about)
        if page == "leads":
            found += w.lookups(tree_people(trees))
        return found

    @router.get("/api/review")
    def get_waiting(page: Literal["", "cases", "conflicts", "deductions", "leads"] = "",
                    trees: Literal["active", "all"] = "active",
                    about: Literal["start", "everyone"] = "start") -> dict[str, Any]:
        """Each decision that waits for you, with a sentence on it and how sure the agent is."""
        found = [x.told for x in waiting_items(page, trees, about)]
        people = {x["id"]: x for x in who(sorted({i for x in found for i in (x["person_id"], *x.get("people", []))}))}
        sources = s.registry.connectors
        return {"items": [{**x, "person": people[x["person_id"]], "people": [people[i] for i in x.get("people", [])],
                           "source_name": sources[x["source"]].name if x.get("source") in sources else ""}
                          for x in found]}

    def carry_out(x: waiting.Item, accept: bool, reason: str) -> list[int]:
        """Approve or reject one of them. Returns whom to compare with the records again."""
        d = x.more
        if x.kind == "parents":
            if accept:
                proposals.approve(db, d["claim"], {})
            else:
                proposals.deny(db, d["claim"], reason)
            return []
        if x.kind == "answer":
            q = next(q for q in questions.of(db, x.person_id) if q.kind == d["question"])
            if not accept or q.kind in questions.FACTS:
                (questions.accept if accept else questions.reject)(db, x.person_id, q.kind, d["answer"])
                return [x.person_id]
            a = next((a for a in q.answers if a.id == d["answer"]), None)
            if a is None:
                raise proposals.DecisionError("This answer has changed or is already decided.")
            new = waiting.named_as(db, q, a)
            add_named_person(a.findings[0].artifact_id, a.id, NamedIn(
                person=PersonIn(**new, living="no" if new["death_date"] else "unknown"),
                relations=[RelationIn(type=a.findings[0].relation, person_id=x.person_id)]))
            return []
        if x.kind == "relationship":
            made = deductions.decide(db, d["a"], d["type"], d["b"], accept)
            return [made.a, made.b]
        raise proposals.DecisionError("Open this one to decide it.")

    @router.post("/api/review")
    def decide_waiting(body: WaitingIn) -> dict[str, Any]:
        """Decide from a list. Several at once only where the agent is sure and nothing disagrees."""
        if len(body.keys) > 1 and not body.accept:
            raise HTTPException(422, "Reject one at a time.")
        found = {x.key: x for page in body.pages for about in (("everyone", "start") if page == "deductions" else ("",))
                 for x in waiting_items(page, "all", about)}
        done, failed, again = [], [], set()
        # Those closest to the starting person first, because the others build on them.
        for k in sorted(dict.fromkeys(body.keys), key=lambda k: found[k].distance if k in found else waiting.FAR):
            x, before = found.get(k), latest()
            try:
                if x is None:
                    raise proposals.DecisionError("This has changed or is already decided.")
                if len(body.keys) > 1 and not x.quick:
                    raise proposals.DecisionError("This one needs a closer look.")
                again |= set(carry_out(x, body.accept, body.reason))
            except (proposals.DecisionError, HTTPException) as exc:
                failed.append({"key": k, "title": x.title if x else "",
                               "why": exc.detail if isinstance(exc, HTTPException) else str(exc)})
            else:
                done.append({"key": k, "undo": decided(before)["undo"]})
        with db.tx() as conn:
            for person_id in again:
                conn.execute("DELETE FROM comparison WHERE person_id = ?", (person_id,))
        s.agent.tidy()
        s.agent.wake()
        return {"done": done, "failed": failed}

    # Conflicts and deductions -------------------------------------------------------------

    def who(ids: list[int]) -> list[dict[str, Any]]:
        return [{"id": i, "personId": public_id(i), "name": person_name(i), "life": life(i)} for i in ids]

    def help_with(x: conflicts.Conflict) -> dict[str, Any]:
        """The judge's advice on a conflict, the other records that speak to it, and what is being looked for."""
        if x.kind not in advice.ADVISED:
            return {}
        given = advice.standing(db, x)
        why_not = s.agent.unadvised.get(x.key, "")
        looking = advice.wanted(db, x, no_judge=bool(why_not))
        return {"advised": True, "advice": dict(given) if given else None, "why_not": "" if given else why_not,
                "records": advice.witnesses(db, x),
                "looking": [{"person_id": i, "title": w.title, "why": w.why,
                             "years": "–".join(dict.fromkeys(str(y) for y in (w.low, w.high) if y)),
                             "held": tree.off_limits(db, i)} for i, found in looking.items() for w in found]}

    @router.post("/api/conflicts/{key}/record")
    def use_record(key: str, body: RecordUse) -> dict[str, Any]:
        """Settle a conflict by what another record says."""
        before = latest()
        for person_id in advice.use(db, key, body.reading_id, body.type):
            recheck(person_id)
        return decided(before)

    @router.delete("/api/conflicts/{key}/advice")
    def ask_judge_again(key: str) -> dict[str, bool]:
        advice.ask_again(db, key)
        s.agent.wake()
        return {"ok": True}

    @router.get("/api/estimates")
    def get_estimates() -> list[dict[str, Any]]:
        """Likely years for people in the active tree who have no date."""
        here = tree_people() or set()
        return [{**who([i])[0], "estimates": told(found)} for i, found in review.estimates().items() if i in here]

    @router.get("/api/conflicts")
    def get_conflicts(trees: Literal["active", "all"] = "active") -> dict[str, Any]:
        return {"conflicts": [{**vars(x), "people": who(x.people), **help_with(x)} for x in review.conflicts(trees)],
                "fine": [dict(r) for r in db.all("SELECT * FROM settled ORDER BY id DESC")]}

    @router.post("/api/conflicts/{key}")
    def settle_conflict(key: str, body: SettleIn) -> dict[str, Any]:
        before = latest()
        check_date(body.date.strip())
        for person_id in conflicts.settle(db, key, body.action, kind=body.kind, side_id=body.id,
                                          day=body.date.strip(), place=body.place.strip(), reason=body.reason):
            recheck(person_id)
        return decided(before)

    @router.delete("/api/conflicts/fine/{sid}")
    def reopen_conflict(sid: int) -> dict[str, bool]:
        conflicts.reopen(db, sid)
        return {"ok": True}

    @router.get("/api/deductions")
    def get_deductions(about: Literal["start", "everyone"] = "start",
                       limit: int = Query(50, ge=1, le=1000)) -> dict[str, Any]:
        """Conclusions waiting for you, about the starting person or about everyone in the active tree."""
        found, here = review.deductions(about), tree_people() or set()
        decided = [{**dict(d), "premises": json.loads(d["premises"]),
                    "fills": d["status"] == "accepted" and d["type"] in deductions.FILLS}
                   for d in db.all("SELECT * FROM deduction ORDER BY decided_at DESC, id DESC")
                   if {d["a_id"], d["b_id"]} & here]
        return {"start": person_name(tree.root_id(db)), "total": len(found), "decided": decided, "waiting": [
            {"a": x.a, "type": x.type, "b": x.b, "text": x.text, "premises": [p.text for p in x.premises],
             "fills": x.type in deductions.FILLS, "people": who([x.a, x.b])} for x in found[:limit]]}

    @router.post("/api/deductions")
    def decide_deduction(body: DeductionIn) -> dict[str, Any]:
        before = latest()
        made = deductions.decide(db, body.a, body.type, body.b, body.accept)
        for person_id in (made.a, made.b):
            recheck(person_id)
        return decided(before)

    @router.delete("/api/deductions/{did}")
    def take_back_deduction(did: int) -> dict[str, bool]:
        deductions.take_back(db, did)
        return {"ok": True}

    return router

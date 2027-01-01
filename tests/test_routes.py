"""Every address the app answers, so that moving a route cannot lose or change one."""

from __future__ import annotations

from pathlib import Path

from conftest import addresses

from genealogy_agent.app import create_app

ROUTES = """
/api/action/{aid}/exchange GET
/api/actions GET
/api/actions/choices GET
/api/address-kind GET
/api/agent POST
/api/agent/retry POST
/api/appeals DELETE
/api/appeals GET
/api/appeals POST
/api/artifact/{did} DELETE
/api/artifact/{did} GET
/api/artifact/{did}/detail/{detail} POST
/api/artifact/{did}/draft GET
/api/artifact/{did}/file GET
/api/artifact/{did}/files POST
/api/artifact/{did}/files/{uid} GET
/api/artifact/{did}/found POST
/api/artifact/{did}/ocr POST
/api/artifact/{did}/page/{number} GET
/api/artifact/{did}/page/{number}/marks GET
/api/artifact/{did}/people GET
/api/artifact/{did}/people/{rid} POST
/api/artifact/{did}/person POST
/api/artifact/{did}/person/{pid} DELETE
/api/artifact/{did}/private POST
/api/artifact/{did}/read POST
/api/artifact/{did}/reading/{rid} PUT
/api/artifact/{did}/thumbnail GET
/api/artifacts GET
/api/artifacts POST
/api/artifacts/address POST
/api/artifacts/census POST
/api/artifacts/link POST
/api/artifacts/older GET
/api/artifacts/older POST
/api/artifacts/pasted POST
/api/artifacts/printed POST
/api/artifacts/printed/save POST
/api/artifacts/typed POST
/api/ask GET
/api/ask/skip POST
/api/backup POST
/api/backup/{name} GET
/api/benchmark DELETE
/api/benchmark/{family} POST
/api/browser/retry POST
/api/browser/test POST
/api/case/{pid} GET
/api/cases GET
/api/conflicts GET
/api/conflicts/fine/{sid} DELETE
/api/conflicts/{key} POST
/api/conflicts/{key}/advice DELETE
/api/conflicts/{key}/record POST
/api/counts GET
/api/couple/{kid} DELETE
/api/couple/{kid} PATCH
/api/deductions GET
/api/deductions POST
/api/deductions/{did} DELETE
/api/endpoint/{eid}/judge-test GET
/api/endpoint/{eid}/judge-test POST
/api/endpoint/{eid}/model PUT
/api/endpoint/{eid}/models GET
/api/endpoint/{eid}/test POST
/api/estimates GET
/api/export GET
/api/fact/{fid} DELETE
/api/fact/{fid} PATCH
/api/home GET
/api/inbox GET
/api/inbox/recent GET
/api/kin/{kid} DELETE
/api/lead/{lid}/dismiss DELETE
/api/lead/{lid}/dismiss POST
/api/lead/{lid}/save POST
/api/leads GET
/api/leads/{pid} GET
/api/link/{lid} DELETE
/api/link/{lid} PATCH
/api/login POST
/api/logout POST
/api/logs GET
/api/logs/file GET
/api/name/{nid} DELETE
/api/ocr GET
/api/ocr POST
/api/ocr/{mid} DELETE
/api/other-parent/{oid} DELETE
/api/other-parent/{oid}/follow POST
/api/password POST
/api/people GET
/api/people POST
/api/people/alike GET
/api/people/twins GET
/api/person/{pid} DELETE
/api/person/{pid} GET
/api/person/{pid} PATCH
/api/person/{pid}/apart POST
/api/person/{pid}/elsewhere GET
/api/person/{pid}/facts POST
/api/person/{pid}/marriage POST
/api/person/{pid}/merge POST
/api/person/{pid}/names POST
/api/person/{pid}/other-parent POST
/api/person/{pid}/parent POST
/api/person/{pid}/photos POST
/api/photo/{uid} DELETE
/api/photo/{uid} GET
/api/photo/{uid}/portrait POST
/api/proposal/{pid} GET
/api/proposal/{pid}/appeal DELETE
/api/proposal/{pid}/appeal POST
/api/proposal/{pid}/approve POST
/api/proposal/{pid}/deny POST
/api/proposal/{pid}/keep POST
/api/proposal/{pid}/later POST
/api/proposal/{pid}/reopen POST
/api/questions GET
/api/questions/{pid} GET
/api/questions/{pid} POST
/api/questions/{pid}/{kind} POST
/api/queue GET
/api/request/{rid} GET
/api/request/{rid} POST
/api/results GET
/api/review GET
/api/review POST
/api/settings GET
/api/settings PUT
/api/setup POST
/api/sight GET
/api/source/{cid} POST
/api/source/{cid}/test POST
/api/sources GET
/api/sources/order POST
/api/sources/own POST
/api/sources/own/{cid} DELETE
/api/sources/setup GET
/api/sources/switch POST
/api/sources/tree GET
/api/state GET
/api/trail GET
/api/tree/{tid} DELETE
/api/tree/{tid} GET
/api/tree/{tid} PATCH
/api/tree/{tid}/report GET
/api/tree/{tid}/suggestions GET
/api/tree/{tid}/suggestions/{rid}/dismiss POST
/api/trees GET
/api/trees POST
/api/trees/import POST
/api/trees/sample POST
/api/underway GET
/api/undo/{eid} POST
/healthz GET
"""


def test_the_addresses_stay_the_same(tmp_path: Path) -> None:
    app = create_app(tmp_path / "data", tmp_path / "inbox", tmp_path / "key", run_agent=False)
    found = [" ".join(x) for x in addresses(app)]
    app.state.services.close()
    assert found == ROUTES.split("\n")[1:-1]

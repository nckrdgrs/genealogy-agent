"""Sprint 5a real source adapters (GEN-081/083/084/130/132/163).

All HTTP is recorded-shape mock transport — the suite never
touches the live network. No real family data: names are the
synthetic fixture family or long-dead public figures from the
adapter spike.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import httpx
import pytest

from genealogy_agent.config import AppConfig, ConfigError, load_config
from genealogy_agent.llm.client import FakeLLMClient
from genealogy_agent.logging_setup import _SecretRedactingFilter
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.adapters import (
    AdapterError,
    AdapterRateLimited,
    ClaimCandidate,
    MockAdapter,
    SearchQuery,
    SearchResult,
)
from genealogy_agent.research.cache import SearchCacheStore, call_with_backoff
from genealogy_agent.research.chronicling import (
    ChroniclingAmericaAdapter,
    us_state_from_place,
)
from genealogy_agent.research.http_adapter import AdapterHttpClient
from genealogy_agent.research.local_files import LocalFilesAdapter
from genealogy_agent.research.registry import build_adapters, provider_terms
from genealogy_agent.research.wikitree import (
    WikiTreeAdapter,
    normalise_wikitree_date,
    split_name,
)
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.schemas import (
    ClaimCreate,
    EvidenceCreate,
    FamilyCreate,
    PersonCreate,
    PersonFamilyCreate,
    SourceCreate,
)

# ---------------------------------------------------------------- helpers


def _transport(handler):
    return httpx.MockTransport(handler)


def _json_response(payload, status=200, headers=None):
    return httpx.Response(status, json=payload, headers=headers or {})


def _add_document(store, tmp_path, *, title, text, filename="doc.txt"):
    source = store.add_source(SourceCreate(title=title, type="transcription"))
    path = tmp_path / filename
    path.write_text(text, encoding="utf-8")
    evidence = store.add_evidence(
        source.id, path, EvidenceCreate(extracted_text=text)
    )
    return source, evidence


# --------------------------------------------------------------- GEN-081


def test_local_files_search_by_name_date_place(tree_store, tmp_path) -> None:
    source, evidence = _add_document(
        tree_store, tmp_path,
        title="Hawthorne family notes",
        text="Samuel Hawthorne was born in 1880 in Millbrook, Ohio.",
    )
    _add_document(
        tree_store, tmp_path,
        title="Unrelated notes",
        text="The weather in Cedar County was fine in 1901.",
        filename="other.txt",
    )
    adapter = LocalFilesAdapter(tree_store)
    results = adapter.search(
        SearchQuery(
            names=("Samuel Hawthorne",),
            date_range="1880",
            place="Millbrook, Ohio",
            event_type="birth",
        )
    )
    assert len(results) == 1
    result = results[0]
    assert result.evidence_id == evidence.id
    assert result.source_id == source.id
    assert result.source_type == "derivative"
    assert result.claim is not None
    assert result.claim.claim_type == "birth"
    assert result.claim.date_raw == "1880"
    assert "Samuel Hawthorne" in result.snippet


def test_local_files_no_name_match_no_result(tree_store, tmp_path) -> None:
    _add_document(
        tree_store, tmp_path, title="Notes",
        text="Someone else entirely, born 1880.",
    )
    adapter = LocalFilesAdapter(tree_store)
    assert adapter.search(SearchQuery(names=("Samuel Hawthorne",))) == []


def test_local_files_fetch_returns_transcription(tree_store, tmp_path) -> None:
    _, evidence = _add_document(
        tree_store, tmp_path, title="Notes",
        text="Samuel Hawthorne, born 1880.",
    )
    tree_store.add_transcription(
        evidence.id, text="Samuel Hawthorne, born 1880 in Millbrook.",
        normalised_text="Samuel Hawthorne, born 1880 in Millbrook.",
        method="manual",
    )
    fetched = LocalFilesAdapter(tree_store).fetch(evidence.id)
    assert "Millbrook" in fetched.transcription
    assert fetched.external_id == evidence.id
    with pytest.raises(AdapterError):
        LocalFilesAdapter(tree_store).fetch("no-such-id")


# --------------------------------------------------------------- GEN-163


def test_wikitree_partial_dates_and_name_split() -> None:
    assert normalise_wikitree_date("1853-11-00") == "1853-11"
    assert normalise_wikitree_date("1855-00-00") == "1855"
    assert normalise_wikitree_date("1835-11-30") == "1835-11-30"
    assert normalise_wikitree_date("0000-00-00") == ""
    assert split_name("Samuel Langhorne Clemens") == (
        "Samuel Langhorne", "Clemens",
    )


def test_wikitree_search_maps_query_and_labels_secondary() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return _json_response({
            "status": 0,
            "total": 229,
            "matches": [
                {"Id": 20082962},  # non-public: Id only, skipped
                {
                    "Id": 1, "Name": "Clemens-1", "FirstName": "Samuel",
                    "LastNameCurrent": "Clemens",
                    "BirthDate": "1835-11-30",
                    "BirthLocation": "Florida, Missouri, United States",
                    "DeathDate": "1910-04-21", "IsLiving": 0,
                },
                {
                    "Id": 2, "Name": "Clemens-99", "FirstName": "Samuel",
                    "LastNameCurrent": "Clemens", "IsLiving": 1,
                },
            ],
        })

    adapter = WikiTreeAdapter(transport=_transport(handler))
    results = adapter.search(
        SearchQuery(
            names=("Samuel Clemens",),
            date_range="1830–1840",
            place="Missouri",
            event_type="birth",
            father_name="John Marshall Clemens",
            mother_name="Jane Lampton",
        )
    )
    assert seen["action"] == "searchPerson"
    assert seen["appId"] == "genealogy-agent"
    assert seen["FirstName"] == "Samuel"
    assert seen["LastName"] == "Clemens"
    assert seen["BirthDate"] == "1835-01-01"
    assert seen["BirthLocation"] == "Missouri"
    assert seen["fatherLastName"] == "Clemens"
    assert seen["motherFirstName"] == "Jane"
    assert "isLiving" not in seen
    assert len(results) == 1  # Id-only and living matches skipped
    result = results[0]
    assert result.external_id == "Clemens-1"
    assert result.source_type == "authored"
    assert result.direct is False
    assert "secondary" in result.relevance_note
    assert result.claim is not None
    assert result.claim.date_raw == "1835-11-30"


def test_wikitree_fetch_ancestors_relatives() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        action = request.url.params.get("action")
        if action == "getRelatives":
            seen.update(dict(request.url.params))
        if action == "getProfile":
            return _json_response([{
                "status": 0,
                "profile": {
                    "Name": "Clemens-1", "BirthDate": "1835-11-30",
                    "BirthLocation": "Florida, Missouri",
                    "DeathDate": "1910-04-21", "IsLiving": 0,
                    "Bio": "Author.",
                },
            }])
        if action == "getAncestors":
            return _json_response([{
                "status": 0,
                "ancestors": [{
                    "Name": "Clemens-2", "FirstName": "John",
                    "LastNameCurrent": "Clemens",
                    "BirthDate": "1798-08-11", "IsLiving": 0,
                }],
            }])
        if action == "getRelatives":
            # Live shape (verified 2026-12-08, Clemens-1):
            # items[].person holds Parents/Children/Siblings/
            # Spouses as dicts keyed by numeric user-id strings;
            # spouse entries merge profile + marriage fields flat.
            return _json_response([{
                "status": 0,
                "items": [{
                    "person": {
                        "Name": "Clemens-1", "FirstName": "Samuel",
                        "LastNameCurrent": "Clemens", "IsLiving": 0,
                        "Parents": {
                            "101": {
                                "Name": "Clemens-2",
                                "FirstName": "John",
                                "LastNameCurrent": "Clemens",
                                "IsLiving": 0,
                            },
                            "102": {
                                "Name": "Lampton-1",
                                "FirstName": "Jane",
                                "LastNameCurrent": "Lampton",
                                "IsLiving": 0,
                            },
                        },
                        "Children": {
                            "201": {
                                "Name": "Clemens-3",
                                "FirstName": "Susy",
                                "LastNameCurrent": "Clemens",
                                "IsLiving": 0,
                            },
                        },
                        "Siblings": {
                            "301": {
                                "Name": "Clemens-4",
                                "FirstName": "Orion",
                                "LastNameCurrent": "Clemens",
                                "IsLiving": 0,
                            },
                        },
                        "Spouses": {
                            "401": {
                                "Name": "Langdon-1",
                                "FirstName": "Olivia",
                                "LastNameCurrent": "Langdon",
                                "IsLiving": 0,
                                "marriage_date": "1870-02-02",
                                "marriage_location": "Elmira, New York",
                                "marriage_end_date": "1904-06-05",
                                "do_not_display": 0,
                                "data_status": {},
                            },
                        },
                    },
                }],
            }])
        return _json_response({"status": 1}, status=400)

    adapter = WikiTreeAdapter(transport=_transport(handler))
    fetched = adapter.fetch("Clemens-1")
    assert "1835-11-30" in fetched.transcription
    assert "secondary" in fetched.repository
    assert [r.external_id for r in adapter.ancestors("Clemens-1")] == ["Clemens-2"]
    relatives = adapter.relatives("Clemens-1")
    # Plural keys= is the documented parameter (singular key=
    # returns empty items, live-verified 2026-12-08).
    assert seen["keys"] == "Clemens-1"
    assert "key" not in seen
    relative_ids = [r.external_id for r in relatives]
    # Parents, child, sibling, and spouse all surface; the
    # starting profile itself does not.
    assert set(relative_ids) == {
        "Clemens-2", "Lampton-1", "Clemens-3", "Clemens-4",
        "Langdon-1",
    }
    assert "Clemens-1" not in relative_ids


def test_wikitree_rate_limited_carries_retry_after() -> None:
    adapter = WikiTreeAdapter(
        transport=_transport(
            lambda request: httpx.Response(
                429, headers={"Retry-After": "30"}
            )
        )
    )
    with pytest.raises(AdapterRateLimited) as excinfo:
        adapter.search(SearchQuery(names=("Samuel Clemens",)))
    assert excinfo.value.retry_after_seconds == 30.0


# --------------------------------------------------------------- GEN-083


def test_chronicling_search_maps_query_and_labels_secondary() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return _json_response({
            "results": [{
                "id": "https://www.loc.gov/item/sn84024350/1900-01-05/ed-1/",
                "url": "https://www.loc.gov/item/sn84024350/1900-01-05/ed-1/",
                "title": "The Millbrook gazette. [volume]",
                "partof_title": ["The Millbrook gazette"],
                "date": "1900-01-05",
                "location_city": ["Millbrook"],
                "location_state": ["Ohio"],
                "description": ["Samuel Hawthorne visited Millbrook."],
            }],
            "pagination": {"total": 1},
        })

    adapter = ChroniclingAmericaAdapter(transport=_transport(handler))
    results = adapter.search(
        SearchQuery(
            names=("Samuel Hawthorne",),
            date_range="1895–1905",
            place="Millbrook, Ohio",
            event_type="residence",
        )
    )
    assert seen["fo"] == "json"
    # Without searchType=advanced loc.gov silently ignores the
    # phrase/date filters (live-verified 2026-12-08).
    assert seen["searchType"] == "advanced"
    assert seen["qs"] == "Samuel+Hawthorne"
    assert seen["ops"] == "PHRASE"
    assert seen["start_date"] == "1895-01-01"
    assert seen["end_date"] == "1905-12-31"
    assert seen["location_state"] == "ohio"
    assert len(results) == 1
    result = results[0]
    assert result.source_type == "derivative"
    assert result.direct is False
    assert "secondary/newspaper" in result.relevance_note
    assert result.claim is None  # a mention is not a claim
    assert result.place == "Millbrook, Ohio"


def test_chronicling_after_collection_end_never_queries() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _json_response({"results": []})

    adapter = ChroniclingAmericaAdapter(transport=_transport(handler))
    assert adapter.search(
        SearchQuery(names=("Samuel Hawthorne",), date_range="1980")
    ) == []
    assert calls["n"] == 0


def test_chronicling_outage_statuses_map_to_adapter_errors() -> None:
    for status in (403, 503):
        adapter = ChroniclingAmericaAdapter(
            transport=_transport(
                lambda request, s=status: httpx.Response(s, text="down")
            )
        )
        with pytest.raises(AdapterError) as excinfo:
            adapter.search(SearchQuery(names=("Samuel Hawthorne",)))
        assert excinfo.value.status == status


def test_us_state_from_place() -> None:
    assert us_state_from_place("Millbrook, Ohio") == "ohio"
    assert us_state_from_place("Millbrook, OH") == "ohio"
    assert us_state_from_place("Cedar County") == ""
    assert us_state_from_place("Charleston, West Virginia") == "west virginia"


# ------------------------------------------------------- HTTP discipline


def test_http_client_never_leaks_query_in_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    client = AdapterHttpClient("wikitree", transport=_transport(handler))
    with pytest.raises(AdapterError) as excinfo:
        client.get_json(
            "https://api.wikitree.com/api.php",
            {"LastName": "Secretname", "appId": "x"},
        )
    assert excinfo.value.status == 503
    assert "Secretname" not in str(excinfo.value)


def test_http_client_non_json_is_502() -> None:
    client = AdapterHttpClient(
        "public_archives",
        transport=_transport(
            lambda request: httpx.Response(200, text="<html>down</html>")
        ),
    )
    with pytest.raises(AdapterError) as excinfo:
        client.get_json("https://www.loc.gov/collections/chronicling-america/")
    assert excinfo.value.status == 502


def test_backoff_honours_retry_after_capped() -> None:
    slept: list[float] = []
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise AdapterRateLimited("wikitree", retry_after_seconds=30.0)
        return []

    assert call_with_backoff("wikitree", flaky, sleep=slept.append) == []
    assert slept == [30.0]


# --------------------------------------------------------------- GEN-084


def test_registry_builds_enabled_in_order(tree_store) -> None:
    config = AppConfig()
    adapters = build_adapters(
        config, tree_store,
        transport=_transport(lambda r: _json_response({})),
        environ={},
    )
    assert [a.name for a in adapters] == [
        "local_files", "wikitree", "public_archives",
    ]
    for adapter in adapters:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()


def test_registry_disabled_and_unimplemented_never_built(tree_store) -> None:
    config = AppConfig.model_validate({
        "sources": {
            "local_files": {"enabled": False},
            "wikitree": {"enabled": False},
            "public_archives": {"enabled": False},
            "familysearch": {"enabled": True},
            "future_provider": {"enabled": True},
            "mock": {"enabled": True},
        }
    })
    adapters = build_adapters(config, tree_store, environ={})
    assert [a.name for a in adapters] == ["mock"]


def test_registry_unknown_option_fails_fast(tree_store) -> None:
    config = AppConfig.model_validate({
        "sources": {"wikitree": {"enabled": True, "options": {"bogus": 1}}}
    })
    with pytest.raises(ValueError, match="bogus"):
        build_adapters(config, tree_store, environ={})


def test_registry_wikitree_app_id_env_override(tree_store) -> None:
    config = AppConfig.model_validate({
        "sources": {
            "local_files": {"enabled": False},
            "public_archives": {"enabled": False},
        }
    })
    adapters = build_adapters(
        config, tree_store,
        transport=_transport(lambda r: _json_response({})),
        environ={"GENEALOGY_WIKITREE_APP_ID": "owner-app"},
    )
    assert isinstance(adapters[0], WikiTreeAdapter)
    assert adapters[0].app_id == "owner-app"
    adapters[0].close()


def test_config_many_providers_and_credential_env(tmp_path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "sources:\n"
        "  wikitree: {enabled: false}\n"
        "  future_provider:\n"
        "    enabled: true\n"
        "    rate_limit_seconds: 5.0\n"
        "    credential_env: FUTURE_PROVIDER_API_KEY\n"
        "    options: {region: us}\n",
        encoding="utf-8",
    )
    config, _ = load_config(path)
    # Partial block merges over provider defaults.
    assert config.sources.get("wikitree").enabled is False
    assert config.sources.get("wikitree").rate_limit_seconds == 2.0
    future = config.sources.get("future_provider")
    assert future.enabled is True
    assert future.credential_env == "FUTURE_PROVIDER_API_KEY"
    # Known providers missing from the file keep defaults.
    assert config.sources.get("local_files").enabled is True

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "sources:\n  future_provider: {credential_env: 'sk-live-secret'}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="credential_env"):
        load_config(bad)


def test_provider_terms_checklist_covers_implemented() -> None:
    terms = provider_terms()
    for name in ("local_files", "wikitree", "public_archives"):
        assert terms[name]
    assert "appId" in terms["wikitree"]
    assert "20 requests/minute" in terms["public_archives"]


# --------------------------------------------------------------- GEN-132


def test_cache_ttl_reuses_recent_entry(tree_store) -> None:
    cache = SearchCacheStore(tree_store)
    cache.record(
        "Samuel Hawthorne", "wikitree",
        [SearchResult(title="Profile")], on_date="2026-12-01",
    )
    # Same-day only (ttl 0): a week later is a miss.
    assert cache.lookup(
        "Samuel Hawthorne", "wikitree", on_date="2026-12-08"
    ) is None
    # Week TTL: the entry from 7 days ago is reused.
    hit = cache.lookup(
        "Samuel Hawthorne", "wikitree", on_date="2026-12-08", ttl_days=7
    )
    assert hit is not None and hit[0]["title"] == "Profile"
    # Beyond the TTL it expires.
    assert cache.lookup(
        "Samuel Hawthorne", "wikitree", on_date="2026-12-09", ttl_days=7
    ) is None


def test_adapter_rate_limit_defaults_respect_terms() -> None:
    config = AppConfig()
    assert config.sources.get("wikitree").rate_limit_seconds >= 2.0
    assert config.sources.get("public_archives").rate_limit_seconds >= 3.0
    assert config.sources.get("wikitree").cache_ttl_days == 7
    assert config.sources.get("local_files").cache_ttl_days == 0


# --------------------------------------------------------------- GEN-130


def test_secret_redaction_covers_future_provider_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FUTURE_PROVIDER_API_KEY", "sk-test-value-1234")
    record = logging.LogRecord(
        "test", logging.INFO, __file__, 1,
        "calling provider with sk-test-value-1234", (), None,
    )
    assert _SecretRedactingFilter().filter(record) is True
    assert "sk-test-value-1234" not in record.getMessage()


def test_no_secrets_in_repo_files() -> None:
    root = Path(__file__).resolve().parent.parent
    patterns = [
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
        re.compile(r"(?i)(api[_-]?key|password|secret)\s*[:=]\s*['\"][^'\"]{8,}['\"]"),
        re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    ]
    scanned = [
        *root.glob("genealogy_agent/**/*.py"),
        root / "config.example.yaml",
        root / ".env.example",
    ]
    offenders = []
    for path in scanned:
        text = path.read_text(encoding="utf-8")
        for pattern in patterns:
            if pattern.search(text):
                offenders.append(f"{path.relative_to(root)}: {pattern.pattern}")
    assert offenders == []


def test_env_example_documents_provider_vars_without_values() -> None:
    text = (
        Path(__file__).resolve().parent.parent / ".env.example"
    ).read_text(encoding="utf-8")
    assert "GENEALOGY_WIKITREE_APP_ID=" in text
    assert "FAMILYSEARCH_PASSWORD" not in text


# ------------------------------------------- worker / citation wiring


def _samuel_tree(store):
    samuel = store.create_person(
        PersonCreate(
            given_names="Samuel", surname="Hawthorne",
            sex="M", status="deceased",
        )
    )
    return samuel


def test_worker_adapter_error_skips_to_next_adapter(tree_store) -> None:
    samuel = _samuel_tree(tree_store)
    broken = MockAdapter(
        fail_on={"hawthorne": AdapterError("broken", "HTTP 403", status=403)}
    )
    broken.name = "broken"
    working = MockAdapter({
        "samuel hawthorne": [SearchResult(
            title="Birth register",
            claim=ClaimCandidate(claim_type="birth", date_raw="1880"),
        )]
    })
    config = AppConfig()
    config.llm.architecture = "test"  # legacy worker (Sprint 8 default is hybrid)
    worker = Worker(
        tree_store, config,
        adapters=[broken, working],
        llm_client=FakeLLMClient(json_response={
            "supports": True, "contradicts": False, "reason": "match",
        }),
        sleep=lambda s: None,
    )
    task = queue_module.create_task(
        tree_store, "missing_event",
        person_id=samuel.id, due_note="missing birth",
    )
    result = worker.run_task(task)
    assert result["status"] == "done"
    assert "broken" in worker._blocked_adapters
    assert result["proposals"] == 1


def test_proposal_approval_attaches_vault_citation(tree_store, tmp_path) -> None:
    samuel = _samuel_tree(tree_store)
    _, evidence = _add_document(
        tree_store, tmp_path,
        title="Hawthorne family notes",
        text="Samuel Hawthorne was born in 1880 in Millbrook, Ohio.",
    )
    config = AppConfig()
    config.llm.architecture = "test"  # legacy worker (Sprint 8 default is hybrid)
    worker = Worker(
        tree_store, config,
        adapters=[LocalFilesAdapter(tree_store)],
        llm_client=FakeLLMClient(json_response={
            "supports": True, "contradicts": False, "reason": "match",
        }),
        sleep=lambda s: None,
    )
    task = queue_module.create_task(
        tree_store, "missing_event",
        person_id=samuel.id, due_note="missing birth",
    )
    result = worker.run_task(task)
    assert result["proposals"] == 1
    # Finding points at the exact vault evidence.
    findings = [
        f for h in tree_store.list_hypotheses(task.id)
        for f in tree_store.list_findings(h.id)
    ]
    assert any(f.evidence_id == evidence.id for f in findings)

    proposal = tree_store.list_proposals(status="pending")[0]
    assert "Hawthorne family notes" in review_module.proposal_diff(
        tree_store, proposal
    )
    review_module.review_action(
        tree_store, proposal.id, "approve",
        reason="document matches", reviewed_by="owner",
    )
    claims = [
        c for c in tree_store.list_claims(
            subject_id=samuel.id, subject_kind="person"
        )
        if c.claim_type == "birth" and c.status in ("approved", "preferred")
    ]
    assert len(claims) == 1
    citations = tree_store.list_citations(claim_id=claims[0].id)
    assert len(citations) == 1
    assert citations[0].evidence_id == evidence.id


def test_worker_query_parents_exclude_living(tree_store) -> None:
    child = tree_store.create_person(
        PersonCreate(
            given_names="Samuel", surname="Hawthorne",
            sex="M", status="deceased",
        )
    )
    father = tree_store.create_person(
        PersonCreate(
            given_names="Elias", surname="Hawthorne",
            sex="M", status="living",
        )
    )
    mother = tree_store.create_person(
        PersonCreate(
            given_names="Mary", surname="Hawthorne",
            sex="F", status="deceased",
        )
    )
    family = tree_store.create_family(FamilyCreate(type="married"))
    for person, role in ((child, "child"), (father, "spouse"), (mother, "spouse")):
        tree_store.add_person_to_family(
            PersonFamilyCreate(
                person_id=person.id, family_id=family.id, role=role
            )
        )
    # Mother needs a death claim to not count as possibly living
    # by the unknown-birth rule... status deceased already covers it.
    tree_store.add_claim(
        ClaimCreate(
            subject_id=mother.id, claim_type="death", date_raw="1920",
            status="approved", confidence=90,
        )
    )
    adapter = MockAdapter()
    config = AppConfig()
    config.privacy.include_living = False  # Sprint 9 guardrail mode
    worker = Worker(
        tree_store, config, adapters=[adapter],
        llm_client=None, sleep=lambda s: None,
    )
    task = queue_module.create_task(
        tree_store, "missing_event",
        person_id=child.id, due_note="missing birth",
    )
    worker.run_task(task)
    assert adapter.calls
    for query in adapter.calls:
        assert query.father_name == ""  # living: never sent out
        assert query.mother_name == "Mary Hawthorne"
        assert "Elias Hawthorne" not in query.relatives

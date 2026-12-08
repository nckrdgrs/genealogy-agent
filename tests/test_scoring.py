"""Evidence scoring (GEN-060–063, D6): weighted, Bayesian, both-mode, bands.

Deterministic only — no LLM, no network. Expected values below are
hand-computed from the documented factor tables, so a change to the
tables fails loudly here.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from genealogy_agent.cli import app as cli_app
from genealogy_agent.config import ScoringConfig, load_config
from genealogy_agent.research.adapters import ClaimCandidate, SearchResult
from genealogy_agent.research.scoring import (
    EvidenceFactors,
    bayesian_score,
    confidence_band,
    derive_factors,
    score_evidence,
    weighted_score,
)
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree.schemas import (
    FindingCreate,
    HypothesisCreate,
    PersonCreate,
    ResearchTaskCreate,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import create_app

runner = CliRunner()


def _strong_factors() -> EvidenceFactors:
    return EvidenceFactors(
        source_type="primary",
        independent_sources=3,
        direct=True,
        consistent=True,
        informant_quality=0.9,
        corroboration=3,
    )


def _weak_factors() -> EvidenceFactors:
    return EvidenceFactors(
        source_type="authored",
        independent_sources=1,
        direct=False,
        consistent=False,
        informant_quality=0.35,
        corroboration=0,
    )


# ---------------------------------------------------------------- GEN-060

def test_weighted_strong_scores_99() -> None:
    # 25*100 + 20*100 + 20*100 + 15*100 + 10*90 + 10*100 = 9900 / 100.
    score, breakdown = weighted_score(_strong_factors(), ScoringConfig().weights)
    assert score == 99
    assert breakdown["method"] == "weighted"
    assert breakdown["factors"]["source_type"]["subscore"] == 100
    assert breakdown["factors"]["source_type"]["weight"] == 25
    assert breakdown["factors"]["independence"]["subscore"] == 100
    assert breakdown["factors"]["corroboration"]["subscore"] == 100


def test_weighted_weak_scores_33() -> None:
    # 25*35 + 20*40 + 20*40 + 15*30 + 10*35 + 10*0 = 3275 / 100 = 32.75 -> 33.
    score, _ = weighted_score(_weak_factors(), ScoringConfig().weights)
    assert score == 33


def test_weighted_contradiction_zeroes_consistency() -> None:
    factors = EvidenceFactors(
        source_type="primary", independent_sources=1, direct=True,
        consistent=True, contradiction=True, informant_quality=0.8,
        corroboration=0,
    )
    _, breakdown = weighted_score(factors, ScoringConfig().weights)
    assert breakdown["factors"]["consistency"]["subscore"] == 0


def test_weighted_recomputable_from_stored_breakdown() -> None:
    """A score can be re-derived from exactly what is stored."""
    _, breakdown = weighted_score(_strong_factors(), ScoringConfig().weights)
    factors = breakdown["factors"]
    total = sum(row["weight"] * row["subscore"] for row in factors.values())
    weights = sum(row["weight"] for row in factors.values())
    assert round(total / weights) == breakdown["score"]


def test_weighted_custom_weights_change_score() -> None:
    config = ScoringConfig()
    all_on_source = dict.fromkeys(config.weights, 0)
    all_on_source["source_type"] = 100
    score, _ = weighted_score(_weak_factors(), all_on_source)
    assert score == 35  # authored sub-score, nothing else counted


def test_weights_must_cover_all_factors() -> None:
    config = ScoringConfig()
    config.weights = {"source_type": 100}
    with pytest.raises(ValidationError, match="missing factors"):
        ScoringConfig.model_validate(config.model_dump())
    config.weights = {**ScoringConfig().weights, "surprise": 5}
    with pytest.raises(ValidationError, match="unknown factors"):
        ScoringConfig.model_validate(config.model_dump())
    config.weights = dict.fromkeys(ScoringConfig().weights, 0)
    with pytest.raises(ValidationError, match="sum to more than 0"):
        ScoringConfig.model_validate(config.model_dump())


# ---------------------------------------------------------------- GEN-061

def test_bayesian_single_update() -> None:
    # Prior 0.5, LR 6 -> odds 6 -> posterior 6/7 = 0.8571 -> 86.
    from genealogy_agent.research.scoring import BayesianEvidence

    score, breakdown = bayesian_score(
        0.5, [BayesianEvidence("primary record", 6.0)]
    )
    assert score == 86
    assert breakdown["prior"] == 0.5
    assert breakdown["posterior"] == pytest.approx(0.8571, abs=0.0001)
    assert breakdown["updates"][0]["likelihood_ratio"] == 6.0
    assert breakdown["updates"][0]["posterior"] == pytest.approx(0.8571, abs=0.0001)


def test_bayesian_updates_compose() -> None:
    # Prior 0.5, LR 4 then LR 2 -> odds 8 -> posterior 8/9 = 0.8889 -> 89.
    from genealogy_agent.research.scoring import BayesianEvidence

    score, breakdown = bayesian_score(
        0.5,
        [
            BayesianEvidence("first", 4.0),
            BayesianEvidence("second", 2.0),
        ],
    )
    assert score == 89
    assert breakdown["updates"][1]["posterior"] == pytest.approx(0.8889, abs=0.0001)


def test_bayesian_contradiction_lowers_posterior() -> None:
    from genealogy_agent.research.scoring import BayesianEvidence

    score, _ = bayesian_score(0.5, [BayesianEvidence("against", 0.25)])
    assert score == 20  # odds 0.25 -> posterior 0.2


def test_bayesian_prior_is_config() -> None:
    config = ScoringConfig(method="bayesian", bayesian_prior=0.8)
    result = score_evidence(_strong_factors(), config)
    assert result.breakdown["bayesian"]["prior"] == 0.8


# ---------------------------------------------------------------- GEN-062

def test_method_switch_changes_scores() -> None:
    factors = EvidenceFactors(
        source_type="primary", independent_sources=1, direct=True,
        consistent=True, informant_quality=0.5, corroboration=0,
    )
    # Weighted: (2500+800+2000+1500+500+0)/100 = 73.
    weighted = score_evidence(factors, ScoringConfig(method="weighted"))
    assert weighted.score == 73
    # Bayesian: prior 0.5, LR 4.0*1.5 = 6 -> 6/7 -> 86.
    bayesian = score_evidence(factors, ScoringConfig(method="bayesian"))
    assert bayesian.score == 86
    assert weighted.score != bayesian.score


def test_both_mode_stores_both_breakdowns() -> None:
    result = score_evidence(_strong_factors(), ScoringConfig(method="both"))
    assert result.method == "both"
    assert result.breakdown["weighted"]["method"] == "weighted"
    assert result.breakdown["bayesian"]["method"] == "bayesian"
    assert result.breakdown["bayesian_cap"] is False
    assert result.score == result.breakdown["weighted"]["score"]


def test_both_mode_caps_when_bayesian_diverges() -> None:
    # Weighted 83 (strong except consistency 0) but Bayesian 2:
    # contradiction LR 0.25, three independent sources -> odds 0.0156.
    factors = EvidenceFactors(
        source_type="primary", independent_sources=3, direct=True,
        consistent=True, contradiction=True, informant_quality=0.8,
        corroboration=3,
    )
    result = score_evidence(factors, ScoringConfig(method="both"))
    assert result.breakdown["weighted"]["score"] == 83
    assert result.breakdown["bayesian"]["score"] == 2
    assert result.breakdown["bayesian_cap"] is True
    assert result.breakdown["capped_from"] == 83
    assert result.score == 2


def test_both_mode_no_cap_within_divergence() -> None:
    config = ScoringConfig(method="both", both_mode_divergence=20)
    factors = EvidenceFactors(
        source_type="primary", independent_sources=1, direct=True,
        consistent=True, informant_quality=0.5, corroboration=0,
    )
    # Weighted 73, Bayesian 86 — Bayesian is higher, so no cap.
    result = score_evidence(factors, config)
    assert result.score == 73
    assert result.breakdown["bayesian_cap"] is False


# ---------------------------------------------------------------- GEN-063

@pytest.mark.parametrize(
    "score,expected",
    [(0, "discard"), (39, "discard"), (40, "lead"), (59, "lead"),
     (60, "medium"), (84, "medium"), (85, "high"), (100, "high")],
)
def test_band_boundaries(score: int, expected: str) -> None:
    assert confidence_band(score) == expected


def test_band_thresholds_are_config() -> None:
    assert confidence_band(
        70, auto_add_threshold=90, propose_threshold=70, lead_threshold=50
    ) == "medium"
    assert confidence_band(
        70, auto_add_threshold=90, propose_threshold=80, lead_threshold=50
    ) == "lead"


def test_lead_threshold_must_not_exceed_propose(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "research:\n  lead_threshold: 70\n  propose_threshold: 60\n",
        encoding="utf-8",
    )
    with pytest.raises(Exception, match="lead_threshold"):
        load_config(bad)


# ------------------------------------------------------- factor derivation

def _birth_register() -> SearchResult:
    return SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Millbrook",
        snippet="son of Elias Hawthorne",
        date="1880",
        record_type="register",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Millbrook"
        ),
    )


def test_derive_factors_strong_record() -> None:
    factors = derive_factors(
        _birth_register(),
        hypothesis_statement="Samuel Hawthorne was born between 1865 and 1895.",
        person_name="Samuel Hawthorne",
        relative_names=["Elias Hawthorne"],
        known_places=["Millbrook"],
    )
    assert factors.source_type == "primary"
    assert factors.direct is True
    assert factors.consistent is True
    assert factors.corroboration == 3  # date + place + relative
    assert factors.informant_quality == 0.8


def test_derive_factors_date_conflict() -> None:
    result = _birth_register()
    result = SearchResult(
        title="Birth register — Samuel Hawthorne, 1920, Millbrook",
        date="1920",
        record_type="register",
        claim=ClaimCandidate(claim_type="birth", date_raw="1920"),
    )
    factors = derive_factors(
        result,
        hypothesis_statement="Samuel Hawthorne was born between 1865 and 1895.",
        person_name="Samuel Hawthorne",
    )
    assert factors.consistent is False


def test_derive_factors_place_conflict() -> None:
    result = SearchResult(
        title="Birth register — Samuel Hawthorne, 1880, Cedar County",
        date="1880",
        record_type="register",
        claim=ClaimCandidate(
            claim_type="birth", date_raw="1880", place_raw="Cedar County"
        ),
    )
    factors = derive_factors(
        result,
        hypothesis_statement="Samuel Hawthorne was born between 1865 and 1895.",
        person_name="Samuel Hawthorne",
        known_places=["Millbrook"],
    )
    assert factors.consistent is False


def test_derive_factors_authored_and_indirect() -> None:
    result = SearchResult(
        title="Hawthorne family tree",
        snippet="an old book of the family",
        record_type="book",
        claim=ClaimCandidate(claim_type="birth"),
    )
    factors = derive_factors(result, person_name="Samuel Hawthorne")
    assert factors.source_type == "authored"
    assert factors.direct is False
    assert factors.informant_quality == 0.35


def test_derive_factors_unknown_defaults_to_derivative() -> None:
    result = SearchResult(
        title="Something, 1880",
        claim=ClaimCandidate(claim_type="birth"),
    )
    factors = derive_factors(result, person_name="Samuel Hawthorne")
    assert factors.source_type == "derivative"


def test_years_include_1900s() -> None:
    """Regression: the old year pattern missed every 19xx year."""
    from genealogy_agent.research.scoring import _years_in

    assert _years_in("born 1912, died 1987") == [1912, 1987]
    assert _years_in("born 1880") == [1880]
    assert _years_in("no years here") == []


# ------------------------------------------------------- CLI + queue display

def _finding_with_score(store: TreeStore) -> str:
    person = store.create_person(
        PersonCreate(given_names="Ada", surname="Hawthorne", sex="F", status="deceased")
    )
    task = store.create_research_task(
        ResearchTaskCreate(type="missing_event", person_id=person.id, priority=10)
    )
    hyp = store.add_hypothesis(
        HypothesisCreate(task_id=task.id, statement="Ada was born in 1912.")
    )
    finding = store.add_finding(
        FindingCreate(
            hypothesis_id=hyp.id, confidence=79, outcome="propose",
            summary="a strong record",
            score_breakdown={
                "query": "ada hawthorne", "adapter": "mock",
                "scoring": {
                    "method": "weighted", "score": 79, "band": "medium",
                    "weighted": {"score": 79, "factors": {}},
                    "bayesian": {"score": 86, "prior": 0.5, "posterior": 0.86},
                },
            },
        )
    )
    review_module.propose_change(
        store,
        {
            "action": "add_claim",
            "claim": {
                "subject_id": person.id, "subject_kind": "person",
                "claim_type": "birth", "date_raw": "1912", "confidence": 79,
            },
        },
        finding_id=finding.id,
    )
    return finding.id


def test_score_command_shows_stored_breakdown(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    finding_id = _finding_with_score(store)
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        cli_app, ["--config", str(config), "score", "--finding", finding_id]
    )
    assert result.exit_code == 0, result.output
    assert "Score: 79 (band: medium)" in result.output
    assert "Method: weighted" in result.output
    assert '"scoring"' in result.output


def test_score_command_unknown_finding(tmp_path: Path) -> None:
    TreeStore(tmp_path / "data")
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n"
        f"  data_dir: {tmp_path / 'data'}\n"
        f"  logs_dir: {tmp_path / 'logs'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        cli_app, ["--config", str(config), "score", "--finding", "nope"]
    )
    assert result.exit_code == 1
    assert "No such finding" in result.output


def test_queue_page_shows_band_and_breakdown(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    _finding_with_score(store)
    client = TestClient(create_app(tmp_path / "data"))
    text = client.get("/queue").text
    assert "79 (medium)" in text
    assert "scoring method" in text
    assert "weighted" in text
    assert "bayesian posterior" in text


def test_queue_page_band_uses_config_thresholds(tmp_path: Path) -> None:
    store = TreeStore(tmp_path / "data")
    _finding_with_score(store)
    # With a 90-point propose threshold, 79 is only a lead.
    client = TestClient(
        create_app(tmp_path / "data", propose_threshold=90, lead_threshold=40)
    )
    assert "79 (lead)" in client.get("/queue").text

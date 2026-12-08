"""Configuration loading and validation (GEN-002).

All behaviour config lives in ``config.yaml`` (see ``config.example.yaml``
for a documented copy). The model and endpoint are *not* here — they are
configured in Python code in ``genealogy_agent/llm/config.py`` (SPEC §9).

Rules:
- Every config model is Pydantic v2 with ``extra="forbid"``: an unknown
  key, a wrong type, or an out-of-range value fails fast with a clear
  error at startup instead of being silently ignored.
- A missing ``config.yaml`` is not an error: built-in defaults (identical
  to ``config.example.yaml``) are used and the caller is told so.
- ``.env`` is parsed (via python-dotenv) for secrets only (e.g.
  ``GENEALOGY_LLM_API_KEY``). Secret *values* are never logged; only
  the fact that a key is set/unset may be reported.
- Relative ``paths.*`` values resolve against the directory holding
  the config file, not the process cwd (GEN-159), so running the CLI
  from another directory cannot silently open a different tree.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from dotenv import load_dotenv as _dotenv_load
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "AppConfig",
    "ConfigError",
    "DuplicatesConfig",
    "ExecutionConfig",
    "LLMArchitectureConfig",
    "PathsConfig",
    "PrivacyConfig",
    "ResearchConfig",
    "ScoringConfig",
    "SourcesConfig",
    "TreeConfig",
    "default_config",
    "find_config_file",
    "load_config",
    "load_dotenv",
    "resolve_config_paths",
]

_QUIET_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")

# The six weighted scoring factors (GEN-060). Defined here — not in
# research/scoring.py — so the config validator can check weights
# without importing the scorer (which imports this module).
SCORING_FACTOR_NAMES = (
    "source_type",
    "independence",
    "directness",
    "consistency",
    "informant_quality",
    "corroboration",
)


class ConfigError(ValueError):
    """Raised when config.yaml is present but invalid."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TreeConfig(_StrictModel):
    root_person_id: str = ""
    include_living_in_exports: bool = False
    generations_target: int = Field(default=4, ge=1, le=10)


class ResearchConfig(_StrictModel):
    # D4 default, decided in Sprint 4 (GEN-046): "priority".
    # Reasons: SPEC §10.1 already defines the priority order
    # (conflicts first, closest generations, easiest wins) as the
    # designed behaviour; the D7 test plan (agreed with the owner)
    # fixes "priority" for the architecture experiment, so the
    # default should match what that test measures; and G1 "all
    # lines equally" is served by the priority scorer's
    # generation-closeness weighting plus D10 decay, while plain
    # BFS would work conflicts and brick walls last. "bfs" stays
    # available in config for an even fill.
    strategy: Literal["bfs", "priority", "dfs"] = "priority"
    auto_add_enabled: bool = False
    auto_add_threshold: int = Field(default=85, ge=0, le=100)
    propose_threshold: int = Field(default=60, ge=0, le=100)
    # GEN-063 bands: high >= auto_add_threshold, medium >=
    # propose_threshold, lead >= lead_threshold, discard below it.
    lead_threshold: int = Field(default=40, ge=0, le=100)
    max_searches_per_task: int = Field(default=5, ge=1)
    max_llm_calls_per_task: int = Field(default=10, ge=0)
    max_task_minutes: int = Field(default=10, ge=1)
    max_variants_per_task: int = Field(default=8, ge=1)
    rate_limit_seconds: float = Field(default=2.0, ge=0.0)
    max_tasks_per_sprint: int = Field(default=10, ge=1)
    sprint_minutes: int = Field(default=60, ge=1)
    sprint_interval_hours: int = Field(default=6, ge=1)
    quiet_hours: str = "22:00-06:00"
    max_steps_from_approved_evidence: int = Field(default=3, ge=0)
    evidence_decay_per_step: float = Field(default=0.85, ge=0.0, le=1.0)
    max_attempts_per_hypothesis: int = Field(default=3, ge=1)

    @field_validator("quiet_hours")
    @classmethod
    def _check_quiet_hours(cls, value: str) -> str:
        if not _QUIET_HOURS_RE.match(value):
            raise ValueError(
                "quiet_hours must look like '22:00-06:00' (HH:MM-HH:MM, 24-hour clock)"
            )
        return value


class ScoringConfig(_StrictModel):
    """Evidence scoring (D6, GEN-060–063).

    ``method`` picks the scorer; ``weights`` are the six weighted
    factors (GEN-060); the ``bayesian_*`` values are the prior and
    likelihood ratios (GEN-061); ``both_mode_divergence`` is how far
    below the weighted score the Bayesian score must fall before it
    caps the both-mode result (GEN-062).
    """

    method: Literal["weighted", "bayesian", "both"] = "weighted"
    weights: dict[str, int] = Field(
        default_factory=lambda: {
            "source_type": 25,
            "independence": 20,
            "directness": 20,
            "consistency": 15,
            "informant_quality": 10,
            "corroboration": 10,
        }
    )
    bayesian_prior: float = Field(default=0.5, gt=0.0, lt=1.0)
    bayesian_lr_primary: float = Field(default=4.0, gt=0.0)
    bayesian_lr_derivative: float = Field(default=2.0, gt=0.0)
    bayesian_lr_authored: float = Field(default=1.5, gt=0.0)
    bayesian_direct_multiplier: float = Field(default=1.5, gt=0.0)
    bayesian_indirect_multiplier: float = Field(default=0.75, gt=0.0)
    bayesian_contradiction_lr: float = Field(default=0.25, gt=0.0)
    both_mode_divergence: int = Field(default=20, ge=0, le=100)

    @model_validator(mode="after")
    def _check_weights(self) -> ScoringConfig:
        missing = [name for name in SCORING_FACTOR_NAMES if name not in self.weights]
        if missing:
            raise ValueError(f"scoring.weights is missing factors: {missing}")
        extra = [name for name in self.weights if name not in SCORING_FACTOR_NAMES]
        if extra:
            raise ValueError(f"scoring.weights has unknown factors: {extra}")
        if any(w < 0 for w in self.weights.values()):
            raise ValueError("scoring.weights must not be negative")
        if sum(self.weights.values()) <= 0:
            raise ValueError("scoring.weights must sum to more than 0")
        return self


class DuplicatesConfig(_StrictModel):
    method: Literal["fuzzy", "llm", "both"] = "both"
    merge_threshold: int = Field(default=85, ge=0, le=100)
    review_threshold: int = Field(default=60, ge=0, le=100)
    # Birth-year window for blocking (GEN-070): two same-name
    # people whose birth-year ranges are further apart than this
    # are never even compared.
    birth_year_window: int = Field(default=10, ge=0, le=100)
    # Duplicate-task priority tuning (GEN-155, halftime hardening):
    # a duplicate_review task's planner base priority is
    # ``task_priority_base + task_priority_per_point * fuzzy_score``
    # (before closeness/attempt bonuses and D10 decay), instead of
    # the flat SPEC §10.1 type weight of 90. At the defaults a
    # review-threshold pair (60) bases at 46 and a merge-threshold
    # pair (85) at 61, so a queue full of sibling/spouse pairs no
    # longer starves missing-event research (G1), while a
    # near-certain duplicate still plans early. Owner-correctable.
    task_priority_base: float = Field(default=10.0, ge=0.0, le=100.0)
    task_priority_per_point: float = Field(default=0.6, ge=0.0, le=2.0)


class ExecutionConfig(_StrictModel):
    mode: Literal["daemon", "cron", "manual"] = "daemon"


class LLMArchitectureConfig(_StrictModel):
    architecture: Literal["test", "tool-calling", "pipeline", "hybrid"] = "test"


class WebUIConfig(_StrictModel):
    """Local web UI settings (GEN-110).

    The host is NOT configurable: the UI binds 127.0.0.1 by
    construction (see ``webui/server.py``), so no config value can
    accidentally expose it.
    """

    port: int = Field(default=8000, ge=1, le=65535)


class SourceToggle(_StrictModel):
    enabled: bool = False


class SourcesConfig(_StrictModel):
    familysearch: SourceToggle = SourceToggle(enabled=False)
    local_files: SourceToggle = SourceToggle(enabled=True)
    public_archives: SourceToggle = SourceToggle(enabled=True)


class PrivacyConfig(_StrictModel):
    # Possibly-living persons are always private (GEN-016/153):
    # there is deliberately no ``private_by_default`` off-switch
    # (the dead key was removed in GEN-159 — flipping it used to
    # do nothing, which was worse than not having it). The cutoff
    # is the only privacy knob.
    living_cutoff_years: int = Field(default=110, ge=0)


class PathsConfig(_StrictModel):
    data_dir: str = "data"
    evidence_dir: str = "data/evidence"
    logs_dir: str = "logs"


class AppConfig(_StrictModel):
    tree: TreeConfig = TreeConfig()
    research: ResearchConfig = ResearchConfig()
    scoring: ScoringConfig = ScoringConfig()
    duplicates: DuplicatesConfig = DuplicatesConfig()
    execution: ExecutionConfig = ExecutionConfig()
    llm: LLMArchitectureConfig = LLMArchitectureConfig()
    webui: WebUIConfig = WebUIConfig()
    sources: SourcesConfig = SourcesConfig()
    privacy: PrivacyConfig = PrivacyConfig()
    paths: PathsConfig = PathsConfig()


def default_config() -> AppConfig:
    """Built-in defaults — identical to config.example.yaml."""
    return AppConfig()


def find_config_file(start: Path | None = None) -> Path | None:
    """Locate config.yaml: cwd first, then the repo root (next to this file's parent)."""
    candidates = []
    if start is not None:
        candidates.append(Path(start) / "config.yaml")
    candidates.append(Path.cwd() / "config.yaml")
    candidates.append(Path(__file__).resolve().parent.parent / "config.yaml")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_config(path: str | Path | None = None) -> tuple[AppConfig, Path | None]:
    """Load and validate config.yaml.

    Returns ``(config, path_used)`` where ``path_used`` is None when no
    file was found and built-in defaults were used. Raises ConfigError
    (wrapping the Pydantic error) on any invalid file content.
    """
    if path is not None:
        config_path = Path(path)
        if not config_path.is_file():
            raise ConfigError(f"config file not found: {config_path}")
    else:
        found = find_config_file()
        if found is None:
            return default_config(), None
        config_path = found
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"config file {config_path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"config file {config_path} must contain a YAML mapping at the top level")
    try:
        config = AppConfig.model_validate(raw)
    except Exception as exc:  # pydantic.ValidationError
        raise ConfigError(f"invalid config in {config_path}: {exc}") from exc
    if config.research.propose_threshold > config.research.auto_add_threshold:
        raise ConfigError(
            "invalid config in "
            f"{config_path}: research.propose_threshold "
            f"({config.research.propose_threshold}) must not exceed "
            f"research.auto_add_threshold ({config.research.auto_add_threshold})"
        )
    if config.research.lead_threshold > config.research.propose_threshold:
        raise ConfigError(
            "invalid config in "
            f"{config_path}: research.lead_threshold "
            f"({config.research.lead_threshold}) must not exceed "
            f"research.propose_threshold ({config.research.propose_threshold})"
        )
    if config.duplicates.review_threshold > config.duplicates.merge_threshold:
        raise ConfigError(
            "invalid config in "
            f"{config_path}: duplicates.review_threshold "
            f"({config.duplicates.review_threshold}) must not exceed "
            f"duplicates.merge_threshold ({config.duplicates.merge_threshold})"
        )
    return config, config_path


def resolve_config_paths(
    config: AppConfig, config_path: Path | None
) -> AppConfig:
    """Resolve relative ``paths.*`` against the config file (GEN-159).

    A relative ``data_dir`` used to resolve against the process cwd,
    so ``genealogy status`` from another directory silently showed a
    different (empty) tree. Now relative paths anchor at the
    directory holding ``config.yaml``; with no config file they
    anchor at the cwd (the built-in defaults' old behaviour).
    Absolute paths are untouched. Mutates and returns ``config``.
    """
    base = config_path.resolve().parent if config_path is not None else Path.cwd()
    for field in ("data_dir", "evidence_dir", "logs_dir"):
        value = Path(getattr(config.paths, field))
        if not value.is_absolute():
            setattr(config.paths, field, str(base / value))
    return config


def load_dotenv(path: str | Path | None = None) -> dict[str, str]:
    """Load KEY=VALUE pairs from a .env file into os.environ (no overwrite).

    Parsing is python-dotenv's (GEN-159 deleted the hand-rolled
    parser that duplicated it with different edge cases). Only sets
    variables that are not already present in the environment.
    Returns the variables that were set. Secret values are returned
    to the caller for use, and must never be logged by the caller.
    """
    env_path = Path(path) if path is not None else Path.cwd() / ".env"
    if not env_path.is_file():
        repo_env = Path(__file__).resolve().parent.parent / ".env"
        env_path = repo_env if repo_env.is_file() else env_path
    if not env_path.is_file():
        return {}
    values = dotenv_values(env_path)
    before = set(os.environ)
    _dotenv_load(env_path, override=False)
    return {
        key: value
        for key, value in values.items()
        if value is not None and key not in before and key in os.environ
    }

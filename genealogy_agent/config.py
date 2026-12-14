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
    "CONSOLE_LOG_LEVELS",
    "AppConfig",
    "ConfigError",
    "DuplicatesConfig",
    "ExecutionConfig",
    "LLMArchitectureConfig",
    "LoggingConfig",
    "PathsConfig",
    "PrivacyConfig",
    "ResearchConfig",
    "ScoringConfig",
    "SourceConfig",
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
    """Shared-runner / daemon settings (D8, GEN-100–103).

    ``interval_hours`` etc. are optional in the file so older
    configs that set the Sprint 0 ``research.sprint_*`` /
    ``research.quiet_hours`` keys keep working: AppConfig fills
    any unset execution value from those legacy keys (execution
    wins when both are set). After validation the fields are
    always concrete.
    """

    mode: Literal["daemon", "cron", "manual"] = "daemon"
    interval_hours: float | None = Field(default=None, gt=0.0, le=168.0)
    max_tasks_per_sprint: int | None = Field(default=None, ge=1, le=1000)
    max_sprint_minutes: int | None = Field(default=None, ge=1, le=1440)
    quiet_hours: str | None = None
    # How often a sleeping daemon checks its stop file. Small so
    # `daemon stop` is prompt; not a research-pacing knob.
    daemon_poll_seconds: float = Field(default=1.0, ge=0.05, le=60.0)

    @field_validator("quiet_hours")
    @classmethod
    def _check_execution_quiet_hours(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalised = value.strip().lower()
        if normalised in ("", "off", "none"):
            return ""
        if not _QUIET_HOURS_RE.match(value.strip()):
            raise ValueError(
                "execution.quiet_hours must look like '22:00-06:00' "
                "(HH:MM-HH:MM, 24-hour clock) or 'off'"
            )
        return value.strip()

    # Concrete accessors: AppConfig fills unset values from the
    # legacy research.* keys, so these never see None in practice;
    # the fallbacks keep a hand-built ExecutionConfig() usable too.
    @property
    def effective_interval_hours(self) -> float:
        return self.interval_hours if self.interval_hours is not None else 6.0

    @property
    def effective_max_tasks_per_sprint(self) -> int:
        return (
            self.max_tasks_per_sprint
            if self.max_tasks_per_sprint is not None
            else 10
        )

    @property
    def effective_max_sprint_minutes(self) -> int:
        return (
            self.max_sprint_minutes
            if self.max_sprint_minutes is not None
            else 60
        )

    @property
    def effective_quiet_hours(self) -> str:
        return self.quiet_hours if self.quiet_hours is not None else "22:00-06:00"


class LLMArchitectureConfig(_StrictModel):
    # Default hybrid: owner chose it directly 2026-12-08
    # (Sprint 8), not from harness evidence. "test" = legacy.
    architecture: Literal["test", "tool-calling", "pipeline", "hybrid"] = "hybrid"


class WebUIConfig(_StrictModel):
    """Local web UI settings (GEN-110).

    The host is NOT configurable: the UI binds 127.0.0.1 by
    construction (see ``webui/server.py``), so no config value can
    accidentally expose it.
    """

    port: int = Field(default=8000, ge=1, le=65535)


class SourceConfig(_StrictModel):
    """One data provider's config block (GEN-084).

    The end state is aggregating many providers, each
    enable/disable/configurable here: ``enabled`` gates querying,
    ``rate_limit_seconds`` / ``timeout_seconds`` / ``cache_ttl_days``
    pace and cache it, ``credential_env`` names the environment
    variable holding its secret (the value itself is never in
    config, code, or logs — GEN-130), and ``options`` carries
    provider-specific settings (validated by the adapter that
    consumes them, so an unknown option fails fast at startup).
    """

    enabled: bool = False
    rate_limit_seconds: float | None = Field(default=None, ge=0.0)
    timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    cache_ttl_days: int = Field(default=0, ge=0, le=365)
    credential_env: str = ""
    options: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("credential_env")
    @classmethod
    def _check_credential_env(cls, value: str) -> str:
        if value and not re.fullmatch(r"[A-Z][A-Z0-9_]*", value):
            raise ValueError(
                "credential_env must be an environment variable NAME "
                "(e.g. WIKITREE_APP_ID), never the secret value itself"
            )
        return value


# Built-in providers and their defaults. A provider block in
# config.yaml overrides these field by field; a known provider
# missing from the file keeps its defaults (disable it explicitly
# with ``enabled: false``). Unknown provider names are allowed in
# config — that is how a future provider is added — but the
# registry reports them as not implemented and never queries them
# until an adapter class is registered (GEN-084).
def _default_sources() -> dict[str, SourceConfig]:
    return {
        # Own evidence first (GEN-081): no network, no pacing, no
        # cache TTL — local documents change when the owner imports.
        "local_files": SourceConfig(enabled=True, rate_limit_seconds=0.0),
        # WikiTree (GEN-163): keyless public profiles; appId is a
        # self-chosen identifier, not a secret (GEN-130). Paced at
        # 2 s and cached for a week to stay well inside its limits.
        "wikitree": SourceConfig(
            enabled=True,
            rate_limit_seconds=2.0,
            cache_ttl_days=7,
            options={"app_id": "genealogy-agent", "max_results": 10},
        ),
        # Chronicling America via loc.gov (GEN-083): keyless,
        # reported 20 requests/minute — 3 s pacing fits that with
        # headroom; week-long cache saves quota (GEN-132).
        "public_archives": SourceConfig(
            enabled=True,
            rate_limit_seconds=3.0,
            cache_ttl_days=7,
            options={"max_results": 10},
        ),
        # Deferred 2026-12-08 (SPRINT5_DECISION_PACKET.md): no
        # adapter exists; enabling it only logs a warning.
        "familysearch": SourceConfig(enabled=False),
        # Canned adapter for tests/demos; never on by default.
        "mock": SourceConfig(enabled=False, rate_limit_seconds=0.0),
    }


class SourcesConfig(_StrictModel):
    """All configured providers, keyed by provider name (GEN-084).

    Dict-backed so the provider set is open-ended: adding a
    provider is a new adapter class registered in
    ``research/registry.py`` plus a block here — no schema or
    worker changes.
    """

    model_config = ConfigDict(extra="allow")

    def __init__(self, **data: object) -> None:
        providers: dict[str, SourceConfig] = {}
        defaults = _default_sources()
        for name, value in data.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
                raise ValueError(
                    f"source provider name {name!r} must be lowercase "
                    "letters/digits/underscores, starting with a letter"
                )
            cfg = (
                value
                if isinstance(value, SourceConfig)
                else SourceConfig.model_validate(value)
            )
            default = defaults.get(name)
            if default is not None:
                # Field-by-field merge over the provider defaults:
                # ``wikitree: {enabled: false}`` keeps its pacing,
                # cache TTL, and options.
                merged = default.model_dump()
                merged.update(cfg.model_dump(exclude_unset=True))
                if "options" in cfg.model_fields_set:
                    options = dict(default.options)
                    options.update(cfg.options)
                    merged["options"] = options
                cfg = SourceConfig.model_validate(merged)
            providers[name] = cfg
        for name, default in defaults.items():
            providers.setdefault(name, default)
        super().__init__(**providers)

    def get(self, name: str) -> SourceConfig:
        """Config for one provider (disabled default if unconfigured)."""
        value = self.__pydantic_extra__.get(name) if self.__pydantic_extra__ else None
        return value if isinstance(value, SourceConfig) else SourceConfig()

    def items(self) -> list[tuple[str, SourceConfig]]:
        """(name, config) pairs, sorted by provider name."""
        extra = self.__pydantic_extra__ or {}
        return sorted(
            (name, cfg)
            for name, cfg in extra.items()
            if isinstance(cfg, SourceConfig)
        )

    def names(self) -> list[str]:
        return [name for name, _ in self.items()]


class PrivacyConfig(_StrictModel):
    # Owner decision 2026-12-13 (Sprint 9): living-person
    # guardrails are controlled by ``include_living`` and default
    # ON (True) — this is the owner's own tree on his own machine
    # with a local model, and the guards prevented him seeing or
    # operating on living relatives at all. Set it to false to
    # restore the Sprint 8 behaviour everywhere: possibly-living
    # persons are then hidden/redacted in views, reports and
    # exports, and blocked at adapter/LLM/tool boundaries.
    include_living: bool = True
    # Floor 90: when include_living is false, the cutoff must not
    # become a back-door off-switch (GEN-131 audit, SPEC §14).
    living_cutoff_years: int = Field(default=110, ge=90)


class PathsConfig(_StrictModel):
    data_dir: str = "data"
    evidence_dir: str = "data/evidence"
    logs_dir: str = "logs"


# Terminal log verbosity levels (GEN-164). OFF means no console
# handler at all; file logging is unaffected either way.
CONSOLE_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "OFF")


class LoggingConfig(_StrictModel):
    """Terminal (console) logging verbosity (GEN-164).

    File logging (``logs/agent.log`` + per-run ``run.log``) is
    unchanged by this section — it only controls the additional
    console handler, which writes to stderr so stdout (e.g.
    ``status --json``, exports) is never polluted. Default INFO:
    the owner asked to see logs in the terminal
    (owner-correctable — set ``console_level: OFF`` for the old
    file-only behaviour).
    """

    console_level: str = "INFO"

    @field_validator("console_level", mode="before")
    @classmethod
    def _check_console_level(cls, value: object) -> str:
        # YAML 1.1 parses unquoted OFF/off as boolean False; that is
        # how an owner will naturally write it, so accept it as OFF.
        if value is False:
            return "OFF"
        if not isinstance(value, str):
            raise ValueError(
                "logging.console_level must be one of "
                + ", ".join(CONSOLE_LOG_LEVELS)
                + f" (got {value!r})"
            )
        level = value.strip().upper()
        if level not in CONSOLE_LOG_LEVELS:
            raise ValueError(
                "logging.console_level must be one of "
                + ", ".join(CONSOLE_LOG_LEVELS)
                + f" (got {value!r})"
            )
        return level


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
    logging: LoggingConfig = LoggingConfig()

    @model_validator(mode="after")
    def _fill_execution_from_legacy_research(self) -> AppConfig:
        """Concrete execution limits (GEN-100): execution.* wins,
        legacy research.sprint_* / research.quiet_hours fill gaps."""
        execution = self.execution
        if execution.interval_hours is None:
            execution.interval_hours = float(
                self.research.sprint_interval_hours
            )
        if execution.max_tasks_per_sprint is None:
            execution.max_tasks_per_sprint = (
                self.research.max_tasks_per_sprint
            )
        if execution.max_sprint_minutes is None:
            execution.max_sprint_minutes = self.research.sprint_minutes
        if execution.quiet_hours is None:
            execution.quiet_hours = self.research.quiet_hours
        return self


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

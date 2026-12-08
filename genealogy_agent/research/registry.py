"""Adapter registry (GEN-084): many providers, config-driven.

The owner's end state is aggregating many data providers, each
enable/disable/configurable in ``config.yaml`` under ``sources.*``.
This module is the one place that knows which providers exist:

- A provider is a name, a factory, and terms metadata
  (:class:`ProviderInfo` — the GEN-132 checklist in data form:
  what the source is, its pacing, whether it needs a credential).
- Adding a provider = one adapter class + one ``register`` entry
  here + a config block. No worker changes: the worker receives
  the built adapter list and treats every provider identically
  (bounds, cache, rate limiting, blocked-source skipping).
- A disabled provider is never constructed and never queried. An
  enabled provider with no registered adapter (FamilySearch,
  deferred; or a future provider configured ahead of its code)
  is logged and skipped — status reports it as configured but
  not implemented (GEN-159), never silently queried.
- Credentials are resolved here from the environment variable
  *named* in config (``credential_env``) and handed to the
  factory; values are never logged (GEN-130). WikiTree's appId
  is an identifier, not a secret: it comes from
  ``options.app_id`` with ``GENEALOGY_WIKITREE_APP_ID`` as an
  environment override.

Build order is deliberate: local files first (own evidence before
external providers, GEN-081), then WikiTree (person search), then
public archives (newspapers), then any other enabled providers
alphabetically, mock last.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from genealogy_agent.config import AppConfig, SourceConfig
from genealogy_agent.research.adapters import MockAdapter, SourceAdapter
from genealogy_agent.research.chronicling import ChroniclingAmericaAdapter
from genealogy_agent.research.local_files import LocalFilesAdapter
from genealogy_agent.research.wikitree import WikiTreeAdapter
from genealogy_agent.tree.store import TreeStore

__all__ = [
    "PROVIDERS",
    "ProviderInfo",
    "build_adapters",
    "implemented_sources",
    "provider_terms",
    "register_provider",
]

logger = logging.getLogger(__name__)

_BUILD_ORDER = ("local_files", "wikitree", "public_archives")


@dataclass(frozen=True)
class ProviderContext:
    """What a factory may need: the store, env, HTTP transport."""

    store: TreeStore
    environ: Mapping[str, str]
    transport: Any | None = None


AdapterFactory = Callable[[SourceConfig, ProviderContext], SourceAdapter]


@dataclass(frozen=True)
class ProviderInfo:
    """One provider's registry entry + terms checklist (GEN-132)."""

    name: str
    implemented: bool
    description: str
    terms: str
    factory: AdapterFactory | None = None


def _option_int(config: SourceConfig, key: str, default: int) -> int:
    value = config.options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"sources option {key!r} must be an integer, got {value!r}"
        )
    return value


def _option_str(config: SourceConfig, key: str, default: str) -> str:
    value = config.options.get(key, default)
    if not isinstance(value, str):
        raise ValueError(
            f"sources option {key!r} must be a string, got {value!r}"
        )
    return value


def _check_options(
    provider: str, config: SourceConfig, allowed: frozenset[str]
) -> None:
    unknown = sorted(set(config.options) - allowed)
    if unknown:
        raise ValueError(
            f"sources.{provider}.options has unknown keys {unknown}; "
            f"allowed: {sorted(allowed)}"
        )


def _credential(config: SourceConfig, context: ProviderContext) -> str:
    """Resolve the configured credential env var (value never logged)."""
    if not config.credential_env:
        return ""
    return context.environ.get(config.credential_env, "")


def _local_files_factory(
    config: SourceConfig, context: ProviderContext
) -> SourceAdapter:
    _check_options("local_files", config, frozenset({"max_results"}))
    return LocalFilesAdapter(
        context.store,
        max_results=_option_int(config, "max_results", 10),
        min_interval_seconds=config.rate_limit_seconds or 0.0,
    )


def _wikitree_factory(
    config: SourceConfig, context: ProviderContext
) -> SourceAdapter:
    _check_options("wikitree", config, frozenset({"app_id", "max_results"}))
    # appId is an identifier, not a secret: env override beats the
    # config option beats the default. A configured credential_env
    # is honoured as the override source too.
    app_id = (
        context.environ.get("GENEALOGY_WIKITREE_APP_ID", "")
        or _credential(config, context)
        or _option_str(config, "app_id", "genealogy-agent")
    )
    return WikiTreeAdapter(
        app_id=app_id,
        max_results=_option_int(config, "max_results", 10),
        min_interval_seconds=(
            config.rate_limit_seconds
            if config.rate_limit_seconds is not None
            else 2.0
        ),
        timeout_seconds=config.timeout_seconds,
        cache_ttl_days=config.cache_ttl_days,
        transport=context.transport,
    )


def _public_archives_factory(
    config: SourceConfig, context: ProviderContext
) -> SourceAdapter:
    _check_options("public_archives", config, frozenset({"max_results"}))
    return ChroniclingAmericaAdapter(
        max_results=_option_int(config, "max_results", 10),
        min_interval_seconds=(
            config.rate_limit_seconds
            if config.rate_limit_seconds is not None
            else 3.0
        ),
        timeout_seconds=config.timeout_seconds,
        cache_ttl_days=config.cache_ttl_days,
        transport=context.transport,
    )


def _mock_factory(
    config: SourceConfig, context: ProviderContext
) -> SourceAdapter:
    _check_options("mock", config, frozenset())
    return MockAdapter(
        min_interval_seconds=config.rate_limit_seconds or 0.0
    )


PROVIDERS: dict[str, ProviderInfo] = {}


def register_provider(info: ProviderInfo) -> None:
    """Register (or replace) one provider. The extension point."""
    PROVIDERS[info.name] = info


register_provider(
    ProviderInfo(
        name="local_files",
        implemented=True,
        description="Evidence vault / imported documents (GEN-081)",
        terms=(
            "Local only, no network. Own documents first. "
            "No pacing needed; cache same-day only."
        ),
        factory=_local_files_factory,
    )
)
register_provider(
    ProviderInfo(
        name="wikitree",
        implemented=True,
        description="WikiTree shared tree, public profiles (GEN-163)",
        terms=(
            "Read-only API, keyless for public profiles. Send an "
            "appId (identifier, not a secret) or face strict rate "
            "limits; pace >=2s, cache a week, honour 429/Retry-After. "
            "Contributor tree = secondary evidence, never records. "
            "Never request living profiles."
        ),
        factory=_wikitree_factory,
    )
)
register_provider(
    ProviderInfo(
        name="public_archives",
        implemented=True,
        description="Chronicling America newspapers via loc.gov (GEN-083)",
        terms=(
            "Keyless loc.gov JSON API; collection through 1963. "
            "Reported 20 requests/minute with an hour block if "
            "exceeded: pace >=3s, cache a week, trim payload with "
            "at=results,pagination, map 403/429/503 to blocked for "
            "the run. Newspaper/OCR = secondary evidence."
        ),
        factory=_public_archives_factory,
    )
)
register_provider(
    ProviderInfo(
        name="familysearch",
        implemented=False,
        description="FamilySearch (GEN-082, deferred 2026-12-08)",
        terms=(
            "Deferred: production API access requires a business "
            "compatibility review, the API does not search "
            "historical records, and its content may not be used "
            "with AI (SPRINT5_DECISION_PACKET.md). No adapter; "
            "enabling it only logs a warning."
        ),
        factory=None,
    )
)
register_provider(
    ProviderInfo(
        name="mock",
        implemented=True,
        description="Canned adapter for tests and demos",
        terms="Local only. Never enabled by default.",
        factory=_mock_factory,
    )
)


def implemented_sources() -> dict[str, bool]:
    """Provider name → adapter exists? (status output, GEN-159)."""
    return {name: info.implemented for name, info in PROVIDERS.items()}


def provider_terms() -> dict[str, str]:
    """Provider name → terms/rate-limit checklist (GEN-132)."""
    return {name: info.terms for name, info in PROVIDERS.items()}


def build_adapters(
    config: AppConfig,
    store: TreeStore,
    *,
    transport: Any | None = None,
    environ: Mapping[str, str] | None = None,
) -> list[SourceAdapter]:
    """Build every enabled, implemented provider's adapter.

    Disabled providers are never constructed. Enabled but
    unimplemented/unknown providers are logged and skipped.
    Invalid provider options fail fast (ValueError) — a typo in
    config must not silently change research behaviour.
    """
    context = ProviderContext(
        store=store,
        environ=os.environ if environ is None else environ,
        transport=transport,
    )
    configured = dict(config.sources.items())
    ordered_names = [name for name in _BUILD_ORDER if name in configured]
    ordered_names += sorted(
        name for name in configured if name not in _BUILD_ORDER and name != "mock"
    )
    if "mock" in configured:
        ordered_names.append("mock")

    adapters: list[SourceAdapter] = []
    for name in ordered_names:
        source_config = configured[name]
        if not source_config.enabled:
            continue
        info = PROVIDERS.get(name)
        if info is None or not info.implemented or info.factory is None:
            logger.warning(
                "source %s is enabled in config but has no adapter "
                "implemented; skipping it (see SPRINT5_DECISION_PACKET.md "
                "for familysearch)",
                name,
            )
            continue
        adapters.append(info.factory(source_config, context))
    return adapters

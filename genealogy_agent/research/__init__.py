"""Research engine (Sprint 4, SPEC §6.2 / §10).

The autonomous loop, in pieces:

- ``queue`` — the persisted task queue and gap scan (GEN-040).
- ``hypotheses`` — testable hypotheses, logged before searching (GEN-041).
- ``variants`` — name/search variants, bounded and logged (GEN-042).
- ``planner`` — BFS / priority / DFS strategies + D10 decay (GEN-043–047).
- ``adapters`` — the typed search-adapter protocol + mock (GEN-154).
- ``registry`` — provider registry: many providers, config-driven
  enable/disable/options (GEN-084).
- ``local_files`` / ``wikitree`` / ``chronicling`` — the Sprint 5a
  real adapters (GEN-081/163/083); ``http_adapter`` is their shared
  HTTP discipline (timeouts, status mapping, no query logging).
- ``cache`` — search cache, rate limiting, back-off (GEN-049).
- ``worker`` — the bounded, resumable, idempotent worker (GEN-048/050).
- ``scoring`` — D6 evidence scoring: weighted rules, Bayesian
  update, both-mode, and the confidence bands (GEN-060–063).
  Deterministic only — the LLM judge decides *whether* a record
  supports a hypothesis, the scorer decides *how much*.
- ``duplicates`` — D5 duplicate detection: blocking + fuzzy
  scoring, the LLM judge for candidate pairs, and the one
  config-selectable interface (GEN-070–072). Merging itself lives
  in the review workflow (GEN-073).

D7 LLM architectures live in ``genealogy_agent/architectures/``
with shared guarded tools in ``genealogy_agent/tools/`` (Sprint
7a: pipeline; 7b: tool-calling + hybrid + harness). The legacy
worker (``llm.architecture: test``; shipped default is
``hybrid``, owner-chosen 2026-12-08) judges
with the configured LLM client when a real model is set, and
records leads otherwise.
"""

from __future__ import annotations

__all__: list[str] = []

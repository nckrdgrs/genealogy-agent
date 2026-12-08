"""Research engine (Sprint 4, SPEC §6.2 / §10).

The autonomous loop, in pieces:

- ``queue`` — the persisted task queue and gap scan (GEN-040).
- ``hypotheses`` — testable hypotheses, logged before searching (GEN-041).
- ``variants`` — name/search variants, bounded and logged (GEN-042).
- ``planner`` — BFS / priority / DFS strategies + D10 decay (GEN-043–047).
- ``adapters`` — the search-adapter protocol and mock adapters (GEN-048).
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

Real source adapters arrive in Sprint 5; real LLM research in
Sprint 7 (D7). The worker runs against mock adapters and the
FakeLLMClient until then, with the same bounds the real worker
will use.
"""

from __future__ import annotations

__all__: list[str] = []

# Versioned prompts

Prompt files live here (GEN-091, Sprint 7), one versioned file per task,
e.g. `extract_census_v1.txt`, `score_evidence_v1.txt`.

Rules (SPEC §9.3):
- Prompts are versioned files, not inline strings scattered through code.
- Every LLM call records its prompt version in the run log.
- The LLM is never asked for a fact without a source document in the prompt.

This directory is intentionally empty in Sprint 0.

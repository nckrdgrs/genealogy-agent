# Source guide

What each data provider can and cannot do, how it is paced, and
how its evidence is scored. Providers are configured in
`config.yaml` under `sources.<name>` (`enabled`,
`rate_limit_seconds`, `timeout_seconds`, `cache_ttl_days`,
`credential_env` — the NAME of the env var holding a secret,
never the value — and provider `options`). A disabled provider
is never constructed and never queried. Adding a provider is a
new adapter class + one registry entry + a config block; the
worker does not change.

**Privacy, all providers:** possibly-living persons (no death
date and born <110 years ago, or no known birth year) are never
queried about, and queries carry only non-living names/relatives.
This is enforced in the tool layer and the worker, not left to
each adapter.

## local_files (enabled by default)

- **What:** your own evidence vault — documents imported with
  `genealogy import-files`, searched by name/date/place.
- **Network:** none. **Pacing:** none. **Cache:** same-day only
  (imports change the vault, so stale answers would be wrong).
- **Evidence strength:** citations point at the stored,
  hash-verified file, so a local document is as strong as the
  document itself. Search your own evidence first — it is also
  the only provider that works fully offline.
- **Limits:** only finds what you imported. Binary files
  (scans/photos) have no text extraction in v1; add a manual
  transcription for them to be searchable.

## wikitree (enabled by default)

- **What:** WikiTree shared tree — `searchPerson`, profile,
  ancestors, relatives. Public profiles only; living and
  non-public profiles are skipped.
- **Network:** read-only, keyless. The `app_id` option
  (default `genealogy-agent`, override with
  `GENEALOGY_WIKITREE_APP_ID`) is a self-chosen identifier
  WikiTree asks apps to send; it is not a secret.
- **Pacing:** ≥2 s between calls (config
  `rate_limit_seconds`), 7-day cache, pacing shared across
  daemon/manual/cron processes via SQLite reservations.
- **Evidence strength:** **secondary/authored** — a contributor
  tree, not records. It scores accordingly and is labelled as
  secondary in the UI. Treat a WikiTree hit as a lead to verify
  against records, not as proof.
- **Limits:** coverage is whatever contributors have entered;
  same-name collisions are common (that is what duplicate
  detection and the review queue are for).

## public_archives — Chronicling America (enabled by default)

- **What:** US newspaper pages through 1963 via the loc.gov
  JSON API. Phrase search with date bounds.
- **Network:** keyless. loc.gov reports a 20-requests/minute
  JSON limit, so pacing is ≥3 s with a 7-day cache and trimmed
  payloads. HTTP 403/429/503 is logged and the provider is
  skipped for the run — never retried aggressively.
- **Evidence strength:** **secondary/newspaper**. A mention
  corroborates; it does not prove an event. Newspaper results
  deliberately carry no claim candidate — they become leads
  with citations for a human to judge.
- **Limits:** US only, ends 1963, OCR quality varies; a name in
  a newspaper is not automatically your person.

## familysearch (deferred — no adapter)

Enabling it only logs a warning. Deferred 2026-12-08:
production API access requires a compatibility review for a
registered business, the API does not search historical
records, and its content may not be used in connection with
AI. See `SPRINT5_DECISION_PACKET.md`. Manual route: download
a GEDCOM yourself and `genealogy import-gedcom` it — imported
facts stay proposed/unverified like any other import.

## mock (tests/demos only)

Canned adapter with fixture records. Never on by default;
the D7 harness uses it so architecture comparison needs no
network and no real data.

## Adding a provider

1. Write an adapter implementing the typed interface
   (structured `SearchQuery` in, typed `SearchResult` +
   claim candidates out, `fetch`, factor derivation).
2. Register it in `research/registry.py` with its terms
   metadata (rate limits, what may be queried, evidence type).
3. Add a `sources.<name>` block to `config.yaml`.
4. Respect the rules every built-in follows: no scraping a
   site that forbids it, pace at or below the provider's
   stated limit, cache, back off on 429/5xx honouring
   `Retry-After`, credentials env-only and never logged,
   and never query about possibly-living persons.

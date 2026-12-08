# Sprint 5 adapter spike — WikiTree + Chronicling America, live-checked

Prepared 2026-12-08 ~14:08–14:11 UTC, as a follow-up to
SPRINT5_DECISION_PACKET.md. Purpose: test the packet's two
replacement/unblocked sources against the typed adapter interface
from Sprint 4d (`genealogy_agent/research/adapters.py`) before the
owner picks option A/B/C. No Sprint 5 code started; SPEC.md and
SCRUM_TODO.md untouched. Queries used only long-dead public figures
(Samuel Clemens, Abraham Lincoln); no family data was sent anywhere.

## Verdict

- **WikiTree: verified working keyless, today.** A live
  `searchPerson` call returned real JSON with no account, key, or
  appId. It fits the typed interface with two design gaps noted
  below (parent-name mapping, partial dates).
- **Chronicling America (loc.gov): documented keyless, but NOT
  verified live today.** Both a plain fetch (HTTP 403) and a live
  browser load (HTTP 503, "We're swamped and our servers are
  down") failed on 2026-12-08. That may be a transient outage, an
  IP/bot-shaping response, or both — it does not prove the API is
  unusable from the owner's machine, but GEN-083 should be built
  assuming 403/429/503 are normal operating conditions, and a
  one-query smoke test from the owner's IP is a sensible Sprint 5a
  acceptance step before writing the full adapter.

## WikiTree (candidate GEN-082 replacement)

Endpoint: `https://api.wikitree.com/api.php`, GET or POST,
read-only. Docs: https://raw.githubusercontent.com/wikitree/wikitree-api/master/README.md
and .../searchPerson.md (read 2026-12-08).

Live check 2026-12-08 14:08 UTC:
`action=searchPerson&FirstName=Sam&LastName=Clemens&fields=Id,Name,FirstName,BirthDate`
returned `status:0`, `total:229`, 10 matches including
`Clemens-1` (Samuel, BirthDate 1835-11-30 — Mark Twain). No
credentials sent.

Facts that shape the adapter:

- **appId**: queries should carry `appId=<letters/digits/_/->`;
  without one they are "subject to strict rate limits" (README).
  It is a self-chosen identifier, not a secret — so it belongs in
  config, not GEN-130 secrets handling. Pick e.g.
  `appId=genealogy-agent` (owner to confirm the name).
- **Privacy**: only public profiles are visible unauthenticated.
  In the live response the first match was `{"Id":20082962}` with
  no Name/FirstName/BirthDate — a non-public profile redacted to
  its Id. Adapter must skip Id-only matches (nothing to cite).
  Never send `isLiving=1`; the GEN-153 worker-side living filter
  already keeps living relatives out of `SearchQuery`.
- **Search params** map well: FirstName, LastName, BirthDate,
  DeathDate (YYYY-MM-DD), BirthLocation, DeathLocation,
  father/mother First/LastName, `dateSpread` 1–20 years,
  `skipVariants`, `lastNameMatch` (all/current/birth/strict),
  `limit` 1–100 (default 10), `start` offset, `fields` selector.
- **Partial dates**: BirthDate values like `1853-11-00` and
  `1855-00-00` appear in real results. The claim/date parser must
  treat `-00` month/day as unknown, not crash or invent Jan 1.
- **Volume**: a common name returns hundreds of matches (229 for
  Sam Clemens). Cap `limit` small (10–25) and lean on
  dateSpread + locations + parents to narrow; `total` is returned
  so the worker can log "too broad" instead of paging blindly.

Mapping to the typed interface:

| Interface | WikiTree |
|---|---|
| `SearchQuery.names/variants` | split variant into FirstName/LastName (last token = surname; needs a rule for multi-word surnames) |
| `SearchQuery.date_range/place/event_type` | BirthDate/DeathDate + dateSpread, Birth/DeathLocation by event_type |
| `SearchQuery.relatives` | **gap**: relatives is an unlabelled name tuple, but WikiTree wants father vs mother separately — either label relatives in SearchQuery or skip parent params in v1 |
| `SearchResult` | title=Name (e.g. Clemens-1), person_name=FirstName+LastName, external_id=Name, date=BirthDate, `source_type="authored"`, `direct=False` (contributor tree = secondary evidence/hypothesis, per decision packet) |
| `ClaimCandidate` | birth/death claim from profile dates/places, clearly a hypothesis to verify against records |
| `fetch(result_id)` | `action=getProfile&key=<Name>`; transcription = profile fields/bio as returned |
| `rate_limit_seconds()` | conservative (docs give no number): start ≥2s + appId, honour 429 via `AdapterRateLimited` |

## Chronicling America via loc.gov (GEN-083)

Endpoint: `https://www.loc.gov/collections/chronicling-america/?...&fo=json`.
Official guide (Library of Congress, read 2026-12-08):
https://libraryofcongress.github.io/data-exploration/loc.gov%20JSON%20API/Chronicling_America/README.html
— "accessible to the public with no API key or authentication
required"; collection is US newspaper pages published through 1963.

Live checks 2026-12-08, query `q=abraham+lincoln&fo=json&c=1&at=results,pagination`:

- Plain fetch ~14:08 UTC: **HTTP 403**.
- Live browser 14:09–14:11 UTC, incl. one reload: **HTTP 503**,
  Library of Congress "Service-Unavailable" page ("We're swamped
  and our servers are down"). No CAPTCHA/bot challenge shown.

So the JSON shape could not be re-verified today. Secondary
sources (read 2026-12-08, not LoC-official) report a 20
requests/minute JSON API limit with a 1-hour block if exceeded,
429/CAPTCHA under load, and that `at=results,pagination` trims a
very large default payload. Treat those as design assumptions to
confirm at build time, not settled facts. The official guide does
confirm: queries over 100,000 results are too big — narrow with
facets (start/end date, state, LCCN).

Useful documented params: `qs=` (words, `+`-joined), `ops=`
(PHRASE/AND/OR/`~5`/`~10` proximity), `dl=page|issue|all`,
`start_date`/`end_date`, `location_state/city/county`,
`fa=number_lccn:<lccn>`, `partof_title=`.

Mapping to the typed interface:

| Interface | loc.gov |
|---|---|
| `SearchQuery` | `qs=` from primary variant, `ops=PHRASE` for exact name, date_range → start/end_date, place → location_state only if it parses as a US state |
| `SearchResult` | newspaper page: title=paper + date, url=item/page URL, snippet=OCR excerpt if present, `source_type="primary"` for the page itself (OCR text is derivative — note in relevance_note), claim only when the snippet supports one |
| `fetch(result_id)` | item/resource JSON for the page; transcription = OCR text |
| `rate_limit_seconds()` | ≥3s (fits the reported 20/min), cache aggressively (GEN-049 cache already exists), map 403/429/503 → `AdapterRateLimited`/`AdapterBlockedError` so a LoC outage degrades to "blocked this run", never a crash or a retry storm |

## What this changes for the A/B/C decision

- Option A/C's person-search leg (WikiTree) is real and testable
  today; its cost is the two small design gaps above, not access.
- GEN-083 (newspapers) remains unblocked on paper but carries an
  availability risk the packet understated: build it
  outage-tolerant, and smoke-test one query from the owner's
  machine early in 5a. If loc.gov stays unreachable from there,
  the bulk OCR dataset path (per-batch tar.bz2, per LoC datasets
  page) is the fallback — much heavier, only worth it if Q4 says
  US newspapers are central.
- Q4 (geography/period) still decides whether GEN-083 earns its
  5 points at all; WikiTree is worldwide and does not depend on it.

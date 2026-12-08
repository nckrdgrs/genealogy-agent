# Sprint 5 decision packet — FamilySearch blocker re-checked

Prepared 2026-12-08 (America/New_York) from FamilySearch's own developer
pages, checked the same day. This packet does not change SPEC.md or
SCRUM_TODO.md and does not start Sprint 5. Owner validation of Sprint 4d
is still the immediate gate.

## Why this matters now

Sprint 5 (22 points: GEN-081/082/083/084/130/132) is recorded as
"Blocked on: FamilySearch account (SPEC §20 Q3)", with Q4
(geography/period) also open. GEN-082 assumes "person search + record
search via official API" for census and vital records. FamilySearch's
current developer documentation contradicts that assumption in three
independent ways:

1. **Production access is a business compatibility programme, not an
   account signup.** A Beta or Production API key requires a
   compatibility review; only a legal, registered business or
   non-profit is eligible for verification/listing, and solutions
   should be compatible "for commercial distribution"
   (https://developers.familysearch.org/main/docs/compatibility-review-process).
   The same page lists solutions "most likely to be rejected":
   read-only solutions with no meaningful value back to FamilySearch,
   "Personal, individual, or student academic projects", and
   "Open-source tools without a business marketing model". This
   project — personal-first, local, open-source, read-only in v1 —
   matches three of those categories.
2. **The API does not search historical records.** The compatibility
   page states plainly: "The API provides no searchability of
   historical records." So even with a production key, GEN-082 as
   written (census/vital record search) cannot be delivered through
   the official API; what it exposes is Family Tree person/
   relationship data, places, photos and stories.
3. **AI use of FamilySearch content is prohibited.** The same page:
   you may "never use FamilySearch Group data ... or any other
   content we provide ... in connection with AI. This includes
   feeding FSI Content into an AI system as input, or using it as
   training or fine-tuning data", and any AI in the solution must be
   disclosed in advance. An autonomous research agent whose LLM
   judge/scoring consumes search results is in direct tension with
   that term, local model or not.

The landing page does say API access is free "for both individuals
and organizations" (https://developers.familysearch.org/), but that
sits alongside the application/approval flow and the compatibility
requirements above; it does not remove them for production data.

Conclusion: Q3 is not "does the owner have an account?" — it is
whether to pursue a business compatibility application for an API
that still would not provide record search and whose content could
not be fed to the agent's LLM. That is a scope decision, not a
credential errand.

## What is NOT blocked

Only GEN-082 (8 of 22 points) depends on FamilySearch. The rest can
proceed once Sprint 4d is validated, subject to Q4 geography:

- GEN-081 local-files adapter (3) — no network, no decision needed.
- GEN-083 public-archives adapter (5) — Chronicling America is now
  served exclusively through the loc.gov JSON API (legacy
  chroniclingamerica API retired in 2025; Library of Congress,
  https://ask.loc.gov/dataservices/faq/436655). No key or account;
  rate-limited per IP, so the adapter must pace and cache. Useful
  only if the family focus is US newspapers (collection runs to
  1963) — that is exactly Q4.
- GEN-084 adapter registry (2), GEN-130 secrets handling (2),
  GEN-132 source terms/rate limits (2).

## Candidate replacement for GEN-082 (owner decision)

WikiTree's API is read-only, keyless for public profiles, and offers
`searchPerson` by name/dates/locations/parents plus ancestors/
relatives traversal (https://raw.githubusercontent.com/wikitree/wikitree-api/master/README.md).
Caveats to design around: it is a contributor-built shared tree, so
results are secondary evidence/hypotheses, not records; only public
profiles are visible unauthenticated; queries without an app id are
strictly rate-limited, so an app id and pacing belong in GEN-132's
terms checklist. It fits the typed adapter interface from Sprint 4d
and works worldwide, which softens (does not remove) the Q4 blocker.

## Options for the owner

A. **Split Sprint 5 (recommended).** 5a = GEN-081/083/084/130/132
   (14 points) once 4d is validated and Q4 confirms US-newspaper
   relevance; replace or defer GEN-082. Optionally add a WikiTree
   adapter story (estimate to be set by owner/backlog process) as
   the person-search source, labelled secondary.
B. **Pursue FamilySearch anyway.** Means forming/using a registered
   business or non-profit, compatibility agreements + security
   assessment + AI disclosure, redesigning so FamilySearch content
   never enters the LLM, and accepting no historical-record search.
   High effort, likely rejection on the published criteria.
C. **Manual FamilySearch path.** Use FamilySearch/Ancestry manually
   in a browser and import via GEDCOM (already the Ancestry path);
   the agent researches local files + public archives + WikiTree.
   No terms risk, no automation for that source.

## Still needed from the owner

1. Sprint 4d validation (zip delivered 2026-12-08, commit 9af5f3c0).
2. Q4: geography/period focus (decides Chronicling America's value).
3. Pick A, B, or C for GEN-082; if A, whether WikiTree is in scope.

No code was started and no backlog/spec files were edited for this
packet.

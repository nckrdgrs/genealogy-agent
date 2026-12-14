# Genealogy AI Agent

Autonomous genealogy researcher and family tree builder — Python,
local-first. It researches a family tree in the background, proposes
only well-evidenced findings, and leaves every decision to a human
reviewer.

**Status: Sprints 0–8 are built** (v1.0 prep; final acceptance on a real owner-seeded tree is the owner's gate — see `PROGRESS.md`) — skeleton/config/CLI/LLM client
(0), fact-centric tree store + hybrid sync (1), seeding + GEDCOM
import/export + golden fixture (2), citations/research log/web UI
review queue (3), planner/worker (4a), evidence scoring (4b),
duplicate detection (4c), the halftime hardening pass (4d:
LLM-boundary privacy guard, typed adapter interface, CSRF, SQLite
pragmas/indexes, config honesty — see `HALFTIME_EVALUATION.md`),
real source adapters (5a: local files, WikiTree, Chronicling
America, behind a many-provider registry; FamilySearch deferred —
see `SPRINT5_DECISION_PACKET.md`), terminal logging verbosity
(5a.2), execution modes/reports/backup (6), and the D7
architecture seam + skills file + guarded tools + structured
pipeline (7a), tool-calling + hybrid + the D7 comparison
harness (7b), and hardening (8: hybrid default, privacy audit,
GEDCOM warning aggregation, docs). `genealogy status` says which sources and which
LLM architecture are configured vs implemented. The full design
is in `SPEC.md` (v1.0 draft); built/verified detail is in `PROGRESS.md`.

## First run

```bash
git clone <your-repo-url> genealogy-agent
cd genealogy-agent

python3 -m venv .venv   # Python 3.11+
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp config.example.yaml config.yaml   # edit thresholds / strategy if you like
cp .env.example .env                 # only if you need a remote LLM key
# Windows: copy config.example.yaml config.yaml  (and .env likewise)

genealogy status
```

Expected: `Tree: no tree seeded yet`, plus the configured strategy,
scoring, sources, and LLM architecture (`hybrid`, the shipped
default). That is the correct result before seeding (see below).

## Configure the model (environment variables, not in config)

The model and endpoint are set with environment variables, documented
in `.env.example`. Copy it and fill in your values:

```bash
cp .env.example .env
```

```dotenv
GENEALOGY_LLM_PROVIDER=ollama
GENEALOGY_LLM_BASE_URL=http://localhost:11434/v1
GENEALOGY_LLM_MODEL=llama3.1:8b   # <-- your model here
GENEALOGY_LLM_TEMPERATURE=0.2
GENEALOGY_LLM_MAX_TOKENS=1024
GENEALOGY_LLM_TIMEOUT_SECONDS=60
GENEALOGY_LLM_MAX_RETRIES=2
```

Precedence: an explicitly passed config beats environment variables,
environment variables beat the code defaults in
`genealogy_agent/llm/config.py` (`DEFAULT_LLM_CONFIG`), and real
environment variables beat values in the `.env` file. The model is
never in `config.yaml`.

The shipped default is a placeholder (`model="change-me"`) on purpose:
**no real model has been picked for you.** Pick one — a local
Ollama / LM Studio model, or a remote OpenAI-compatible endpoint —
then verify it:

```bash
genealogy llm-smoke
```

It makes one small call and prints the reply. If the endpoint is
unreachable it says so and exits non-zero. A remote endpoint needs
its key in `.env` as `GENEALOGY_LLM_API_KEY`; local endpoints need
no key. Keys are never hard-coded and never logged. `.env` is
git-ignored; never commit it.

## Tree store (Sprint 1)

The store lives in `genealogy_agent/tree/` (`store.py`, `models.py`,
`sync.py`, `gedcom_io.py`, `privacy.py`, `dates.py`, `places.py`) and
`genealogy_agent/evidence/vault.py`. Key rules, all decided in Sprint 1
and documented in those modules' docstrings (the owner may correct them):

- **Fact-centric (D2):** a person row holds identity only — no dates.
  Every fact is a claim row with source, confidence, and status
  (`proposed / approved / rejected / preferred`). Conflicting claims
  coexist. Preferred claim per (subject, type): highest confidence,
  then most recently created, then smallest id.
- **Uncertain dates:** `abt / bef / aft / range / Q1 1871` parse to a
  normalised form plus earliest/latest bounds; raw text is always kept.
  `abt` spans ±2 years (documented v1 convention).
- **Hybrid sync (D1):** SQLite is the working store; `data/tree.json`
  is the full canonical copy (every table, every claim status) and
  `data/tree.ged` is the privacy-filtered GEDCOM 7 export view. Files
  are written after every approved change. On divergence the newer
  approved-change timestamp wins (then higher revision, then content
  hash); both-sides-changed resolves to SQLite, and every resolution
  is logged. A file-only rebuild reproduces the same
  persons/claims/citations.
- **Evidence vault:** files are copied into `data/evidence/` (never
  modified), stored content-addressed by SHA-256, and hash-verified on
  every read.
- **Privacy:** `privacy.include_living` in config defaults to
  **true** (owner decision 2026-12-13): living persons are shown,
  exported, researched, and sent to adapters/the LLM like anyone
  else — your tree, your machine, your local model. Set it to
  `false` to restore the guardrails: born <110 years ago with no
  death date (or no known birth year) = possibly living = private,
  excluded from exports/reports/UI and never sent to an adapter
  or the LLM. Do that before using a remote LLM endpoint or
  sharing exports.

## Back up and export

```bash
genealogy backup                    # timestamped copy under data/backups/
genealogy backup --out /path/to/dir
genealogy export --format gedcom --out tree.ged   # living included (config default)
genealogy export --format json --out tree.json    # full canonical copy
# With privacy.include_living: false, GEDCOM excludes living persons
# and JSON export refuses unless --include-living is passed.
genealogy status                    # tree stats, queue depth, sync status
```

Backup copies the whole data dir (SQLite + canonical files +
evidence) to a timestamped folder with a `manifest.json` of
per-file SHA-256 hashes, verified after copying. It never
deletes anything. **Restore:** stop the daemon and web UI, rename
the current data dir out of the way (keep it until the restore
checks out), copy the backup folder's contents into a fresh data
dir, then run `genealogy status` and check the counts/sync state
before deleting the old copy.

## Set the starting person, then run

Seed the tree from what you know, or from an existing GEDCOM:

```bash
genealogy seed --interactive        # prompts for you, parents, grandparents
genealogy seed --file seed.json     # same, from a JSON file (see below)
genealogy import-gedcom --file tree.ged
genealogy status                    # tree stats, queue depth, last run
genealogy scan-gaps                 # open one task per gap (idempotent)
genealogy plan                      # planner order + distance + decayed priority
genealogy run-once                  # one research sprint (shared runner)
```

Seeded facts are approved claims cited to "User-supplied facts"
(run 0, `seed-0`). Nothing is guessed: a blank answer stays
unknown. Seeding only works into an empty tree — to add to an
existing tree, import instead. After seeding, set the root person's
id as `tree.root_person_id` in `config.yaml`.

`seed.json` shape:

```json
{
  "root_key": "root",
  "persons": [
    {"key": "root", "given_names": "Ada", "surname": "Hawthorne",
     "sex": "F", "birth_date": "1912", "birth_place": "Millbrook",
     "father_key": "father", "mother_key": "mother"},
    {"key": "father", "given_names": "Samuel", "surname": "Hawthorne",
     "sex": "M", "birth_date": "1880"}
  ]
}
```

Dates use the same uncertain-date words as everywhere else
(`abt 1842`, `bef 1900`, `Q1 1871`). `father_key` / `mother_key` /
`spouse_key` link people; families are derived from those links.

## Importing a GEDCOM (incl. Ancestry)

```bash
genealogy import-gedcom --file tree.ged
genealogy undo-import <run_id>      # reverses that one import
genealogy import-files note.txt census.csv scan.jpg   # local evidence
```

GEDCOM 7 imports fully; GEDCOM 5.5.1 imports best-effort.
Import warnings are aggregated by tag with counts (Sprint 8):
metadata with no claim data (`CHAN`, `RIN`, `_TREE`, submitter
records…) is counted in one summary line; data-bearing tags the
importer does not map (`OBJE` media links, `ASSO`, unknown custom
tags) warn as dropped, also aggregated — never one line per
occurrence. `_UID`/`_APID`/`_FSFTID`/`REFN` are kept as external
ids, `ALIA`/`NICK` as name variants, `_MILT` and recognised
`EVEN`/`FACT` types as claims. A UTF-8 BOM is tolerated. Imported facts start as **proposed**
claims (confidence 50, "imported, unverified") — including Ancestry
facts — and are always cited, so their origin is traceable. They
become tree facts only when approved. Re-importing the same file
adds nothing (persons/families/claims are deduped). Undo deletes
exactly what that import created; anything later work attached new
facts to is left in place and reported.

**Ancestry.com export steps** (no login or scraping by the agent —
you download the file yourself):

1. In Ancestry, open your tree → Tree Settings → "Download your
   GEDCOM file" (under "Manage your tree").
2. Save the `.ged` file, then run
   `genealogy import-gedcom --file <that file>`.
3. The import is detected as Ancestry automatically (header +
   `_APID` tags): facts are labelled with source Ancestry, Ancestry
   person ids are kept as external ids, and every fact stays
   proposed until it passes the same evidence check as any other
   claim.

Local files (`.ged .csv .pdf .jpg .png .tiff .txt .md`) are hashed
and copied into the evidence vault; text files are transcribed
verbatim plus a normalised extraction (both kept, method labelled);
binary files have no text extraction in v1 — add a manual
transcription if needed. A `.ged` given to `import-files` is routed
to the GEDCOM import. Every file import is reversible via its run
id (`genealogy undo-import <run_id>`).

## Web UI — review queue (Sprint 3, D9)

The primary review interface is a local web UI:

```bash
genealogy webui            # http://127.0.0.1:8000/queue
genealogy webui --port 8123
```

It binds **127.0.0.1 only** — never `0.0.0.0`. There is no login in
v1: anyone on this machine can reach it, no one else can. The port
is `webui.port` in `config.yaml` (default 8000); the host is not
configurable, by design.

Pages:

- **Review queue** (`/queue`) — pending proposals with person,
  proposed change (diff), evidence links, confidence + score
  breakdown, conflicts, and distance from approved evidence (D10).
  Filter by status, person, or minimum confidence. Review forms
  take `approve`, `reject`, `approve_with_edit`, `merge_duplicate`,
  `keep_separate`, or `defer` — each with a reason, kept on the
  proposal. Rejected proposals are never re-proposed.
- **Person** (`/person/<id>`) — claims with status, source,
  confidence, and evidence links. Read-only: facts are never edited
  directly here; edits go through proposals.
- **Tree** (`/tree`) — read-only overview of persons.
- **Conflicts** (`/conflicts`) — direct contradictions, side by side.
  Any finding touching a contradicted fact is forced to Propose,
  regardless of score.
- **Research log** (`/log?person=<id>` or `?claim=<id>`) — what was
  searched, found, and rejected, and why; `?format=md` downloads it
  as Markdown. Negative searches are logged with the exact query
  and date range.
- **Audit log** (`/audit`) — every tree change with before/after
  data, and an Undo button per entry. The revert itself is logged.

The same review actions exist on the CLI: `genealogy review`
lists pending proposals, `genealogy review approve|reject|defer|
merge|keep-separate|edit <id> --note "..."`, `genealogy person <id>`,
`genealogy queue`, `genealogy conflicts`, `genealogy claims
[--person <id>] [--status S] [--type T] [--json]` (list claims
with ids — the discovery step for citations), `genealogy
citations --claim <id>`, `genealogy unsourced`, `genealogy log
--person <id> | --claim <id>`, `genealogy undo-audit <audit_id>`.

Living persons are shown in the UI by default
(`privacy.include_living: true`). With it false, possibly-living
persons are hidden unless `?include_living=1` is passed.

## Research engine — planner & worker (Sprint 4a)

The queue holds one task per gap (`missing_event`, `unsourced_fact`,
`brick_wall`, `conflict`, `duplicate_review`, `place_standardise`,
`source_check`), persisted in SQLite with status open / in_progress /
done / parked / blocked. `genealogy scan-gaps` finds the gaps;
`genealogy plan` shows the planner's order with the D10 distance and
decayed priority of each task; `genealogy run-once` works the top
task(s) with the bounded worker.

- **Planner (D4):** all three strategies implement one interface,
  chosen by `research.strategy` in config. Default is `priority`
  (decided Sprint 4, GEN-046): SPEC §10.1 already defines the
  priority order (conflicts first, closest generations, easiest
  wins); the agreed D7 test plan fixes `priority` for the
  architecture experiment; and G1 "all lines equally" is served by
  the priority scorer's generation-closeness weighting plus D10
  decay, while plain BFS would work conflicts and brick walls last.
  `bfs` (generation by generation) and `dfs` (one line down, then
  the next) stay available in config. An invalid value fails fast.
- **Decay (D10):** priority is `base * (decay ^ distance)`, distance
  being tree steps to the nearest person with user-approved
  evidence (`research.evidence_decay_per_step`, default 0.85).
  Beyond `research.max_steps_from_approved_evidence` (default 3)
  a task is parked, not deleted; approving closer evidence
  re-opens it on the next plan.
- **Worker (GEN-048/050):** bounded — max 5 searches, 10 LLM calls,
  10 wall-clock minutes per task; exceeding a bound parks the task.
  Hypotheses (1–3 per task) are logged before searching; a
  contradicted hypothesis is never re-searched blindly. Findings
  are written incrementally; a crash leaves the task `in_progress`
  and the next run resumes it without duplicating findings or
  proposals. A hypothesis with no new information after
  `max_attempts_per_hypothesis` (default 3) attempts parks its task
  with a "next try when…" note. Findings are scored (see below)
  and acted on by band: medium/high go to the review queue as
  proposals, high auto-adds only when auto-add is explicitly
  enabled (OFF by default). With `privacy.include_living: false`
  the worker never sends living-person data to an adapter.
- **Cache & rate limiting (GEN-049/132):** cache key is the full
  structured query (including date range) + adapter; remote
  providers reuse a cached answer for `cache_ttl_days` (default
  7), local files never (imports change the vault). Requests are
  paced per provider (`rate_limit_seconds`), with exponential
  back-off on 429/5xx honouring `Retry-After`; a blocked or
  erroring provider is logged and skipped for the run, never
  retried aggressively.

`run-once` searches the enabled providers below; the LLM judge
runs only when a real model is configured, otherwise results are
recorded as leads. Approved proposals land with their citation
attached (source, URL, quote — and the exact vault evidence for
local documents).

## Source providers (Sprint 5a)

Full per-provider detail (capabilities, pacing, evidence
strength, how to add one): [`docs/SOURCE_GUIDE.md`](docs/SOURCE_GUIDE.md).
For your own manual research alongside the agent's log:
[`docs/RESEARCH_LOG_TEMPLATE.md`](docs/RESEARCH_LOG_TEMPLATE.md).

Providers are config-driven and aggregable: `sources.<name>` in
`config.yaml` carries `enabled`, `rate_limit_seconds`,
`timeout_seconds`, `cache_ttl_days`, `credential_env` (the NAME
of the env var holding a secret — never the value; GEN-130), and
provider `options`. A disabled provider is never queried. Adding
a provider is a new adapter class + a config block; the worker
does not change. Built-in providers, in search order:

| Provider | What | Terms / pacing (GEN-132 checklist) |
|---|---|---|
| `local_files` | Your evidence vault / imported documents, searched by name/date/place | No network, no pacing, same-day cache only; citations point at the stored, hash-verified file |
| `wikitree` | WikiTree shared tree, `searchPerson` + profile/ancestors/relatives | Read-only, keyless, public profiles only; self-chosen `appId` identifier (config or `GENEALOGY_WIKITREE_APP_ID`), ≥2 s pacing, 7-day cache; **secondary evidence** (contributor tree, not records) in scoring and UI |
| `public_archives` | Chronicling America newspapers via the loc.gov JSON API (through 1963) | Keyless; reported 20 requests/minute JSON limit, so ≥3 s pacing + 7-day cache + trimmed payloads; 403/429/503 = logged and skipped; **secondary/newspaper evidence**, a mention corroborates, it does not prove an event |
| `familysearch` | — | **Deferred** (2026-12-08): production access needs compatibility review for a registered business, the API has no historical-record search, and its content may not be used with AI. See `SPRINT5_DECISION_PACKET.md`. Enabling it only logs a warning |
| `mock` | Canned adapter for tests/demos | Local only, never on by default |

Privacy: with `privacy.include_living: false`, adapters are
never queried about possibly-living persons and queries carry
only non-living names/relatives. With the default true, living
relatives may be named in queries — that data leaves the machine
to the enabled providers, so disable providers or set the flag
false if that matters. Credentials are env-only, never logged,
and log redaction covers any env var whose name looks like a
credential.

## Evidence scoring (Sprint 4b, D6)

Every judged result is scored by the configured D6 scorer
(`scoring.method` in config: `weighted` | `bayesian` | `both`).
The scorers are deterministic rules and Bayesian math only — the
LLM judge decides *whether* a record supports a hypothesis, the
scorer decides *how much* that support is worth. LLM-assigned
scoring is not the driver. Every scored finding keeps its full
breakdown in storage (`genealogy score --finding <id>` shows it,
and the review queue shows the score, band, and breakdown).

- **Weighted (GEN-060):** six factors, each normalised to 0–100
  and combined by `scoring.weights` (defaults: source type 25,
  independence 20, directness 20, consistency 15, informant
  quality 10, corroboration 10). Primary sources score 100,
  derivative 60, authored 35; independence counts agreeing
  sources (1 → 40, 2 → 75, 3+ → 100); directness, consistency,
  and corroboration (date / place / relative signals) are derived
  from the record and the hypothesis.
- **Bayesian (GEN-061):** prior `scoring.bayesian_prior`
  (default 0.5) updated by one likelihood ratio per independent
  source: primary 4.0, derivative 2.0, authored 1.5, times 1.5
  when the record names the person directly (0.75 when indirect);
  a contradicting item uses 0.25. The stored breakdown keeps the
  prior, every update, and the posterior.
- **Both-mode (GEN-062):** the weighted score is the auditable
  base; the Bayesian posterior is the corroboration update. The
  final score is the weighted score, unless the Bayesian score is
  lower by more than `scoring.both_mode_divergence` (default 20
  points) — then the finding is capped at the Bayesian score and
  the breakdown records `bayesian_cap`. Corroboration can only
  temper the base when the evidence does not cohere; it never
  silently inflates it. Both breakdowns are stored.
- **Bands (GEN-063):** high ≥ 85, medium ≥ 60, lead ≥ 40, discard
  below 40 (thresholds are `research.auto_add_threshold`,
  `research.propose_threshold`, `research.lead_threshold`, all
  config). High proposes — or auto-adds, but only when
  `research.auto_add_enabled` is explicitly turned on (it is OFF
  by default and stays off); medium proposes; lead is kept as a
  lead; discard is recorded and logged, never proposed. A
  contradicting record is always recorded as disproven, whatever
  its score.

## Duplicate detection (Sprint 4c, D5)

The gap scan finds candidate duplicate pairs and opens one
`duplicate_review` task per pair (`genealogy duplicates` lists
them). Detection follows `duplicates.method` in config
(`fuzzy` | `llm` | `both`, default `both`):

- **Blocking + fuzzy scoring (GEN-070):** candidates share a
  surname (or Soundex code) and birth years within
  `duplicates.birth_year_window` (default 10 years). Each pair is
  scored 0–100 on four factors — name (Jaro-Winkler, best across
  name variants, weight 40), dates (birth/death year ranges, with
  `abt` tolerance from the date parser, weight 30), places
  (token overlap, weight 15), relatives (shared family-member
  names, weight 15) — and the full breakdown is stored with the
  pair. Pairs at or above `duplicates.review_threshold` (default
  60) are listed; nothing is ever auto-merged below
  `duplicates.merge_threshold` (default 85).
- **LLM judge (GEN-071):** in `llm` and `both` modes the judge
  receives both records (names, dates, places, relatives,
  sources) plus the fuzzy breakdown and returns `same` /
  `different` + justification as JSON (Pydantic-validated). The
  prompt is versioned (`v1`); the verdict, justification, and
  prompt version are stored with the pair. A judge failure never
  drops a pair silently — the fuzzy score stands and a human
  still reviews it. In `both` mode a `different` verdict drops
  the pair; in `llm` mode the judge is the decision-maker.
- **Merge / keep-separate (GEN-073):** the worker proposes a
  merge for a surviving pair, or auto-merges it — but only when
  the score is at or above the merge threshold **and** auto-add
  is explicitly enabled (the Sprint 4b rule, mirrored here; OFF
  by default). Merging keeps both claim sets, re-points family
  memberships, external ids, and name variants, and keeps the
  removed name as an `aka`. A merge is undoable from the audit
  log (`genealogy undo-audit <id>` restores the pre-merge state).
  `keep_separate` records the pair and the reason, so the pair is
  never re-proposed — by the gap scan, the worker, or a new
  proposal.
- **Privacy at the judge (GEN-153):** with
  `privacy.include_living: false`, if either side of a pair — or
  any relative named in either record — is possibly living, the
  judge refuses before any prompt is built. With the default
  true, living pairs are judged like any other. Duplicate tasks are also
  score-scaled in the planner (GEN-155,
  `duplicates.task_priority_base` / `task_priority_per_point`)
  so sibling/spouse pairs cannot starve missing-event research.

## Golden fixture family (for testing, Sprint 7 / D7)

`tests/fixtures/golden_family.ged` is a synthetic 4-generation
family (~30 people, the Hawthornes of Millbrook, Alder County —
invented people, places, and dates, no real data) with census and
birth records, plus one planted distractor: a second Thomas
Hawthorne, born 1845 in Cedar County, who must never be merged
with the real Thomas (born 1842, Millbrook). Build it in code with
`genealogy_agent.tree.fixture.build_golden_fixture(store)`; the D7
test plan (`D7_TEST_PLAN.md`) runs its tasks against it.

## LLM architectures (D7, Sprints 7a/7b)

D7 was decided 2026-12-08: **all three** LLM architectures —
tool-calling, structured pipeline, hybrid — behind one shared
interface, selected at runtime by `llm.architecture` in
`config.yaml` (the same pattern as traversal/scoring/duplicates).
All three are implemented (7b). The shipped default is
`hybrid` — the owner chose it directly on 2026-12-08
(Sprint 8), not from harness evidence. Architecture quality
is model-dependent, so the comparison harness remains
available to re-check the choice against your configured
model; no default was ever baked in from fake-model runs.

- `test` — the legacy worker (deterministic search + LLM judge),
  unchanged, retained as a fourth selectable option.
- `pipeline` — structured pipeline: fixed steps, code controls
  flow, the LLM returns Pydantic-validated JSON at the
  extraction step (invalid → retry once → lead, never a guess).
- `tool-calling` — the LLM decides each tool call in a bounded
  loop (skills file as system prompt; malformed/unknown calls
  are reported back to the model; repeated identical calls
  stop the loop and park the task).
- `hybrid` (**default**) — tool-calling only for planning the next research
  step (inspect/search/duplicate-check); extraction, scoring,
  and proposing are the pipeline's fixed steps.

Comparing architectures (GEN-097):

```bash
genealogy d7-harness --fake --repeats 1 --no-smoke   # smoke only
genealogy d7-harness                                # your model:
# 1 unscored smoke repeat + 3 scored repeats, T1-T8 x 3
# architectures, report + JSON sidecar written
genealogy d7-harness --apply-default   # optional, explicit:
# after a real-model run, write the recommended architecture
# into config llm.architecture (refused for --fake runs)
```

The harness applies the pre-registered decision rule
(eliminate ≥1 false merge or hallucinated fact; rank by
correct facts, auditability, LLM calls/task; ≥2-fact lead or
tie) and recommends a default; it never changes config unless
`--apply-default` is given.

All architectures share the skills file
(`skills/genealogy-research/SKILL.md`, versioned, loaded as the
system prompt — edit it to change procedure without code) and
the same eight guarded tools (`search_source`, `fetch_evidence`,
`extract_fields`, `score_evidence`, `propose_claim`,
`check_duplicate`, `get_person`, `get_evidence_state`). The
guardrails live in the tool layer, so no architecture can bypass
them: possibly-living people are blocked/redacted when
`privacy.include_living` is false, per-task
search/LLM/wall-clock budgets are enforced, every tool call is
audit-logged, scores come only from the deterministic scorer,
and `propose_claim` only ever opens a human-review proposal for
a claim that cites a fetched source document and verifies
against it (the LLM is never a source of fact, GEN-098). The
D7 architectures never auto-add or auto-merge, even if
`research.auto_add_enabled` is on; the legacy `test` worker
keeps the old auto-add behaviour.

## Execution modes, reports & backup (Sprint 6)

Daemon, cron, and manual all call one shared runner (GEN-100):
scan → plan → work up to `execution.max_tasks_per_sprint` tasks
within `execution.max_sprint_minutes` → report. Canonical-file
writes are coalesced to one flush per sprint; provider pacing is
reserved in SQLite, so concurrent daemon/manual/cron processes
share one rate limit. Every sprint writes
`logs/runs/<run_id>/report.md` (tasks, findings, proposals,
auto-adds, errors, next tasks) — also listed at `/runs` in the
web UI, where a sprint can be triggered manually.

```bash
genealogy daemon install   # Linux/systemd: write user unit (no enable/start)
genealogy daemon enable    # Linux/systemd: autostart at login (no start now)
genealogy daemon disable   # Linux/systemd: no autostart (does not stop it)
genealogy daemon uninstall # Linux/systemd: stop+disable, remove unit
genealogy daemon start     # detached, single-instance (lockfile)
genealogy daemon status    # running? pid? service installed/enabled?
genealogy daemon stop      # graceful stop-file, then signal
genealogy claims [--person <id>] [--status S] [--type T] [--json]
genealogy run-once [--max-tasks N] [--task ID] [--json]   # cron entry
genealogy manual [--max-tasks N] [--task ID] [--json]     # by hand
genealogy report [--out family.md] [--include-living]     # family report
genealogy queue [--status open] [--parked] [--blocked] [--json]
genealogy person <id> [--json]
genealogy search "Thomas Hawthorne" --born 1840-1850 --place Millbrook [--json]
```

Daemon schedule is config: `execution.interval_hours` (default
6), `execution.quiet_hours` (default `22:00-06:00` local, `"off"`
disables), sprint caps above. `start` spawns a detached
`python -m genealogy_agent daemon run` holding
`logs/daemon.lock`, publishing `logs/daemon.pid`, logging to
`logs/daemon.log`. A crashed daemon's stale pidfile is detected
and replaced on the next start; in-progress tasks resume.

**Service management is Linux/systemd-only** (owner decision
2026-12-13; no Windows Task Scheduler / launchd support — on
other platforms install/enable/disable/uninstall say so clearly,
and manual/cron `run-once` remains available). On Linux,
`daemon install` writes
`~/.config/systemd/user/genealogy-agent.service` (idempotent,
does not enable or start), `daemon enable`/`disable` toggle
autostart at login without starting/stopping now, and
`daemon uninstall` stops, disables, and removes the unit. A
user service runs while you are logged in; for start-at-boot
without login, run `loginctl enable-linger $USER` yourself.
Without the service there is no auto-restart after a reboot.

Scheduler examples (run-once instead of the daemon):

```cron
# cron: every 6 hours, from the project directory
0 */6 * * * cd /path/to/genealogy-agent && .venv/bin/genealogy -q run-once >> logs/cron.log 2>&1
```

```ini
# systemd user service + timer (genealogy-run.service)
[Unit]
Description=Genealogy research sprint
[Service]
WorkingDirectory=/path/to/genealogy-agent
ExecStart=/path/to/genealogy-agent/.venv/bin/genealogy -q run-once
# genealogy-run.timer: OnCalendar=*-*-* 00,06,12,18:00, Persistent=true
```

```powershell
# Windows Task Scheduler: create a task running, every 6 hours,
#   Program: C:\path\to\genealogy-agent\.venv\Scripts\genealogy.exe
#   Arguments: -q run-once
#   Start in: C:\path\to\genealogy-agent
```

The family report is Markdown (people + approved facts,
families, research-log summary, source list); living persons
are included unless `privacy.include_living` is false (then
`--include-living` opts back in). No PDF in v1.

## Terminal logging verbosity (Sprint 5a.2)

Log output also goes to the terminal, at a verbosity you control
in `config.yaml`:

```yaml
logging:
  console_level: INFO   # DEBUG | INFO | WARNING | ERROR | CRITICAL | OFF
```

- Default `INFO`. Levels are case-insensitive; an invalid value
  fails fast at startup naming the key. `OFF` restores the old
  file-only behaviour.
- Console logs go to **stderr**, never stdout, so
  `genealogy status --json` and exports stay machine-clean.
  Format is compact: `HH:MM:SS LEVEL logger: message`.
- File logging is unchanged whatever this is set to:
  `logs/agent.log` (rotating) and `logs/runs/<run_id>/run.log`
  keep the full timestamp + run-id format at INFO. Console
  `DEBUG` does not leak into the files, and console `WARNING`
  does not suppress file INFO. Secret redaction applies to the
  terminal exactly as it does to the files.
- Per-run override flags (app-level, before the subcommand):
  `genealogy -v status` logs at DEBUG for that run;
  `genealogy -q run-once` logs at WARNING. They override the
  config value for that run only; using both together is an
  error. `genealogy status` shows the effective console level.
- **Every command narrates what it is doing** at that verbosity
  (Sprint 10, GEN-172): at `INFO` each command logs its steps
  with counts as it works (e.g. `scan-gaps` reports persons
  examined, gaps by type, tasks created; `run-once` reports
  each task as it starts/finishes) — no silent multi-second
  work. At `DEBUG` (`-v`) you also get per-item detail (per
  person scanned, per task planned, per claim listed). At
  `WARNING` (`-q`) only warnings/errors appear on stderr, plus
  the command's final result on stdout. `--json` output stays
  pure JSON on stdout at every level.

### Parked / blocked tasks (Sprint 10, GEN-173)

`genealogy queue --parked` and `genealogy queue --blocked`
(both flags together list both; `--status parked|blocked`
shows the same detail) list each waiting task with its type,
person, **reason** (budget bound reached, evidence-distance
limit, endpoint failure, living guard with
`privacy.include_living: false`, duplicate awaiting review,
…), since when, attempt count, next retry/eligible time where
one is known, and its hypothesis. `--json` gives the same rows
machine-readably. The reason/since/next-retry are recorded on
the task when it is parked/blocked (migration 007); tasks
parked before that fall back to the `[parked: ...]` due-note
suffix. `genealogy status` shows parked/blocked counts, and
the web UI `/queue` page lists them too.

## Layout

```
genealogy-agent/
  SPEC.md / SCRUM_TODO.md / D7_TEST_PLAN.md   # design + backlog + D7 test plan
  config.yaml / config.example.yaml          # behaviour config (Pydantic-validated)
  .env.example                                # secrets template (dummy values only)
  skills/genealogy-research/SKILL.md  # versioned skills file (GEN-092)
  docs/           # SOURCE_GUIDE.md + RESEARCH_LOG_TEMPLATE.md (GEN-151)
  genealogy_agent/
    cli.py        # `genealogy` entry point
    config.py     # config.yaml loader
    logging_setup.py  # rotating logs/agent.log + logs/runs/<run_id>/
                      # + terminal handler on stderr (GEN-164)
    llm/
      config.py   # <-- MODEL + ENDPOINT: env vars (GENEALOGY_LLM_*),
                  #     falling back to the code default (placeholder)
      client.py   # LLMClient protocol + OpenAI-compatible adapter
    architectures/  # D7 seam, skills, verifier, pipeline (7a);
                    # tool-calling, hybrid, harness (7b)
    tools/        # Sprint 7a: eight shared guarded tools (GEN-093)
    tree/         # store, sync, GEDCOM, privacy, dates, seed, import,
                  # file import, golden fixture (Sprints 1–2);
                  # citations, research log, conflicts, distance,
                  # review service (Sprint 3)
    runner/       # shared runner, daemon + systemd service, reports
    research/     # Sprint 4a: queue, hypotheses, variants, planner,
                  # adapters (typed interface), cache/rate limit,
                  # worker; 4b scoring; 4c duplicates; 5a registry
                  # + local_files/wikitree/chronicling adapters
    webui/        # Sprint 3: FastAPI review UI (localhost only)
    evidence/     # Sprint 1: evidence vault (hash-verified file store)
  tests/          # pytest suite (mock LLM + mock HTTP only)
  tests/fixtures/ # golden fixture GEDCOM (GEN-140)
  data/ logs/     # runtime data, git-ignored, created on first run
```

Behaviour (thresholds, strategy, schedule, sources) is configured in
`config.yaml`; the model is configured with environment variables
(see above). That separation is intentional (SPEC §9, §15).

Key defaults: LLM architecture `hybrid` (owner-chosen 2026-12-08),
research strategy `priority`, scoring `weighted`,
duplicates `both` (fuzzy filter + LLM judge), execution `daemon`,
4 generations (G1), D10 decay 0.85/step with a 3-step limit, and
**auto-add OFF** until you have reviewed a batch of proposals and
turn it on in `config.yaml`.

## Development

```bash
pytest            # tests (no network, no real LLM, no real credentials)
ruff check .      # lint
mypy --strict genealogy_agent   # strict type checking (the real gate)

# Scale/perf smoke test (~2,000-person tree, GEN-161; skipped by default):
GENEALOGY_RUN_PERF=1 pytest tests/test_perf_scale.py -s -q
```

## Privacy

All tree data, evidence, logs, and config live on your machine by
default. `privacy.include_living` defaults to **true** (owner
decision 2026-12-13): living persons are visible and operable
everywhere, including adapter queries and LLM prompts. Set it to
`false` and possibly-living persons become private again —
excluded from exports and the UI unless you explicitly opt in,
never sent to a source adapter, and never sent to the LLM
endpoint (the judges refuse, GEN-153). No data leaves the machine
except to a source adapter you explicitly enable, or to the LLM
endpoint you configure — with include_living true, that data can
include living relatives, so choose providers/model accordingly. The web
UI binds 127.0.0.1 only and its forms carry a per-session CSRF
token (GEN-158). Audit history lives in the `audit_log` table —
the one authoritative audit system (GEN-159). No secrets in code,
logs, or git.

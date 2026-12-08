#!/usr/bin/env bash
# ms-validator.sh — quick real-use-case checks for the genealogy agent.
#
# Runs the checks that matter on a real checkout, fast, and reports a
# per-step PASS / FAIL / SKIP summary. Nothing here touches your real
# tree: the seed / import / export demo runs in an isolated dir under
# .validator-work/ (see below), never in /tmp, and nothing is deleted
# when the script exits — the demo tree and logs stay there for
# inspection until the next run rebuilds them.
#
# Usage:
#   ./ms-validator.sh [--all] [--with-seed] [--with-webui]
#                     [--fresh] [--no-install] [--skip-tests] [--skip-llm]
#                     [--setup-env] [--port N] [--dir PATH]
#
# The venv lives at the hardcoded VENV_DIR path near the top of this
# file — update that one line when you move to a new milestone folder.
#
#   --all         run everything below (seed demo + web UI checks)
#   --with-seed   seed a synthetic demo tree, import the golden fixture,
#                 export it back (all in a temp dir)
#   --with-webui  start the UI on localhost, check /queue /tree /conflicts
#   --fresh       recreate the venv from scratch
#   --no-install  skip pip install (assumes the venv is already set up)
#   --skip-tests  skip pytest
#   --skip-llm    skip llm-smoke
#   --setup-env   copy .env.example to .env if .env does not exist yet
#   --port N      web UI port for --with-webui (default: 8469)
#   --dir PATH    project directory (default: this script's directory)
#
# Default run (no flags): install, status, pytest, llm-smoke.
# llm-smoke is reported as SKIP, not FAIL, while the model is still the
# 'change-me' placeholder — set GENEALOGY_LLM_MODEL (in .env or the
# environment) to run it for real.
#
# Exit code: 0 when every run step passed or was skipped, 1 otherwise.
#
# Venv location (hardcoded): the venv lives at this exact path. Update
# this one line when you move to a new milestone folder.
# VENV_DIR="/mnt/MyFiles/1.Code/1.Projects/0.Active/Auto-Genealogy/Milestones/sprint3/genealogy-agent/.venv"
VENV_DIR="/mnt/MyFiles/1.Code/1.Projects/0.Active/Auto-Genealogy/Milestones/.venv"
set -uo pipefail

# ---------------------------------------------------------------- options
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo $PROJECT_DIR
PORT=8469
FRESH=0 NO_INSTALL=1 SKIP_TESTS=0 SKIP_LLM=0 SETUP_ENV=0
WITH_SEED=0 WITH_WEBUI=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --all)        WITH_SEED=1; WITH_WEBUI=1 ;;
        --with-seed)  WITH_SEED=1 ;;
        --with-webui) WITH_WEBUI=1 ;;
        --fresh)      FRESH=1 ;;
        --no-install) NO_INSTALL=1 ;;
        --skip-tests) SKIP_TESTS=1 ;;
        --skip-llm)   SKIP_LLM=1 ;;
        --setup-env)  SETUP_ENV=1 ;;
        --port)       PORT="$2"; shift ;;
        --dir)        PROJECT_DIR="$(cd "$2" && pwd)"; shift ;;
        --help|-h)    sed -n '2,32p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *)            echo "Unknown option: $1 (see --help)"; exit 2 ;;
    esac
    shift
done

cd "$PROJECT_DIR" || exit 2
VENV="$VENV_DIR"
GENEALOGY="$VENV/bin/genealogy"

# ---------------------------------------------------------------- helpers
PASS=0; FAIL=0; SKIPPED=0
declare -a RESULTS=()

say()  { printf '%s\n' "$*"; }
ok()   { printf '\033[32mPASS\033[0m  %s\n' "$*"; }
bad()  { printf '\033[31mFAIL\033[0m  %s\n' "$*"; }
skip() { printf '\033[33mSKIP\033[0m  %s\n' "$*"; }

# step <name> <command...>: run it, record PASS/FAIL, keep going.
step() {
    local name="$1"; shift
    say "--- $name"
    if "$@" >"$WORK_LOG" 2>&1; then
        ok "$name"; RESULTS+=("PASS  $name"); PASS=$((PASS + 1))
    else
        bad "$name (see $WORK_LOG)"; RESULTS+=("FAIL  $name"); FAIL=$((FAIL + 1))
        return 1
    fi
}

# Run artifacts live here, next to this script — never in /tmp, and
# never deleted when the script exits:
#   .validator-work/last-run.log   output of the most recent step
#   .validator-work/demo-tree/     the seeded + imported demo tree
#   .validator-work/demo-tree/webui.log (or last-run.log.webui)
# The demo tree is rebuilt at the start of each --with-seed run, so
# re-runs still work (seed refuses a non-empty tree).
WORK_DIR="$PROJECT_DIR/.validator-work"
mkdir -p "$WORK_DIR"
WORK_LOG="$WORK_DIR/last-run.log"

# ---------------------------------------------------------------- python
PY="$(command -v python3.12 || command -v python3)"
[[ -z "$PY" ]] && { bad "no python3 found"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' \
    || { bad "$PY is older than Python 3.12"; exit 1; }

# ---------------------------------------------------------------- venv
if [[ "$FRESH" -eq 1 ]]; then
    say "--- recreating venv"
    rm -rf "$VENV"
fi
if [[ ! -x "$GENEALOGY" ]]; then
    say "--- creating venv at $VENV"
    mkdir -p "$(dirname "$VENV")"
    "$PY" -m venv "$VENV" || { bad "venv creation failed"; exit 1; }
fi

if [[ "$NO_INSTALL" -eq 0 ]]; then
    step "pip install -e .[dev]" "$VENV/bin/pip" install -q -e ".[dev]"
fi

# ---------------------------------------------------------------- .env
if [[ "$SETUP_ENV" -eq 1 && ! -f "$PROJECT_DIR/genealogy-agent/.env" && -f "$PROJECT_DIR/genealogy-agent/.env.example" ]]; then
    cp "$PROJECT_DIR/genealogy-agent/.env.example" "$PROJECT_DIR/genealogy-agent/.env"
    say "Created .env from .env.example — fill in your model + key there."
elif [[ ! -f "$PROJECT_DIR/genealogy-agent/.env" ]]; then
    say "No .env file (run with --setup-env to create one from .env.example)."
fi

# ---------------------------------------------------------------- status
step "genealogy status" "$GENEALOGY" status

# ---------------------------------------------------------------- pytest
if [[ "$SKIP_TESTS" -eq 0 ]]; then
    step "pytest" "$VENV/bin/pytest" -q
else
    skip "pytest (--skip-tests)"; RESULTS+=("SKIP  pytest"); SKIPPED=$((SKIPPED + 1))
fi

# ---------------------------------------------------------------- llm-smoke
if [[ "$SKIP_LLM" -eq 0 ]]; then
    say "--- genealogy llm-smoke"
    if "$GENEALOGY" llm-smoke >"$WORK_LOG" 2>&1; then
        ok "genealogy llm-smoke"; RESULTS+=("PASS  genealogy llm-smoke"); PASS=$((PASS + 1))
    elif grep -qi "placeholder" "$WORK_LOG"; then
        skip "genealogy llm-smoke (model is still the 'change-me' placeholder)"
        RESULTS+=("SKIP  genealogy llm-smoke (placeholder model)"); SKIPPED=$((SKIPPED + 1))
    else
        bad "genealogy llm-smoke (see $WORK_LOG)"; RESULTS+=("FAIL  genealogy llm-smoke"); FAIL=$((FAIL + 1))
    fi
else
    skip "llm-smoke (--skip-llm)"; RESULTS+=("SKIP  llm-smoke"); SKIPPED=$((SKIPPED + 1))
fi

# ------------------------------------------------- demo tree (temp dir)
DEMO_DIR=""
if [[ "$WITH_SEED" -eq 1 ]]; then
    # Rebuild the demo tree fresh each run; the directory itself stays
    # on disk after the script exits.
    DEMO_DIR="$WORK_DIR/demo-tree"
    rm -rf "$DEMO_DIR"
    mkdir -p "$DEMO_DIR/data" "$DEMO_DIR/logs"
    cat >"$DEMO_DIR/config.yaml" <<EOF
tree:
  generations_target: 4
paths:
  data_dir: $DEMO_DIR/data
  logs_dir: $DEMO_DIR/logs
EOF
    # Synthetic demo people only — never real family data.
    cat >"$DEMO_DIR/seed.json" <<'EOF'
{
  "root_key": "root",
  "persons": [
    {"key": "root", "given_names": "Ada", "surname": "Hawthorne",
     "sex": "F", "birth_date": "1912", "birth_place": "Millbrook",
     "father_key": "father", "mother_key": "mother"},
    {"key": "father", "given_names": "Samuel", "surname": "Hawthorne",
     "sex": "M", "birth_date": "1880"},
    {"key": "mother", "given_names": "Ruth", "surname": "Hawthorne",
     "sex": "F", "birth_date": "1882"}
  ]
}
EOF
    G=("$GENEALOGY" --config "$DEMO_DIR/config.yaml")
    step "demo: seed synthetic tree" "${G[@]}" seed --file "$DEMO_DIR/seed.json"
    step "demo: status after seed" "${G[@]}" status
    step "demo: import golden fixture" "${G[@]}" import-gedcom --file "$PROJECT_DIR/tests/fixtures/golden_family.ged"
    step "demo: status after import" "${G[@]}" status
    step "demo: unsourced-facts query" "${G[@]}" unsourced
    step "demo: export gedcom" "${G[@]}" export --format gedcom --out "$DEMO_DIR/export.ged"
    step "demo: export json" "${G[@]}" export --format json --out "$DEMO_DIR/export.json"
    [[ -s "$DEMO_DIR/export.ged" ]] && [[ -s "$DEMO_DIR/export.json" ]] \
        && { ok "demo: exports are non-empty"; RESULTS+=("PASS  demo: exports non-empty"); PASS=$((PASS + 1)); } \
        || { bad "demo: an export came out empty"; RESULTS+=("FAIL  demo: exports non-empty"); FAIL=$((FAIL + 1)); }
fi

# ---------------------------------------------------------------- web UI
if [[ "$WITH_WEBUI" -eq 1 ]]; then
    say "--- web UI on 127.0.0.1:$PORT"
    if [[ -n "$DEMO_DIR" ]]; then
        "$GENEALOGY" --config "$DEMO_DIR/config.yaml" webui --port "$PORT" >"$DEMO_DIR/webui.log" 2>&1 &
    else
        "$GENEALOGY" webui --port "$PORT" >"$WORK_LOG.webui" 2>&1 &
    fi
    WEBUI_PID=$!
    # Stop the server on exit; the work dir and demo tree are kept.
    trap 'kill "$WEBUI_PID" 2>/dev/null' EXIT
    # Wait for the server to answer (max ~15 s).
    UP=0
    for _ in $(seq 1 30); do
        if curl -fsS -o /dev/null "http://127.0.0.1:$PORT/queue" 2>/dev/null; then UP=1; break; fi
        sleep 0.5
    done
    if [[ "$UP" -eq 1 ]]; then
        for path in queue tree conflicts; do
            step "webui: GET /$path" curl -fsS -o /dev/null "http://127.0.0.1:$PORT/$path"
        done
    else
        bad "webui: server did not answer on 127.0.0.1:$PORT"
        RESULTS+=("FAIL  webui: server did not answer"); FAIL=$((FAIL + 1))
    fi
    kill "$WEBUI_PID" 2>/dev/null; wait "$WEBUI_PID" 2>/dev/null
    trap - EXIT
fi

# ---------------------------------------------------------------- summary
say ""
say "============================== summary =============================="
printf '%s\n' "${RESULTS[@]}"
say "----------------------------------------------------------------------"
say "PASS: $PASS   FAIL: $FAIL   SKIP: $SKIPPED"
[[ "$FAIL" -eq 0 ]]

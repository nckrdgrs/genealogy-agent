"""CLI entry point (GEN-004, extended in Sprint 1).

Commands:
- ``genealogy status [--json]`` — tree stats, queue depth, last run.
  Read-only: writes no audit entry and changes no state.
- ``genealogy llm-smoke`` — one real LLM call against the endpoint
  configured in ``genealogy_agent/llm/config.py`` (GEN-090).
- ``genealogy version`` — print the package version.
- ``genealogy backup [--out DIR]`` — timestamped copy of the tree
  (GEN-015): SQLite + canonical files + evidence vault.
- ``genealogy export --format gedcom|json --out FILE [--include-living]``
  — export the tree (GEN-015/016). GEDCOM is the privacy-filtered
  export view; JSON is the full canonical copy.
- ``genealogy seed --interactive`` / ``--file seed.json`` — seed the
  tree from user-supplied facts (GEN-020, run 0).
- ``genealogy import-gedcom --file FILE`` — import a GEDCOM 7 / 5.5.1
  file (GEN-021/022); ``genealogy undo-import RUN_ID`` reverses it.
- ``genealogy import-files FILE...`` — import local docs/photos/CSV/
  notes into the evidence vault (GEN-024).
- ``genealogy webui [--port N]`` — start the local review UI on
  127.0.0.1 only (GEN-110, D9).
- ``genealogy review`` — list pending proposals; ``genealogy review
  approve|reject|defer|merge|keep-separate|edit <id> --note ...`` —
  review a proposal from the CLI (GEN-112).
- ``genealogy person <id>`` — show one person + facts + sources
  (GEN-114). ``genealogy queue`` — open research tasks by priority.
- ``genealogy claims [--person ID] [--status S] [--type T]`` —
  list claims with ids; ``genealogy citations --claim <id>`` /
  ``genealogy unsourced`` — citation workflow (GEN-030).
- ``genealogy log --person <id> | --claim <id> [--out FILE]`` —
  research log, Markdown export (GEN-031).
- ``genealogy conflicts`` — direct contradictions (GEN-032).
- ``genealogy undo-audit <audit_id>`` — revert one audit-log entry
  (GEN-113).
- ``genealogy scan-gaps`` — open one task per gap in the tree
  (GEN-040). ``genealogy duplicates`` — list duplicate candidate
  pairs with fuzzy scores (GEN-070–072). ``genealogy plan`` — show
  the planner's order for the queue with distance + decayed
  priority (GEN-043–047).
  ``genealogy run-once [--max-tasks N] [--task ID]`` — one
  shared-runner sprint (GEN-100/102) against the enabled source
  providers in ``sources.*`` config; ``genealogy manual`` is the
  same sprint triggered by hand (GEN-103), and
  ``genealogy daemon start|stop|status`` runs sprints on the
  configured interval with quiet hours (GEN-101). Every sprint
  writes ``logs/runs/<run_id>/report.md`` (GEN-104).
  ``genealogy d7-harness [--repeats N] [--fake] [--out FILE]``
  — D7 architecture comparison on the golden fixture (GEN-097);
  never changes the default unless ``--apply-default`` is given
  after a real-model run.
  ``genealogy report [--out FILE]`` — family report Markdown
  (GEN-120). ``genealogy search "Name" [--born Y] [--place P]``
  — search the local tree (GEN-122); ``queue``/``person``/
  ``search``/``run-once``/``manual`` all take ``--json``.

``genealogy --json`` on its own runs ``status`` in JSON mode.
``genealogy --help`` prints help.
Terminal log verbosity comes from ``logging.console_level`` in
config (default INFO, stderr only; GEN-164); ``-v``/``--verbose``
(DEBUG) and ``-q``/``--quiet`` (WARNING) override it per run
(GEN-165). File logging is unchanged either way. Every command
narrates what it is doing on stderr at that verbosity (Sprint 10,
GEN-172): INFO = steps with counts, DEBUG = per-item detail,
WARNING = warnings/errors plus the final result on stdout.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

from genealogy_agent import __version__
from genealogy_agent.architectures.base import architecture_status
from genealogy_agent.config import (
    AppConfig,
    ConfigError,
    find_config_file,
    load_config,
    load_dotenv,
    resolve_config_paths,
)
from genealogy_agent.llm import LLMError, build_llm_client, get_llm_config
from genealogy_agent.logging_setup import setup_logging
from genealogy_agent.research import duplicates as duplicates_module
from genealogy_agent.research import queue as queue_module
from genealogy_agent.research.planner import (
    explain_pick,
    plan_tasks,
    planner_for_strategy,
    reprioritise,
)
from genealogy_agent.research.registry import implemented_sources
from genealogy_agent.research.scoring import confidence_band
from genealogy_agent.runner import (
    DaemonAlreadyRunning,
    DaemonLoop,
    ServiceError,
    SharedRunner,
    daemon_service_status,
    daemon_status,
    disable_daemon_service,
    enable_daemon_service,
    family_report_markdown,
    install_daemon_service,
    start_daemon,
    stop_daemon,
    uninstall_daemon_service,
)
from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree import research_log as research_log_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree import sync as sync_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.file_import import import_local_file
from genealogy_agent.tree.gedcom_import import import_gedcom, undo_import_run
from genealogy_agent.tree.places import normalise_name, normalise_place
from genealogy_agent.tree.privacy import is_possibly_living, redact_living_names
from genealogy_agent.tree.seed import (
    SeedFile,
    interactive_seed_data,
    seed_from_data,
)
from genealogy_agent.tree.store import TreeStore
from genealogy_agent.webui import LOCALHOST
from genealogy_agent.webui.server import run_webui

__all__ = ["app", "main"]

app = typer.Typer(
    name="genealogy",
    help="Autonomous genealogy researcher and family tree builder (local-first).",
    no_args_is_help=False,
)
console = Console()

# Terminal narration (Sprint 10, GEN-172): every command logs what
# it is doing to stderr via this logger — INFO for meaningful
# steps with counts, DEBUG for per-item detail. The console
# handler level comes from logging.console_level / -v / -q
# (GEN-164/165); stdout stays clean for --json and reports.
logger = logging.getLogger(__name__)

# Per-run console verbosity override from -v/-q (GEN-165), set by
# the app callback; None = use logging.console_level from config.
_CONSOLE_LEVEL_OVERRIDE: str | None = None


def _effective_console_level(app_config: AppConfig) -> str:
    """Console log level for this run: -v/-q override, else config."""
    return _CONSOLE_LEVEL_OVERRIDE or app_config.logging.console_level


def _setup_logging(
    app_config: AppConfig,
) -> tuple[Any, str, Path]:
    """setup_logging honouring the configured console verbosity.

    Every command goes through here so no command is silently
    file-only (GEN-165); file logging is unchanged.
    """
    return setup_logging(
        app_config.paths.logs_dir,
        console_level=_effective_console_level(app_config),
    )


def _include_living(
    app_config: AppConfig, flag: bool = False
) -> bool:
    """Effective include-living: CLI flag OR config (Sprint 9).

    ``privacy.include_living`` defaults True; the legacy
    ``tree.include_living_in_exports`` also counts for exports.
    """
    return bool(
        flag
        or app_config.privacy.include_living
        or app_config.tree.include_living_in_exports
    )


def _clean(
    store: TreeStore, app_config: AppConfig, text: object,
    *, include_living: bool = False,
) -> str:
    """Redact living name forms from CLI output (GEN-131).

    No-op when include-living is effective (config default).
    """
    value = str(text)
    if _include_living(app_config, include_living):
        return value
    claims: dict[str, list[Any]] = {}
    for claim in store.list_claims(subject_kind="person"):
        claims.setdefault(claim.subject_id, []).append(claim)
    variants: dict[str, list[str]] = {}
    for variant in store.list_all_name_variants():
        variants.setdefault(variant.person_id, []).append(variant.value_raw)
    return redact_living_names(
        value, store.list_persons(), claims,
        cutoff_years=app_config.privacy.living_cutoff_years,
        variants_by_person=variants,
        include_living=_include_living(app_config, include_living),
    )


def _load_app_config(config_path: Path | None) -> AppConfig:
    """Load config (or fail fast with a clear error).

    Relative ``paths.*`` resolve against the config file's
    directory, not the cwd (GEN-159).
    """
    load_dotenv()
    try:
        config, used = load_config(config_path)
    except ConfigError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    return resolve_config_paths(config, used)


def _status_payload(
    config: AppConfig, config_path: Path | None, run_id: str
) -> dict[str, Any]:
    data_dir = Path(config.paths.data_dir)
    logs_dir = Path(config.paths.logs_dir)
    tree_db = data_dir / "tree.db"
    runs_dir = logs_dir / "runs"
    prior_runs = (
        sorted(
            (p for p in runs_dir.iterdir() if p.is_dir() and p.name != run_id),
            key=lambda p: p.name,
        )
        if runs_dir.is_dir()
        else []
    )
    llm = get_llm_config()
    tree_stats: dict[str, Any] | None = None
    sync_status: str | None = None
    if tree_db.is_file():
        store = TreeStore(
            data_dir, auto_sync=False,
            cutoff_years=config.privacy.living_cutoff_years,
            include_living=config.privacy.include_living,
            evidence_dir=config.paths.evidence_dir,
        )
        tree_stats = store.stats()
        sync_status = store.sync_status().status
    return {
        "status": "ok",
        "tree_seeded": tree_db.is_file(),
        "tree_db": str(tree_db),
        "tree_stats": tree_stats,
        "sync_status": sync_status,
        "root_person_id": config.tree.root_person_id,
        "generations_target": config.tree.generations_target,
        "research_strategy": config.research.strategy,
        "auto_add_enabled": config.research.auto_add_enabled,
        "scoring_method": config.scoring.method,
        "duplicates_method": config.duplicates.method,
        "execution_mode": config.execution.mode,
        "execution": {
            "mode": config.execution.mode,
            "interval_hours": config.execution.effective_interval_hours,
            "max_tasks_per_sprint":
                config.execution.effective_max_tasks_per_sprint,
            "max_sprint_minutes":
                config.execution.effective_max_sprint_minutes,
            "quiet_hours": config.execution.effective_quiet_hours,
        },
        "parked_tasks": (tree_stats or {}).get("parked_tasks", 0),
        "blocked_tasks": (tree_stats or {}).get("blocked_tasks", 0),
        "daemon": {
            "running": daemon_status(logs_dir).running,
            "pid": daemon_status(logs_dir).pid,
        },
        # Effective terminal verbosity (GEN-165): -v/-q override
        # wins over logging.console_level from config.
        "console_log_level": _effective_console_level(config),
        "include_living": config.privacy.include_living,
        "llm_architecture": config.llm.architecture,
        "llm_architecture_status": architecture_status(config.llm.architecture),
        "llm_provider": llm.provider,
        "llm_base_url": llm.base_url,
        "llm_model": llm.model,
        "llm_model_is_placeholder": llm.is_placeholder_model,
        # Configured vs implemented (GEN-159/084): every provider
        # in sources.* config, plus registered providers missing
        # from the file; an enabled provider with no adapter
        # (familysearch, deferred) must not imply it works.
        "sources": {
            name: {
                "configured": config.sources.get(name).enabled,
                "implemented": implemented_sources().get(name, False),
            }
            for name in sorted(
                set(config.sources.names()) | set(implemented_sources())
            )
        },
        "config_file": str(config_path) if config_path else None,
        "run_id": run_id,
        "runs_recorded": len(prior_runs),
        "data_dir": str(data_dir),
        "logs_dir": str(logs_dir),
    }


def _print_status(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        console.print_json(json.dumps(payload))
        return
    console.print("[bold]Genealogy agent — status[/bold]")
    if payload["tree_seeded"]:
        console.print(f"Tree: seeded (root person: {payload['root_person_id'] or 'unset'})")
        stats = payload.get("tree_stats") or {}
        console.print(
            "Persons: {}  Families: {}  Claims: {}  Sources: {}  Evidence: {}".format(
                stats.get("persons", 0),
                stats.get("families", 0),
                stats.get("claims", 0),
                stats.get("sources", 0),
                stats.get("evidence", 0),
            )
        )
        console.print(
            "Claims by status: {}  Open tasks: {}  Pending proposals: {}".format(
                stats.get("claims_by_status", {}),
                stats.get("open_tasks", 0),
                stats.get("pending_proposals", 0),
            )
        )
        console.print(
            "Parked tasks: {}  Blocked tasks: {} "
            "(view: genealogy queue --parked / --blocked)".format(
                stats.get("parked_tasks", 0),
                stats.get("blocked_tasks", 0),
            )
        )
        console.print(f"Sync: {payload.get('sync_status') or 'unknown'}")
    else:
        console.print("Tree: [yellow]no tree seeded yet[/yellow] (seed step is Sprint 2)")
    console.print(f"Generations target: {payload['generations_target']} (G1)")
    console.print(
        "Research: strategy={}  scoring={}  duplicates={}  execution={}".format(
            payload["research_strategy"],
            payload["scoring_method"],
            payload["duplicates_method"],
            payload["execution_mode"],
        )
    )
    console.print(
        "Auto-add: {}".format(
            "ENABLED" if payload["auto_add_enabled"] else "off (default)"
        )
    )
    console.print(
        "LLM: provider={} base_url={} model={}{}".format(
            payload["llm_provider"],
            payload["llm_base_url"],
            payload["llm_model"],
            " (placeholder — set a real model in genealogy_agent/llm/config.py)"
            if payload["llm_model_is_placeholder"]
            else "",
        )
    )
    console.print(
        f"LLM architecture (D7): {payload['llm_architecture']} "
        f"({payload.get('llm_architecture_status', '')})"
    )
    source_bits = []
    for name, info in payload["sources"].items():
        state = "configured" if info["configured"] else "disabled"
        if not info["implemented"]:
            state += ", not implemented (deferred/no adapter)"
        source_bits.append(f"{name} ({state})")
    console.print("Sources: " + "; ".join(source_bits))
    daemon = payload.get("daemon") or {}
    console.print(
        "Daemon: {}".format(
            f"running (pid {daemon.get('pid')})"
            if daemon.get("running") else "not running"
        )
    )
    console.print(
        "Console log level: {} (stderr; file logs unchanged)".format(
            payload.get("console_log_level", "INFO")
        )
    )
    console.print(f"Runs recorded: {payload['runs_recorded']}  run_id: {payload['run_id']}")
    console.print(f"Config: {payload['config_file'] or 'built-in defaults (no config.yaml found)'}")


@app.callback(invoke_without_command=True)
def _callback(
    ctx: typer.Context,
    config: Path | None = typer.Option(
        None,
        "--config",
        help="Path to config.yaml (default: ./config.yaml, then repo config.yaml)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output."),
    verbose: bool = typer.Option(
        False,
        "-v",
        "--verbose",
        help="Terminal logs at DEBUG for this run (overrides logging.console_level).",
    ),
    quiet: bool = typer.Option(
        False,
        "-q",
        "--quiet",
        help="Terminal logs at WARNING for this run (overrides logging.console_level).",
    ),
) -> None:
    """Global options. With no subcommand, runs ``status``."""
    global _CONSOLE_LEVEL_OVERRIDE
    if verbose and quiet:
        typer.echo(
            "Configuration error: use only one of -v/--verbose and -q/--quiet",
            err=True,
        )
        raise typer.Exit(code=2)
    _CONSOLE_LEVEL_OVERRIDE = (
        "DEBUG" if verbose else "WARNING" if quiet else None
    )
    ctx.obj = {"config": config, "json": json_output}
    if ctx.invoked_subcommand is None:
        _run_status(config=config, as_json=json_output)


def _run_status(config: Path | None, as_json: bool) -> None:
    app_config = _load_app_config(config)
    config_path = config or find_config_file()
    _logger, run_id, _run_dir = _setup_logging(app_config)
    logger.info("status: reading tree stats and queue depth")
    payload = _status_payload(app_config, config_path, run_id)
    _print_status(payload, as_json)
    logger.info("status: done (tree_seeded=%s)", payload["tree_seeded"])


@app.command()
def status(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output."),
) -> None:
    """Show tree stats, queue depth, and last run (read-only)."""
    obj = ctx.obj or {}
    _run_status(
        config=obj.get("config"),
        as_json=bool(json_output or obj.get("json")),
    )


@app.command("llm-smoke")
def llm_smoke(
    ctx: typer.Context,
    prompt: str = typer.Option(
        "Say the word 'ok' and nothing else.",
        "--prompt",
        help="Prompt to send for the smoke test.",
    ),
) -> None:
    """One real LLM call against the endpoint in llm/config.py.

    Refuses to run while the model is still the 'change-me' placeholder.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    llm = get_llm_config()
    if llm.is_placeholder_model:
        console.print(
            "[red]LLM model is still the placeholder 'change-me'.[/red]\n"
            "Edit DEFAULT_LLM_CONFIG in genealogy_agent/llm/config.py to set "
            "your model + endpoint, then run this again."
        )
        raise typer.Exit(code=1)
    logger.info(
        "llm-smoke: sending one prompt to %s model %s at %s",
        llm.provider, llm.model, llm.base_url,
    )
    logger.debug("llm-smoke: prompt %r", prompt)
    console.print(
        f"LLM smoke test: provider={llm.provider} "
        f"base_url={llm.base_url} model={llm.model}"
    )
    try:
        with build_llm_client(llm) as client:
            reply = client.complete(prompt)
    except LLMError as exc:
        console.print(f"[red]LLM smoke test failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    logger.info("llm-smoke: reply received (%d chars)", len(reply))
    console.print(f"LLM replied ({len(reply)} chars): {reply[:500]}")
    console.print(f"run_id: {run_id}")


@app.command()
def backup(
    ctx: typer.Context,
    out: Path | None = typer.Option(
        None,
        "--out",
        help="Destination folder (default: <data_dir>/backups/<timestamp>/).",
    ),
) -> None:
    """Back up the tree: SQLite + data/ + evidence (GEN-015/121).

    Copy-only — the agent never deletes the only copy of the tree.
    The canonical files are written first, so the backup is
    current; a manifest.json with per-file SHA-256 hashes is
    written and verified. Restore instructions are printed and in
    the README.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    tree_db = data_dir / "tree.db"
    if not tree_db.is_file():
        console.print("[red]No tree to back up yet[/red] (no tree.db — seed step is Sprint 2).")
        raise typer.Exit(code=1)
    store = TreeStore(
        data_dir, auto_sync=False,
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = out or (data_dir / "backups" / stamp)
    logger.info("backup: writing canonical files, then copying %s to %s",
                data_dir, dest)
    # Audit in the table (GEN-159), recorded before the copy so the
    # backup contains its own entry; checkpoint folds the WAL into
    # tree.db so the single-file copy is current (GEN-156).
    store.record_audit(
        action="backup", entity_type="tree", entity_id="tree",
        after={"destination": str(dest)}, actor="user",
    )
    store.write_files()
    store.checkpoint()
    dest.mkdir(parents=True, exist_ok=True)
    try:
        dest.chmod(0o700)  # backup holds living-person data
    except OSError:
        pass
    # Copy the whole data dir (GEN-121: SQLite + data/), except
    # previous backups, WAL sidecars (checkpointed above), and
    # the canonical-write lock. Copy-only: nothing is deleted.
    dest_resolved = dest.resolve()
    for entry in sorted(data_dir.iterdir()):
        if entry.name in ("backups", ".canonical.lock",
                          "tree.db-wal", "tree.db-shm"):
            continue
        if dest_resolved == entry.resolve() or (
            entry.is_dir()
            and dest_resolved.is_relative_to(entry.resolve())
        ):
            continue
        logger.debug("backup: copying %s", entry.name)
        if entry.is_dir():
            shutil.copytree(entry, dest / entry.name, dirs_exist_ok=True)
        elif entry.is_file():
            shutil.copy2(entry, dest / entry.name)
    evidence_src = Path(app_config.paths.evidence_dir)
    if evidence_src.is_dir() and not evidence_src.resolve().is_relative_to(
        data_dir.resolve()
    ):
        shutil.copytree(evidence_src, dest / "evidence", dirs_exist_ok=True)
    # Manifest + verification: every copied file hashed, then the
    # hashes re-checked, so a truncated copy is caught now.
    logger.info("backup: copy done; hashing files for the manifest")
    manifest_files: dict[str, dict[str, Any]] = {}
    for path in sorted(dest.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest_files[str(path.relative_to(dest))] = {
                "sha256": digest, "bytes": path.stat().st_size,
            }
    logger.info(
        "backup: verifying %d file hash(es)", len(manifest_files)
    )
    for relative, info in manifest_files.items():
        logger.debug("backup: verifying %s", relative)
        copied = dest / relative
        if hashlib.sha256(copied.read_bytes()).hexdigest() != info["sha256"]:
            console.print(f"[red]Backup verification failed: {relative}[/red]")
            raise typer.Exit(code=1)
    (dest / "manifest.json").write_text(
        json.dumps(
            {
                "created_at": datetime.now(UTC).isoformat(),
                "run_id": run_id,
                "source_data_dir": str(data_dir),
                "files": manifest_files,
            },
            indent=2, sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )
    console.print(
        "[yellow]warning:[/yellow] this backup contains the full "
        "tree, including possibly-living persons — store it like "
        "the data itself (encrypted/offline if it leaves this machine)."
    )
    logger.info(
        "backup: done — %d files written to %s, hashes verified",
        len(manifest_files), dest,
    )
    console.print(
        f"Backup written to {dest} "
        f"({len(manifest_files)} files, hashes verified). "
        "Restore: stop the daemon/web UI, copy the backup folder's "
        "contents back over the data dir (keep the old data dir "
        "until the restored tree checks out with `genealogy status`)."
    )


@app.command()
def export(
    ctx: typer.Context,
    format_: str = typer.Option(
        "gedcom",
        "--format",
        help="Export format: gedcom (privacy-filtered view) or json (full canonical copy).",
    ),
    out: Path = typer.Option(
        ...,
        "--out",
        help="File to write the export to.",
    ),
    include_living: bool = typer.Option(
        False,
        "--include-living",
        help="Include living persons (default: privacy.include_living config, true).",
    ),
) -> None:
    """Export the tree (GEN-015/016).

    GEDCOM is the export view (preferred claims only, living persons
    excluded unless --include-living). JSON is the full canonical copy.
    """
    if format_ not in ("gedcom", "json"):
        console.print(f"[red]Unknown format: {format_}[/red] (use gedcom or json).")
        raise typer.Exit(code=2)
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    if not (data_dir / "tree.db").is_file():
        console.print("[red]No tree to export yet[/red] (no tree.db — seed step is Sprint 2).")
        raise typer.Exit(code=1)
    include = _include_living(app_config, include_living)
    if format_ == "json" and not include:
        # GEN-131: JSON is the FULL canonical copy (living persons,
        # audit, evidence text). Refuse rather than mislead with
        # an include_living=False label on an unfiltered file.
        console.print(
            "[red]JSON export is the full canonical copy and always "
            "includes living persons.[/red] Re-run with "
            "--include-living to confirm you want that file, or "
            "use --format gedcom for the privacy-filtered view."
        )
        raise typer.Exit(code=2)
    if include and not include_living and not app_config.privacy.include_living:
        console.print(
            "[yellow]warning:[/yellow] include_living_in_exports is "
            "on in config; living persons are included."
        )
    logger.info(
        "export: building %s export (include_living=%s) for %s",
        format_, include, out,
    )
    store = TreeStore(
        data_dir, auto_sync=False,
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    if format_ == "gedcom":
        text = store.export_gedcom_text(include_living=include)
    else:
        with store.session() as session:
            canonical = sync_module.build_canonical_dict(session)
        text = json.dumps(canonical, indent=2, sort_keys=True) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    store.record_audit(
        action="export",
        entity_type="tree",
        entity_id="tree",
        actor="user",
        after={
            "format": format_,
            "out": str(out),
            "include_living": include,
        },
    )
    logger.info(
        "export: done — %d bytes written to %s", len(text), out
    )
    console.print(f"Exported {format_} to {out} (include_living={include})")


@app.command()
def seed(
    ctx: typer.Context,
    interactive: bool = typer.Option(
        False,
        "--interactive",
        help="Prompt for the root person, parents, and grandparents.",
    ),
    seed_file: Path | None = typer.Option(
        None,
        "--file",
        help="Seed from a seed.json file (see README for the shape).",
    ),
) -> None:
    """Seed the tree from user-supplied facts (GEN-020, run 0).

    Exactly one of --interactive / --file. Only facts you state are
    created — blanks stay unknown, nothing is guessed. Refuses when
    the tree already has persons.
    """
    if interactive == (seed_file is not None):
        console.print(
            "[red]Give exactly one of --interactive or --file.[/red]"
        )
        raise typer.Exit(code=2)
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    # Refuse BEFORE prompting/parsing (Sprint 9 validation fix):
    # the refusal used to arrive only after every interactive
    # question had been answered, which read as "fails to refuse".
    if (data_dir / "tree.db").is_file():
        existing = _open_store(app_config)
        persons = existing.stats()["persons"]
        if persons > 0:
            console.print(
                f"[red]Seed refused:[/red] tree at {data_dir} already "
                f"has {persons} person(s) — seed only into an empty "
                "tree; use 'genealogy import-gedcom' to add to an "
                "existing tree."
            )
            raise typer.Exit(code=1)
    logger.info(
        "seed: %s", "interactive prompts" if interactive
        else f"reading seed file {seed_file}"
    )
    if interactive:
        data = interactive_seed_data()
    else:
        assert seed_file is not None
        try:
            raw = json.loads(seed_file.read_text(encoding="utf-8"))
            data = SeedFile.model_validate(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            console.print(f"[red]Invalid seed file:[/red] {exc}")
            raise typer.Exit(code=2) from exc
    store = TreeStore(
        data_dir, auto_sync=False, actor="user",
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    try:
        result = seed_from_data(store, data)
    except ValueError as exc:
        console.print(f"[red]Seed refused:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    store.record_audit(
        action="seed",
        entity_type="tree",
        entity_id="tree",
        actor="user",
        after={
            "run_id": result.run_id,
            "root_person_id": result.root_person_id,
            "persons": result.persons_created,
            "families": result.families_created,
            "claims": result.claims_created,
        },
    )
    logger.info(
        "seed: done — %d persons, %d families, %d claims",
        result.persons_created, result.families_created,
        result.claims_created,
    )
    console.print(
        f"Seeded {result.persons_created} persons, "
        f"{result.families_created} families, "
        f"{result.claims_created} claims (run {result.run_id})."
    )
    console.print(f"Root person id: {result.root_person_id}")
    console.print(
        "Set it as tree.root_person_id in config.yaml so the agent "
        "knows where to start."
    )


@app.command("import-gedcom")
def import_gedcom_cmd(
    ctx: typer.Context,
    gedcom_file: Path = typer.Option(
        ...,
        "--file",
        help="GEDCOM 7 or 5.5.1 file to import.",
    ),
) -> None:
    """Import a GEDCOM file (GEN-021/022).

    Imported facts start as proposed claims (never verified on
    import) and are always cited — to their source record where the
    file links one, else to the import itself. Ancestry exports are
    detected automatically and labelled Ancestry. The import is
    reversible: ``genealogy undo-import <run_id>``.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    store = TreeStore(
        data_dir, auto_sync=False, actor="import",
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    logger.info("import-gedcom: importing %s", gedcom_file)
    try:
        result = import_gedcom(store, gedcom_file)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]Import failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    store.record_audit(
        action="import-gedcom",
        entity_type="tree",
        entity_id="tree",
        actor="import",
        after=result.summary(),
    )
    logger.info(
        "import-gedcom: done — %d persons created, %d reused, "
        "%d claims, %d warning(s)",
        result.persons_created, result.persons_reused,
        result.claims_created, len(result.warnings),
    )
    console.print(
        f"Imported {result.persons_created} persons "
        f"({result.persons_reused} reused), "
        f"{result.families_created} families, "
        f"{result.claims_created} claims, "
        f"{result.citations_created} citations "
        f"from {gedcom_file.name} "
        f"(GEDCOM {result.version}"
        f"{', Ancestry' if result.ancestry else ''})."
    )
    console.print(f"Import run id: {result.run_id}")
    for warning in result.warnings:
        console.print(f"[yellow]warning:[/yellow] {warning}")


@app.command("undo-import")
def undo_import_cmd(
    ctx: typer.Context,
    import_run_id: str = typer.Argument(..., help="Run id of the import to undo."),
) -> None:
    """Undo one import run (GEN-021).

    Deletes exactly what that import created. Anything later work
    attached new facts to is left in place and reported.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    store = TreeStore(
        data_dir, auto_sync=False, actor="user",
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    logger.info("undo-import: undoing import run %s", import_run_id)
    try:
        result = undo_import_run(store, import_run_id)
    except ValueError as exc:
        console.print(f"[red]Undo failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    store.record_audit(
        action="undo-import",
        entity_type="tree",
        entity_id="tree",
        actor="user",
        after={"import_run_id": import_run_id, "deleted": result.deleted},
    )
    logger.info(
        "undo-import: done — deleted %s, kept %d item(s)",
        result.deleted, len(result.skipped),
    )
    console.print(f"Undid import {import_run_id}: {result.deleted}")
    for skipped in result.skipped:
        console.print(f"[yellow]kept:[/yellow] {skipped}")


@app.command("import-files")
def import_files_cmd(
    ctx: typer.Context,
    files: list[Path] = typer.Argument(..., help="Files to import."),
) -> None:
    """Import local files into the evidence vault (GEN-024).

    ``.ged .csv .pdf .jpg .png .tiff .txt .md``. A ``.ged`` file is
    routed to the GEDCOM import; other files are hashed, vaulted,
    and transcribed (text files verbatim; binary files have no text
    extraction in v1). Each import is reversible via its run id.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    store = TreeStore(
        data_dir, auto_sync=False, actor="import",
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
    )
    logger.info("import-files: importing %d file(s)", len(files))
    failed = 0
    for file_path in files:
        logger.info("import-files: %s", file_path.name)
        try:
            result = import_local_file(store, file_path)
        except (FileNotFoundError, ValueError) as exc:
            console.print(f"[red]{file_path.name}: {exc}[/red]")
            failed += 1
            continue
        if result.kind == "gedcom" and result.gedcom_result is not None:
            ged = result.gedcom_result
            console.print(
                f"{file_path.name}: GEDCOM import {ged.run_id} — "
                f"{ged.persons_created} persons, {ged.claims_created} claims"
            )
        else:
            console.print(
                f"{file_path.name}: vaulted as {result.source_id} "
                f"(transcription: {result.transcription_method}, "
                f"run {result.run_id})"
            )
        for warning in result.warnings or []:
            console.print(f"[yellow]warning:[/yellow] {warning}")
    store.record_audit(
        action="import-files",
        entity_type="tree",
        entity_id="tree",
        actor="import",
        after={"files": [str(f) for f in files], "failed": failed},
    )
    logger.info(
        "import-files: done — %d imported, %d failed",
        len(files) - failed, failed,
    )
    if failed:
        raise typer.Exit(code=1)


@app.command()
def webui(
    ctx: typer.Context,
    port: int | None = typer.Option(
        None, "--port", help="Port to listen on (default: webui.port in config).",
    ),
    host: str = typer.Option(
        LOCALHOST,
        "--host",
        help="Bind host. Only 127.0.0.1 / localhost are accepted — "
        "the UI is local-only by construction (GEN-110).",
    ),
) -> None:
    """Start the local review UI (GEN-110, D9).

    Binds 127.0.0.1 only — no auth in v1, no public exposure.
    Any other --host is refused.
    """
    if host not in (LOCALHOST, "localhost"):
        console.print(
            f"[red]Refused: --host must be {LOCALHOST} (local-only UI).[/red]"
        )
        raise typer.Exit(code=2)
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    if not (data_dir / "tree.db").is_file():
        console.print(
            "[yellow]No tree seeded yet[/yellow] — the UI will open empty. "
            "Seed first with `genealogy seed`."
        )
    logger.info(
        "webui: starting local review UI on http://%s:%d/queue "
        "(Ctrl-C to stop)",
        LOCALHOST, port or app_config.webui.port,
    )
    run_webui(
        data_dir,
        port=port or app_config.webui.port,
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
        auto_add_threshold=app_config.research.auto_add_threshold,
        propose_threshold=app_config.research.propose_threshold,
        lead_threshold=app_config.research.lead_threshold,
        app_config=app_config,
        logs_dir=app_config.paths.logs_dir,
        runner_factory=lambda store: _build_runner(app_config, store),
    )
    logger.info("webui: stopped")
    console.print(f"Web UI stopped (run {run_id}).")


def _open_store(app_config: AppConfig, *, auto_sync: bool = False) -> TreeStore:
    """A store for the configured data dir (auto_sync on for mutations)."""
    return TreeStore(
        Path(app_config.paths.data_dir),
        auto_sync=auto_sync,
        cutoff_years=app_config.privacy.living_cutoff_years,
        include_living=app_config.privacy.include_living,
        evidence_dir=app_config.paths.evidence_dir,
        actor="user",
    )


def _require_tree(data_dir: Path) -> None:
    if not (data_dir / "tree.db").is_file():
        console.print("[red]No tree yet[/red] (no tree.db — seed step is Sprint 2).")
        raise typer.Exit(code=1)


def _build_runner(app_config: AppConfig, store: TreeStore) -> SharedRunner:
    """Shared runner with the LLM judge when a real model is set."""
    llm = get_llm_config()
    llm_client = None
    if not llm.is_placeholder_model:
        try:
            llm_client = build_llm_client(llm)
        except LLMError as exc:
            console.print(f"[yellow]LLM judge unavailable: {exc}[/yellow]")
    return SharedRunner(
        store, app_config, app_config.paths.logs_dir,
        llm_client=llm_client,
    )


def _run_sprint_cli(
    ctx: typer.Context,
    *,
    mode: str,
    max_tasks: int | None,
    task_id: str | None,
    as_json: bool,
) -> None:
    """One shared-runner sprint from the CLI (GEN-100/102/103)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info(
        "%s: starting sprint (max_tasks=%s%s)",
        mode, max_tasks if max_tasks is not None else "config default",
        f", task={task_id}" if task_id else "",
    )
    store = _open_store(app_config, auto_sync=True)
    runner = _build_runner(app_config, store)
    try:
        result = runner.run_sprint(
            mode=mode, run_id=run_id,
            max_tasks=max_tasks, task_id=task_id,
        )
    finally:
        runner.close()
    summary = result.summary
    logger.info(
        "%s: sprint done — attempted %s, done %s, parked %s, "
        "blocked %s, findings %s, proposals %s, errors %s; "
        "report %s",
        mode, summary.get("tasks_attempted", 0),
        summary.get("tasks_done", 0), summary.get("tasks_parked", 0),
        summary.get("tasks_blocked", 0), summary.get("findings", 0),
        summary.get("proposals", 0), summary.get("errors", 0),
        result.report_path,
    )
    if as_json:
        console.print_json(json.dumps({
            "run_id": result.run_id,
            "mode": mode,
            "report_path": str(result.report_path),
            "tasks_attempted": summary.get("tasks_attempted", 0),
            "tasks_done": summary.get("tasks_done", 0),
            "tasks_parked": summary.get("tasks_parked", 0),
            "tasks_blocked": summary.get("tasks_blocked", 0),
            "findings": summary.get("findings", 0),
            "proposals": summary.get("proposals", 0),
            "auto_added": summary.get("auto_added", 0),
            "errors": summary.get("errors", 0),
            "next_tasks": json.loads(_clean(
                store, app_config, json.dumps(summary.get("next_tasks", []))
            )),
        }))
    else:
        console.print(
            f"Run {result.run_id} ({mode}): attempted "
            f"{summary.get('tasks_attempted', 0)}, "
            f"done {summary.get('tasks_done', 0)}, "
            f"parked {summary.get('tasks_parked', 0)}, "
            f"blocked {summary.get('tasks_blocked', 0)}, "
            f"findings {summary.get('findings', 0)}, "
            f"proposals {summary.get('proposals', 0)}, "
            f"auto-adds {summary.get('auto_added', 0)}, "
            f"errors {summary.get('errors', 0)}."
        )
        console.print(f"Report: {result.report_path}")
    if summary.get("errors"):
        raise typer.Exit(code=1)



@app.command()
def person(
    ctx: typer.Context,
    person_id: str = typer.Argument(..., help="Person UUID."),
    include_living: bool = typer.Option(
        False, "--include-living", help="Show living persons (default: hidden).",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output (GEN-122).",
    ),
) -> None:
    """Show one person + facts + sources, read-only (GEN-114/122)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info("person: loading person %s", person_id)
    store = _open_store(app_config)
    row = store.get_person(person_id)
    if row is None:
        if as_json:
            console.print_json(json.dumps({"error": "no such person",
                                           "person_id": person_id}))
        else:
            console.print(f"[red]No such person: {person_id}[/red]")
        raise typer.Exit(code=1)
    claims = store.list_claims(subject_id=person_id, subject_kind="person")
    logger.info(
        "person: %s has %d claim(s)", person_display_name(row), len(claims)
    )
    for claim in claims:
        logger.debug(
            "person: claim %s %s %s [%s]",
            claim.id, claim.claim_type,
            claim.value_raw or claim.date_raw, claim.status,
        )
    private = is_possibly_living(
        row, claims, cutoff_years=app_config.privacy.living_cutoff_years
    ) and not _include_living(app_config, include_living)
    if as_json:
        payload: dict[str, Any] = {
            "id": row.id,
            "name": (
                "[possibly living — private]" if private else _clean(
                    store, app_config, person_display_name(row),
                    include_living=include_living,
                )
            ),
            "sex": row.sex,
            "status": row.status,
            "private": private,
            "name_variants": [
                {"type": v.variant_type, "value": v.value_raw}
                for v in store.list_name_variants(person_id)
            ] if not private else [],
            "claims": [] if private else [
                {
                    "id": claim.id,
                    "claim_type": claim.claim_type,
                    "value": claim.value_raw,
                    "date": claim.date_raw,
                    "place": claim.place_raw,
                    "status": claim.status,
                    "confidence": claim.confidence,
                    "sources": [
                        detail.source.title
                        for detail in citations_module.claim_citation_detail(
                            store, claim.id
                        )
                    ],
                }
                for claim in claims
            ],
        }
        console.print_json(json.dumps(payload))
        return
    if private:
        console.print(
            "[possibly living — private] — [yellow]possibly living, private.[/yellow]\n"
            "Pass --include-living to show this person's facts."
        )
        return
    console.print(f"[bold]{person_display_name(row)}[/bold] ({row.id})")
    console.print(f"Sex: {row.sex}  Status: {row.status}")
    for variant in store.list_name_variants(person_id):
        console.print(f"  aka ({variant.variant_type}): {variant.value_raw}")
    if not claims:
        console.print("No claims recorded yet.")
    for claim in claims:
        sources = ", ".join(
            detail.source.title
            for detail in citations_module.claim_citation_detail(store, claim.id)
        )
        console.print(
            f"  [{claim.status}] {claim.claim_type}: "
            f"{claim.value_raw or claim.date_raw} {claim.place_raw} "
            f"(confidence {claim.confidence})"
            + (f" — {sources}" if sources else " — unsourced")
        )


@app.command()
def queue(
    ctx: typer.Context,
    status: str = typer.Option(
        "open",
        "--status",
        help="Which tasks to list: open | in_progress | done | parked | blocked | all.",
    ),
    parked: bool = typer.Option(
        False, "--parked",
        help="Parked tasks with reason, since, attempts, next retry.",
    ),
    blocked: bool = typer.Option(
        False, "--blocked",
        help="Blocked tasks with reason, since, attempts, next retry.",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output (GEN-122).",
    ),
) -> None:
    """List research tasks by priority (GEN-040/122).

    ``--parked`` / ``--blocked`` (GEN-173) show why each such
    task is waiting: reason, since when, attempts, next
    retry/eligible time, and its hypothesis. Both flags together
    list parked and blocked. ``--status parked|blocked`` shows
    the same detail.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    if parked or blocked or status in ("parked", "blocked"):
        wanted_status = (
            None if (parked and blocked)
            else "parked" if (parked or status == "parked")
            else "blocked"
        )
        label = wanted_status or "parked/blocked"
        logger.info("queue: listing %s tasks with reasons", label)
        rows = queue_module.list_parked_blocked(store, status=wanted_status)
        logger.info("queue: %d %s task(s)", len(rows), label)
        if as_json:
            console.print_json(
                _clean(store, app_config, json.dumps(rows))
            )
            return
        if not rows:
            console.print(f"No {label} research tasks.")
            return
        for row in rows:
            logger.debug(
                "queue: %s task %s (%s) reason=%r",
                row["status"], row["id"], row["type"], row["reason"],
            )
            who = f" — {row['person_name']}" if row["person_name"] else ""
            console.print(_clean(store, app_config,
                f"  [{row['status']}] ({row['type']}) {row['id']}{who}"
            ))
            console.print(_clean(store, app_config,
                f"      reason: {row['reason'] or '(none recorded)'}"
            ))
            console.print(
                f"      since: {row['since'] or 'unknown'}  "
                f"attempts: {row['attempts']}  "
                f"next retry: {row['next_retry_at'] or 'when re-planned / unblocked'}"
            )
            if row["hypothesis"]:
                console.print(_clean(store, app_config,
                    f"      hypothesis: {row['hypothesis']}"
                ))
            if row["due_note"]:
                console.print(_clean(store, app_config,
                    f"      note: {row['due_note']}"
                ))
        return
    logger.info("queue: listing %s tasks by priority", status)
    wanted = None if status == "all" else status
    try:
        tasks = queue_module.list_queue(store, status=wanted)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    logger.info("queue: %d %s task(s)", len(tasks), status)
    if as_json:
        rows = []
        for task in tasks:
            task_person = (
                store.get_person(task.person_id) if task.person_id else None
            )
            rows.append({
                "id": task.id,
                "type": task.type,
                "status": task.status,
                "priority": task.priority,
                "person_id": task.person_id,
                "person_name": (
                    person_display_name(task_person) if task_person else None
                ),
                "due_note": task.due_note,
                "attempts": task.attempts,
                "reason": queue_module.task_status_reason(task),
                "since": (
                    (task.status_since or task.updated_at).isoformat()
                    if task.status in ("parked", "blocked") else None
                ),
                "next_retry_at": (
                    task.next_retry_at.isoformat()
                    if task.next_retry_at else None
                ),
            })
        console.print_json(_clean(store, app_config, json.dumps(rows)))
        return
    if not tasks:
        console.print(f"No {status} research tasks.")
        return
    for task in tasks:
        logger.debug(
            "queue: task %s (%s) %s priority %s",
            task.id, task.type, task.status, task.priority,
        )
        who = ""
        if task.person_id:
            person_row = store.get_person(task.person_id)
            who = f" — {person_display_name(person_row)}" if person_row else ""
        console.print(_clean(store, app_config,
            f"  ({task.type}) {task.status} priority {task.priority}{who}: "
            f"{task.due_note or task.id}"
        ))


@app.command()
def search(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Name to search for, e.g. \"Thomas Hawthorne\"."),
    born: str = typer.Option(
        "", "--born", help="Birth year or range, e.g. 1842 or 1840-1850.",
    ),
    place: str = typer.Option(
        "", "--place", help="Place text to match against claim places.",
    ),
    include_living: bool = typer.Option(
        False, "--include-living", help="Include living persons (default: hidden).",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output (GEN-122).",
    ),
) -> None:
    """Search the local tree by name / birth / place (GEN-122).

    Local only — this never queries a source provider. Possibly
    living persons are hidden unless --include-living.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    born_years: tuple[int, int] | None = None
    if born:
        match = re.fullmatch(r"(\d{4})(?:-(\d{4}))?", born.strip())
        if not match:
            console.print(
                "[red]--born must be a year or range, e.g. 1842 or 1840-1850[/red]"
            )
            raise typer.Exit(code=2)
        lo = int(match.group(1))
        born_years = (lo, int(match.group(2)) if match.group(2) else lo)
    logger.info(
        "search: searching local tree for %r%s%s",
        name, f" born {born}" if born else "",
        f" place {place!r}" if place else "",
    )
    tokens = [t for t in normalise_name(name).split() if t]
    place_norm = normalise_place(place) if place else ""
    results: list[dict[str, Any]] = []
    all_persons = store.list_persons()
    logger.info("search: examining %d person(s)", len(all_persons))
    for person_row in all_persons:
        logger.debug(
            "search: checking %s (%s %s)",
            person_row.id, person_row.given_names, person_row.surname,
        )
        claims = store.list_claims(
            subject_id=person_row.id, subject_kind="person"
        )
        if not _include_living(app_config, include_living) and is_possibly_living(
            person_row, claims,
            cutoff_years=app_config.privacy.living_cutoff_years,
        ):
            continue
        haystacks = [
            normalise_name(
                f"{person_row.given_names} {person_row.surname}"
            ),
            normalise_name(
                f"{person_row.given_names} {person_row.birth_surname or ''}"
            ),
        ] + [
            normalise_name(v.value_raw)
            for v in store.list_name_variants(person_row.id)
        ]
        if tokens and not any(
            all(token in hay for token in tokens) for hay in haystacks
        ):
            continue
        birth_claims = [c for c in claims if c.claim_type == "birth"]
        if born_years is not None:
            years = [
                int(y) for c in birth_claims
                for y in re.findall(r"\d{4}", c.date_norm or c.date_raw)
            ]
            if not any(born_years[0] <= y <= born_years[1] for y in years):
                continue
        if place_norm and not any(
            place_norm.lower() in (c.place_norm or normalise_place(c.place_raw)).lower()
            for c in claims
        ):
            continue
        death = next(
            (c.date_raw for c in claims if c.claim_type == "death"), ""
        )
        results.append({
            "id": person_row.id,
            "name": person_display_name(person_row),
            "sex": person_row.sex,
            "status": person_row.status,
            "birth": birth_claims[0].date_raw if birth_claims else "",
            "death": death,
            "places": sorted({c.place_raw for c in claims if c.place_raw}),
        })
    results.sort(key=lambda r: r["name"])
    logger.info("search: %d match(es)", len(results))
    if as_json:
        console.print_json(json.dumps(results))
        return
    if not results:
        console.print(f"No matches for {name!r}.")
        return
    for row in results:
        console.print(
            f"  {row['name']} ({row['id']})"
            + (f" b. {row['birth']}" if row["birth"] else "")
            + (f" d. {row['death']}" if row["death"] else "")
            + (f" — {', '.join(row['places'])}" if row["places"] else "")
        )


@app.command("scan-gaps")
def scan_gaps(ctx: typer.Context) -> None:
    """Open one task per gap in the tree (GEN-040). Idempotent."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info("scan-gaps: starting gap scan")
    store = _open_store(app_config, auto_sync=True)
    result = queue_module.scan_gaps(store, config=app_config, actor="user")
    logger.info("scan-gaps: done — %s", result)
    console.print(
        f"Gap scan: {result['created']} tasks created, "
        f"{result['skipped']} already tracked, "
        f"{result['conflicts_created']} conflict tasks created, "
        f"{result['conflicts_resolved']} resolved, "
        f"{result['duplicates_created']} duplicate tasks created."
    )


@app.command()
def duplicates(
    ctx: typer.Context,
    judge: bool = typer.Option(
        False,
        "--judge",
        help="Run the LLM judge on each candidate pair (needs a real model).",
    ),
) -> None:
    """List duplicate candidate pairs with fuzzy scores (GEN-070–072).

    Detection follows the configured ``duplicates.method``. Without
    ``--judge`` the pairs are fuzzy candidates only; the judge runs
    in the worker, or here with ``--judge`` when a real model is
    configured (refuses the 'change-me' placeholder, like
    ``llm-smoke``). Nothing is merged by this command — pairs go to
    the review queue as proposals.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    llm_client = None
    if judge:
        llm = get_llm_config()
        if llm.is_placeholder_model:
            console.print(
                "[red]LLM model is still the placeholder 'change-me'.[/red]\n"
                "Edit DEFAULT_LLM_CONFIG in genealogy_agent/llm/config.py "
                "to set your model + endpoint, then run this again."
            )
            raise typer.Exit(code=1)
        try:
            llm_client = build_llm_client(llm)
        except LLMError as exc:
            console.print(f"[red]LLM judge unavailable: {exc}[/red]")
            raise typer.Exit(code=1) from exc
    logger.info(
        "duplicates: scanning for candidate pairs (method=%s, judge=%s)",
        app_config.duplicates.method, judge,
    )
    try:
        pairs = duplicates_module.detect_duplicates(
            store, app_config, llm_client=llm_client
        )
    finally:
        if llm_client is not None:
            llm_client.close()
    logger.info("duplicates: %d candidate pair(s)", len(pairs))
    if not pairs:
        console.print("No duplicate candidates at or above the review threshold.")
        return
    for pair in pairs:
        logger.debug(
            "duplicates: pair %s vs %s score %s factors %s",
            pair.person_a_id, pair.person_b_id, pair.score, pair.factors,
        )
        person_a = store.get_person(pair.person_a_id)
        person_b = store.get_person(pair.person_b_id)
        name_a = (
            person_display_name(person_a) if person_a else pair.person_a_id
        )
        name_b = (
            person_display_name(person_b) if person_b else pair.person_b_id
        )
        verdict = (

                f" judge: {pair.llm_verdict}"
                if pair.llm_verdict
                else " judge: refused (possibly living)"
                if pair.judge_refused
                else ""

        )
        console.print(_clean(store, app_config,
            f"  {name_a} vs {name_b}: score {pair.score}{verdict} "
            f"(name {pair.factors.get('name')} "
            f"dates {pair.factors.get('dates')} "
            f"places {pair.factors.get('places')} "
            f"relatives {pair.factors.get('relatives')})"
        ))


@app.command()
def plan(
    ctx: typer.Context,
    limit: int = typer.Option(
        10, "--limit", help="How many planned tasks to show.",
    ),
) -> None:
    """Show the planner's order for the queue (GEN-043–047).

    Lists tasks in the order the configured strategy would work
    them, with the D10 distance and decayed priority for each, and
    the parked tasks separately. Re-opens parked tasks that are
    back within the evidence-distance limit first.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    try:
        planner = planner_for_strategy(app_config.research.strategy)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    logger.info(
        "plan: re-checking parked tasks, then ordering the queue "
        "with strategy %s", app_config.research.strategy,
    )
    reopened = reprioritise(store, app_config)
    if reopened:
        console.print(f"Re-opened {len(reopened)} parked task(s) back in range.")
    tasks = store.list_research_tasks(status="open") + store.list_research_tasks(
        status="in_progress"
    )
    logger.info("plan: scoring %d open/in-progress task(s)", len(tasks))
    result = plan_tasks(store, tasks, app_config, actor="user")
    logger.info(
        "plan: %d task(s) to work, %d parked",
        len(result.ordered), len(result.parked),
    )
    for scored in result.ordered + result.parked:
        logger.debug("plan: %s", explain_pick(scored))
    # Note: no square brackets in this line — Rich would eat them as markup.
    console.print(
        f"Planner ({planner.name}) — {len(result.ordered)} task(s) to work, "
        f"{len(result.parked)} parked:"
    )
    for scored in result.ordered[:limit]:
        console.print(f"  {explain_pick(scored)}")
    for scored in result.parked:
        console.print(f"  {explain_pick(scored)}")


@app.command("run-once")
def run_once(
    ctx: typer.Context,
    max_tasks: int | None = typer.Option(
        None, "--max-tasks",
        help="Tasks to work (default: execution.max_tasks_per_sprint).",
    ),
    task_id: str | None = typer.Option(
        None, "--task", help="Work this one research task id.",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output.",
    ),
) -> None:
    """One shared-runner sprint, then exit (GEN-100/102).

    The cron/systemd/Task Scheduler entry point: scans, plans,
    works up to the sprint caps against the enabled providers,
    writes logs/runs/<run_id>/report.md, exits non-zero on
    errors. The LLM judge is used only when a real model is
    configured; findings go to the review queue.
    """
    _run_sprint_cli(
        ctx, mode="cron", max_tasks=max_tasks,
        task_id=task_id, as_json=as_json,
    )


@app.command()
def manual(
    ctx: typer.Context,
    max_tasks: int | None = typer.Option(
        None, "--max-tasks",
        help="Tasks to work (default: execution.max_tasks_per_sprint).",
    ),
    task_id: str | None = typer.Option(
        None, "--task", help="Work this one research task id.",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output.",
    ),
) -> None:
    """Trigger one sprint by hand (GEN-103); same runner/report."""
    _run_sprint_cli(
        ctx, mode="manual", max_tasks=max_tasks,
        task_id=task_id, as_json=as_json,
    )


@app.command("d7-harness")
def d7_harness(
    ctx: typer.Context,
    repeats: int = typer.Option(
        3, "--repeats", min=1,
        help="Scored repeats per architecture (test plan: 3).",
    ),
    smoke: bool = typer.Option(
        True, "--smoke/--no-smoke",
        help="Run one unscored smoke repeat first (test plan).",
    ),
    fake: bool = typer.Option(
        False, "--fake",
        help="Scripted fake model (smoke only; never evidence).",
    ),
    out: Path = typer.Option(
        Path("d7-harness-report.md"), "--out",
        help="Markdown report path (JSON sidecar alongside).",
    ),
    seed: int = typer.Option(
        20261208, "--seed",
        help="Seed for per-repeat architecture order randomisation.",
    ),
    apply_default: bool = typer.Option(
        False, "--apply-default",
        help="After a real-model run, write the recommended "
        "architecture into config llm.architecture. Never "
        "automatic; refused for --fake runs.",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output.",
    ),
) -> None:
    """Compare the three D7 architectures (GEN-097).

    Runs T1-T8 on the golden fixture with mock adapters through
    tool-calling, pipeline, and hybrid, and writes a comparison
    report applying the pre-registered decision rule. Uses the
    configured model (genealogy_agent/llm/config.py) unless
    --fake is given. The shipped default (llm.architecture:
    hybrid, owner-chosen 2026-12-08) is unchanged unless
    --apply-default is explicitly passed after a real-model run.
    """
    from genealogy_agent.architectures.harness import run_harness

    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    if apply_default and fake:
        typer.echo(
            "--apply-default is refused for --fake runs: fake "
            "results must never pick the default.",
            err=True,
        )
        raise typer.Exit(code=2)
    factory = None
    if not fake:
        llm = get_llm_config()
        if llm.is_placeholder_model:
            typer.echo(
                "No real model configured (placeholder "
                f"{llm.model!r}). Set the model/endpoint in "
                "genealogy_agent/llm/config.py (or the "
                "GENEALOGY_LLM_* env vars), or use --fake for a "
                "smoke run.",
                err=True,
            )
            raise typer.Exit(code=2)
        client = build_llm_client(llm)
        factory = lambda: client  # noqa: E731 - one shared client
    logger.info(
        "d7-harness: running %d repeat(s) per architecture "
        "(smoke=%s, fake=%s, seed=%d) — this can take a while",
        repeats, smoke, fake, seed,
    )
    result = run_harness(
        repeats=repeats, smoke=smoke, llm_factory=factory,
        fake=fake, out_path=out, seed=seed,
    )
    logger.info(
        "d7-harness: done — report %s, recommended %s",
        result.report_path, result.decision.get("recommended_default"),
    )
    recommended = result.decision.get("recommended_default")
    applied = False
    if apply_default:
        if not recommended:
            typer.echo(
                "No recommended default (no survivor); config "
                "unchanged.",
                err=True,
            )
            raise typer.Exit(code=1)
        config_path = obj.get("config") or find_config_file()
        if config_path is None:
            typer.echo(
                "No config file found to apply the default to; "
                f"set llm.architecture: {recommended} yourself.",
                err=True,
            )
            raise typer.Exit(code=1)
        text = Path(config_path).read_text(encoding="utf-8")
        new_text, count = re.subn(
            r"(?m)^(\s*architecture:\s*)\S+",
            rf"\g<1>{recommended}",
            text,
            count=1,
        )
        if count != 1:
            typer.echo(
                f"No llm.architecture line in {config_path}; "
                f"set llm.architecture: {recommended} yourself.",
                err=True,
            )
            raise typer.Exit(code=1)
        Path(config_path).write_text(new_text, encoding="utf-8")
        applied = True
    if as_json:
        console.print_json(json.dumps({
            "report_path": str(result.report_path),
            "json_path": str(result.json_path),
            "model": result.model,
            "fake": result.fake,
            "summary": result.summary,
            "decision": result.decision,
            "applied_default": recommended if applied else None,
        }))
    else:
        if result.fake:
            console.print(
                "[yellow]Fake-model smoke run — not evidence "
                "for picking a default.[/yellow]"
            )
        console.print(f"D7 harness report: {result.report_path}")
        console.print(f"Raw data: {result.json_path}")
        console.print(
            f"Recommended default: {recommended or 'none'}"
            + (" (applied to config)" if applied else
               " (config unchanged; set llm.architecture "
               "yourself, or re-run with --apply-default)")
        )


daemon_app = typer.Typer(
    help="Daemon mode (GEN-101): sprints on the configured interval. "
    "Service management (install/enable/disable/uninstall) is "
    "Linux/systemd-only (Sprint 9)."
)
app.add_typer(daemon_app, name="daemon")


@daemon_app.command("start")
def daemon_start(ctx: typer.Context) -> None:
    """Start the daemon detached (single-instance, lockfile-guarded)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    _require_tree(Path(app_config.paths.data_dir))
    config_path = obj.get("config") or find_config_file()
    logger.info("daemon: starting detached daemon")
    try:
        status = start_daemon(
            logs_dir=app_config.paths.logs_dir,
            config_path=Path(config_path).resolve() if config_path else None,
            verbose=_CONSOLE_LEVEL_OVERRIDE == "DEBUG",
            quiet=_CONSOLE_LEVEL_OVERRIDE == "WARNING",
        )
    except (DaemonAlreadyRunning, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    logger.info("daemon: started (pid %s)", status.pid)
    console.print(
        f"Daemon started (pid {status.pid}); interval "
        f"{app_config.execution.effective_interval_hours}h, quiet hours "
        f"{app_config.execution.effective_quiet_hours or 'off'}. "
        f"Log: {Path(app_config.paths.logs_dir) / 'daemon.log'}"
    )


@daemon_app.command("stop")
def daemon_stop(ctx: typer.Context) -> None:
    """Stop the daemon gracefully (stop-file, then signal)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    logger.info("daemon: stopping daemon (graceful, then signal)")
    try:
        status = stop_daemon(app_config.paths.logs_dir)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    if status.pid is None:
        console.print("Daemon is not running.")
    else:
        console.print(f"Daemon stopped (pid {status.pid}).")


@daemon_app.command("status")
def daemon_status_cmd(
    ctx: typer.Context,
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output.",
    ),
) -> None:
    """Show whether the daemon is running."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    logger.info("daemon: checking daemon + service status")
    status = daemon_status(app_config.paths.logs_dir)
    service = daemon_service_status()
    logger.info(
        "daemon: running=%s pid=%s service installed=%s "
        "enabled=%s active=%s",
        status.running, status.pid, service.installed,
        service.enabled, service.active,
    )
    if as_json:
        console.print_json(json.dumps({
            "running": status.running, "pid": status.pid,
            "started_at": status.started_at, "stale": status.stale,
            "service": {
                "platform": service.platform,
                "installed": service.installed,
                "enabled": service.enabled,
                "active": service.active,
                "unit_path": service.unit_path,
            },
        }))
        return
    if status.running:
        console.print(
            f"Daemon running (pid {status.pid}, since {status.started_at})."
        )
    elif status.stale:
        console.print(
            f"Daemon not running (stale pidfile for pid {status.pid}; "
            "the next start will replace it)."
        )
    else:
        console.print("Daemon not running.")
    if service.platform == "Linux":
        if service.installed:
            console.print(
                f"Service: installed ({service.unit_path}), "
                f"autostart {'enabled' if service.enabled else 'disabled'}, "
                f"{'active' if service.active else 'inactive'}."
            )
        else:
            console.print(
                "Service: not installed "
                "(`genealogy daemon install` for systemd autostart)."
            )
    else:
        console.print(
            f"Service: unsupported on {service.platform} "
            "(Linux/systemd-only)."
        )


def _daemon_service_cmd(ctx: typer.Context, action: str) -> None:
    """install/enable/disable/uninstall (Linux/systemd only)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    config_path = obj.get("config") or find_config_file()
    logger.info("daemon: service %s", action)
    try:
        if action == "install":
            path = install_daemon_service(
                config_path=(
                    Path(config_path).resolve() if config_path else None
                )
            )
            console.print(
                f"Daemon service installed: {path}\n"
                "Autostart is not enabled yet: "
                "`genealogy daemon enable` (start at login), then "
                "`genealogy daemon start` or "
                "`systemctl --user start genealogy-agent`."
            )
        elif action == "enable":
            enable_daemon_service()
            console.print(
                "Daemon autostart enabled (starts at login; "
                "not started now)."
            )
        elif action == "disable":
            disable_daemon_service()
            console.print(
                "Daemon autostart disabled (a running daemon "
                "keeps running; `genealogy daemon stop` to stop it)."
            )
        else:  # uninstall
            path = uninstall_daemon_service()
            console.print(f"Daemon service uninstalled ({path} removed).")
    except ServiceError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@daemon_app.command("install")
def daemon_install(ctx: typer.Context) -> None:
    """Install the systemd user service (Linux only).

    Writes ~/.config/systemd/user/genealogy-agent.service and
    reloads systemd. Does not enable autostart or start it.
    """
    _daemon_service_cmd(ctx, "install")


@daemon_app.command("uninstall")
def daemon_uninstall(ctx: typer.Context) -> None:
    """Stop, disable, and remove the systemd user service (Linux only)."""
    _daemon_service_cmd(ctx, "uninstall")


@daemon_app.command("enable")
def daemon_enable(ctx: typer.Context) -> None:
    """Enable daemon autostart at login (Linux only; does not start now)."""
    _daemon_service_cmd(ctx, "enable")


@daemon_app.command("disable")
def daemon_disable(ctx: typer.Context) -> None:
    """Disable daemon autostart at login (Linux only; does not stop it)."""
    _daemon_service_cmd(ctx, "disable")


@daemon_app.command("run", hidden=True)
def daemon_run(ctx: typer.Context) -> None:
    """Foreground daemon loop (spawned by `daemon start`)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    _require_tree(Path(app_config.paths.data_dir))
    logger.info(
        "daemon: foreground loop starting (interval %sh, "
        "quiet hours %s)",
        app_config.execution.effective_interval_hours,
        app_config.execution.effective_quiet_hours or "off",
    )
    store = _open_store(app_config, auto_sync=True)
    runner = _build_runner(app_config, store)
    loop = DaemonLoop(
        runner=runner, config=app_config,
        logs_dir=Path(app_config.paths.logs_dir),
        config_path=str(obj.get("config") or ""),
    )
    try:
        loop.run()
    except DaemonAlreadyRunning as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    finally:
        runner.close()


@app.command()
def report(
    ctx: typer.Context,
    out: Path | None = typer.Option(
        None, "--out", help="Write the report to this file (default: stdout).",
    ),
    include_living: bool = typer.Option(
        False, "--include-living",
        help="Include living persons (default: excluded).",
    ),
) -> None:
    """Family report in Markdown (GEN-120).

    People + approved facts, families, research-log summary, and
    the source list. Possibly-living persons are excluded unless
    --include-living. Markdown only in v1 (no PDF dependency).
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _setup_logging(app_config)
    _require_tree(Path(app_config.paths.data_dir))
    store = _open_store(app_config)
    include = _include_living(app_config, include_living)
    logger.info(
        "report: building family report (include_living=%s)", include
    )
    text = family_report_markdown(
        store, include_living=include,
        cutoff_years=app_config.privacy.living_cutoff_years,
    )
    text = _clean(store, app_config, text, include_living=include)
    logger.info("report: done — %d chars", len(text))
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        console.print(f"Family report written to {out}")
    else:
        # Plain print: Rich would interpret Markdown brackets.
        typer.echo(text)


@app.command()
def claims(
    ctx: typer.Context,
    person_id: str | None = typer.Option(
        None, "--person", help="Only claims about this person UUID.",
    ),
    status: str | None = typer.Option(
        None, "--status",
        help="Only claims with this status "
        "(proposed|approved|preferred|rejected|...).",
    ),
    claim_type: str | None = typer.Option(
        None, "--type", help="Only claims of this type (birth|death|name|...).",
    ),
    limit: int = typer.Option(
        100, "--limit", min=1, help="Maximum claims to list.",
    ),
    include_living: bool = typer.Option(
        False, "--include-living",
        help="Include living persons' claims "
        "(default: privacy.include_living config, true).",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Machine-readable JSON output.",
    ),
) -> None:
    """List claims with ids (Sprint 9).

    The discovery step for ``genealogy citations --claim <id>``:
    find the claim id here, then inspect its citations.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    include = _include_living(app_config, include_living)
    logger.info(
        "claims: listing claims (person=%s status=%s type=%s limit=%d)",
        person_id or "any", status or "any", claim_type or "any", limit,
    )
    rows = store.list_claims(
        subject_id=person_id,
        subject_kind="person" if person_id else None,
        claim_type=claim_type,
        status=status,
    )
    citation_counts: dict[str, int] = {}
    for citation in store.list_citations():
        citation_counts[citation.claim_id] = (
            citation_counts.get(citation.claim_id, 0) + 1
        )
    persons = {person.id: person for person in store.list_persons()}
    claims_by_person: dict[str, list[Any]] = {}
    for claim in store.list_claims(subject_kind="person"):
        claims_by_person.setdefault(claim.subject_id, []).append(claim)
    out: list[dict[str, Any]] = []
    for claim in rows:
        person = (
            persons.get(claim.subject_id)
            if claim.subject_kind == "person" else None
        )
        if (
            not include and person is not None
            and is_possibly_living(
                person, claims_by_person.get(person.id, []),
                cutoff_years=app_config.privacy.living_cutoff_years,
            )
        ):
            continue
        out.append({
            "id": claim.id,
            "person_id": claim.subject_id if person else None,
            "person_name": (
                person_display_name(person) if person else None
            ),
            "subject_kind": claim.subject_kind,
            "claim_type": claim.claim_type,
            "value": claim.value_raw,
            "date": claim.date_raw,
            "place": claim.place_raw,
            "status": claim.status,
            "confidence": claim.confidence,
            "citations": citation_counts.get(claim.id, 0),
        })
        if len(out) >= limit:
            break
    logger.info(
        "claims: %d claim(s) matched, showing %d", len(rows), len(out)
    )
    for row in out:
        logger.debug(
            "claims: %s %s %s [%s]",
            row["id"], row["claim_type"], row["value"] or row["date"],
            row["status"],
        )
    if as_json:
        console.print_json(_clean(
            store, app_config, json.dumps(out), include_living=include,
        ))
        return
    if not out:
        console.print("No claims match.")
        return
    for row in out:
        console.print(_clean(store, app_config,
            f"  {row['id']} [{row['status']}] {row['claim_type']}: "
            f"{row['person_name'] or row['subject_kind']} — "
            f"{row['value'] or row['date']} {row['place']} "
            f"(confidence {row['confidence']}, "
            f"{row['citations']} citation(s))",
            include_living=include,
        ))
    console.print(
        "Inspect citations with: genealogy citations --claim <id>"
    )


@app.command()
def citations(
    ctx: typer.Context,
    claim_id: str = typer.Option(..., "--claim", help="Claim UUID."),
) -> None:
    """List the citations of one claim (GEN-030)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info("citations: loading citations for claim %s", claim_id)
    store = _open_store(app_config)
    claim = store.get_claim(claim_id)
    if claim is None:
        console.print(f"[red]No such claim: {claim_id}[/red]")
        raise typer.Exit(code=1)
    details = citations_module.claim_citation_detail(store, claim_id)
    logger.info("citations: %d citation(s)", len(details))
    if not details:
        console.print(f"Claim {claim_id} is unsourced (0 citations).")
        return
    for detail in details:
        console.print(_clean(store, app_config,
            f"  {detail.source.title}"
            + (f" p. {detail.citation.page}" if detail.citation.page else "")
            + (f": {detail.citation.quote!r}" if detail.citation.quote else "")
            + (
                f" (evidence: {detail.evidence.file_path})"
                if detail.evidence is not None
                else ""
            )
        ))


@app.command()
def unsourced(ctx: typer.Context) -> None:
    """List claims with no citation at all (GEN-030)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    logger.info("unsourced: scanning claims for missing citations")
    rows = citations_module.list_unsourced_claims(store)
    logger.info("unsourced: %d unsourced claim(s)", len(rows))
    if not rows:
        console.print("No unsourced claims.")
        return
    for claim in rows:
        who = ""
        if claim.subject_kind == "person":
            person = store.get_person(claim.subject_id)
            who = person_display_name(person) if person is not None else ""
        console.print(_clean(store, app_config,
            f"  {claim.id} [{claim.claim_type}] {who}: "
            f"{claim.value_raw or claim.date_raw} {claim.place_raw}"
        ))


@app.command()
def log(
    ctx: typer.Context,
    person_id: str | None = typer.Option(None, "--person", help="Person UUID."),
    claim_id: str | None = typer.Option(None, "--claim", help="Claim UUID."),
    out: Path | None = typer.Option(
        None, "--out", help="Write the Markdown log to this file.",
    ),
) -> None:
    """Print (or export) the research log for a person or a fact (GEN-031)."""
    if (person_id is None) == (claim_id is None):
        console.print("[red]Give exactly one of --person / --claim.[/red]")
        raise typer.Exit(code=2)
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    logger.info(
        "log: building research log for %s",
        f"person {person_id}" if person_id else f"claim {claim_id}",
    )
    try:
        text = research_log_module.export_log_markdown(
            store, person_id=person_id, claim_id=claim_id
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    text = _clean(store, app_config, text)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        console.print(f"Research log written to {out}")
    else:
        console.print(text)


@app.command()
def conflicts(ctx: typer.Context) -> None:
    """List direct contradictions (GEN-032)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    logger.info("conflicts: scanning for direct contradictions")
    found = conflicts_module.detect_conflicts(store)
    logger.info(
        "conflicts: %d contradiction(s); syncing conflict tasks",
        len(found),
    )
    synced = conflicts_module.sync_conflict_tasks(store)
    logger.info(
        "conflicts: tasks %d created, %d resolved",
        synced["created"], synced["resolved"],
    )
    if not found:
        console.print("No direct contradictions found.")
        return
    for conflict in found:
        who = ""
        if conflict.subject_kind == "person":
            person = store.get_person(conflict.subject_id)
            who = person_display_name(person) if person is not None else ""
        console.print(_clean(store, app_config, f"  {who}: {conflict.describe()}"))
        sources = conflicts_module.conflict_sources(store, conflict)
        for claim_id, titles in sources.items():
            console.print(_clean(
                store, app_config,
                f"    claim {claim_id}: {'; '.join(titles) or 'unsourced'}",
            ))
    console.print(
        f"Conflict tasks synced: {synced['created']} created, "
        f"{synced['resolved']} resolved."
    )


@app.command("undo-audit")
def undo_audit_cmd(
    ctx: typer.Context,
    audit_id: str = typer.Argument(..., help="Audit-log entry id to revert."),
) -> None:
    """Revert one audit-log entry (GEN-113)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info("undo-audit: reverting audit entry %s", audit_id)
    store = _open_store(app_config, auto_sync=True)
    try:
        result = store.revert_audit_entry(audit_id, actor="user")
    except ValueError as exc:
        console.print(f"[red]Undo failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(
        f"Reverted {result['action']} ({result['result']}) "
        f"for audit entry {audit_id}."
    )


# -- review group (GEN-112, SPEC §13) -----------------------------------------

review_app = typer.Typer(help="Review proposals (GEN-112).")
app.add_typer(review_app, name="review")


@review_app.callback(invoke_without_command=True)
def _review_list(ctx: typer.Context) -> None:
    """List pending proposals (default `genealogy review` action)."""
    if ctx.invoked_subcommand is not None:
        return
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    logger.info("review: listing pending proposals")
    proposals = store.list_proposals(status="pending")
    logger.info("review: %d pending proposal(s)", len(proposals))
    if not proposals:
        console.print("No pending proposals.")
        return
    for proposal in proposals:
        person_id = review_module.proposal_person_id(store, proposal)
        who = ""
        if person_id:
            person = store.get_person(person_id)
            who = person_display_name(person) if person is not None else ""
        console.print(_clean(store, app_config,
            f"  {proposal.id} {who}: "
            f"{review_module.proposal_diff(store, proposal)}"
        ))


def _review_action_cmd(action: str) -> Any:
    """One `genealogy review <verb> <id> --note ...` subcommand."""

    def _run(
        ctx: typer.Context,
        proposal_id: str = typer.Argument(..., help="Proposal UUID."),
        note: str = typer.Option(..., "--note", help="Reason (required, kept)."),
        reviewed_by: str = typer.Option("", "--by", help="Reviewer name."),
        edits: str = typer.Option("", "--edits", help="JSON edits (edit only)."),
    ) -> None:
        obj = ctx.obj or {}
        app_config = _load_app_config(obj.get("config"))
        _, _run_id, _run_dir = _setup_logging(app_config)
        data_dir = Path(app_config.paths.data_dir)
        _require_tree(data_dir)
        store = _open_store(app_config, auto_sync=True)
        parsed_edits: dict[str, Any] | None = None
        if edits.strip():
            try:
                parsed_edits = json.loads(edits)
            except json.JSONDecodeError as exc:
                console.print(f"[red]--edits must be JSON:[/red] {exc}")
                raise typer.Exit(code=2) from exc
        logger.info(
            "review: applying %s to proposal %s", action, proposal_id
        )
        try:
            result = review_module.review_action(
                store,
                proposal_id,
                action,
                reason=note,
                reviewed_by=reviewed_by,
                edits=parsed_edits,
                actor="user",
            )
        except ValueError as exc:
            console.print(f"[red]Review failed:[/red] {exc}")
            raise typer.Exit(code=1) from exc
        logger.info(
            "review: proposal %s -> %s", proposal_id, result["status"]
        )
        console.print(
            f"Proposal {proposal_id}: {result['status']}"
            + (f" — applied {result['applied']}" if result["applied"] else "")
        )

    return _run


review_app.command("approve")(_review_action_cmd("approve"))
review_app.command("reject")(_review_action_cmd("reject"))
review_app.command("defer")(_review_action_cmd("defer"))
review_app.command("merge")(_review_action_cmd("merge_duplicate"))
review_app.command("keep-separate")(_review_action_cmd("keep_separate"))
review_app.command("edit")(_review_action_cmd("approve_with_edit"))


@app.command()
def score(
    ctx: typer.Context,
    finding_id: str = typer.Option(
        ...,
        "--finding",
        help="Finding id whose stored score breakdown to show.",
    ),
) -> None:
    """Show a finding's score: method, score, band, full breakdown (GEN-060–063).

    The score is read back from storage, not recomputed from live
    inputs — so what is shown is exactly what the worker recorded.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    logger.info("score: loading stored score for finding %s", finding_id)
    store = _open_store(app_config)
    finding = store.get_finding(finding_id)
    if finding is None:
        console.print(f"[red]No such finding: {finding_id}[/red]")
        raise typer.Exit(code=1)
    try:
        breakdown = json.loads(finding.score_breakdown_json or "{}")
    except json.JSONDecodeError:
        breakdown = {}
    scoring = breakdown.get("scoring") if isinstance(breakdown, dict) else None
    band = confidence_band(
        finding.confidence,
        auto_add_threshold=app_config.research.auto_add_threshold,
        propose_threshold=app_config.research.propose_threshold,
        lead_threshold=app_config.research.lead_threshold,
    )
    console.print(f"Finding {finding.id} (outcome: {finding.outcome})")
    console.print(f"Score: {finding.confidence} (band: {band})")
    if isinstance(scoring, dict):
        console.print(f"Method: {scoring.get('method', '')}")
    console.print("Breakdown:")
    console.print(_clean(store, app_config, json.dumps(breakdown, indent=2, sort_keys=True)))


@app.command()
def version() -> None:
    """Print the package version."""
    console.print(__version__)


def main() -> None:
    app()

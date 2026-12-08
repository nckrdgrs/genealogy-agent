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
- ``genealogy citations --claim <id>`` / ``genealogy unsourced`` —
  citation workflow (GEN-030).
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
  ``genealogy run-once [--max-tasks N]`` — work tasks with the
  bounded worker (GEN-048/050) against the enabled source
  providers in ``sources.*`` config (Sprint 5a: local files,
  WikiTree, Chronicling America); the LLM judge is used only
  when a real model is configured.

``genealogy --json`` on its own runs ``status`` in JSON mode.
``genealogy --help`` prints help.
Terminal log verbosity comes from ``logging.console_level`` in
config (default INFO, stderr only; GEN-164); ``-v``/``--verbose``
(DEBUG) and ``-q``/``--quiet`` (WARNING) override it per run
(GEN-165). File logging is unchanged either way.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

from genealogy_agent import __version__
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
from genealogy_agent.research.worker import Worker
from genealogy_agent.tree import citations as citations_module
from genealogy_agent.tree import conflicts as conflicts_module
from genealogy_agent.tree import research_log as research_log_module
from genealogy_agent.tree import review as review_module
from genealogy_agent.tree import sync as sync_module
from genealogy_agent.tree.distance import person_display_name
from genealogy_agent.tree.file_import import import_local_file
from genealogy_agent.tree.gedcom_import import import_gedcom, undo_import_run
from genealogy_agent.tree.privacy import is_possibly_living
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
        # Effective terminal verbosity (GEN-165): -v/-q override
        # wins over logging.console_level from config.
        "console_log_level": _effective_console_level(config),
        "llm_architecture": config.llm.architecture,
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
    console.print(f"LLM architecture (D7): {payload['llm_architecture']} (test-first, undecided)")
    source_bits = []
    for name, info in payload["sources"].items():
        state = "configured" if info["configured"] else "disabled"
        if not info["implemented"]:
            state += ", not implemented (deferred/no adapter)"
        source_bits.append(f"{name} ({state})")
    console.print("Sources: " + "; ".join(source_bits))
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
    logger, run_id, _run_dir = _setup_logging(app_config)
    payload = _status_payload(app_config, config_path, run_id)
    _print_status(payload, as_json)
    logger.info("status checked tree_seeded=%s", payload["tree_seeded"])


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
    """Back up the tree: SQLite + canonical files + evidence vault (GEN-015).

    Copy-only — the agent never deletes the only copy of the tree.
    The canonical files are written first, so the backup is current.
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
        data_dir, auto_sync=False, evidence_dir=app_config.paths.evidence_dir
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = out or (data_dir / "backups" / stamp)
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
    for name in ("tree.db", "tree.json", "tree.ged"):
        src = data_dir / name
        if src.is_file():
            shutil.copy2(src, dest / name)
    evidence_src = Path(app_config.paths.evidence_dir)
    if evidence_src.is_dir():
        shutil.copytree(evidence_src, dest / "evidence", dirs_exist_ok=True)
    console.print(f"Backup written to {dest}")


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
        help="Include living persons (default: excluded).",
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
    include = bool(include_living or app_config.tree.include_living_in_exports)
    store = TreeStore(
        data_dir, auto_sync=False, evidence_dir=app_config.paths.evidence_dir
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
        evidence_dir=app_config.paths.evidence_dir,
    )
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
        evidence_dir=app_config.paths.evidence_dir,
    )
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
        evidence_dir=app_config.paths.evidence_dir,
    )
    failed = 0
    for file_path in files:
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
    run_webui(
        data_dir,
        port=port or app_config.webui.port,
        cutoff_years=app_config.privacy.living_cutoff_years,
        evidence_dir=app_config.paths.evidence_dir,
        auto_add_threshold=app_config.research.auto_add_threshold,
        propose_threshold=app_config.research.propose_threshold,
        lead_threshold=app_config.research.lead_threshold,
    )
    console.print(f"Web UI stopped (run {run_id}).")


def _open_store(app_config: AppConfig, *, auto_sync: bool = False) -> TreeStore:
    """A store for the configured data dir (auto_sync on for mutations)."""
    return TreeStore(
        Path(app_config.paths.data_dir),
        auto_sync=auto_sync,
        cutoff_years=app_config.privacy.living_cutoff_years,
        evidence_dir=app_config.paths.evidence_dir,
        actor="user",
    )


def _require_tree(data_dir: Path) -> None:
    if not (data_dir / "tree.db").is_file():
        console.print("[red]No tree yet[/red] (no tree.db — seed step is Sprint 2).")
        raise typer.Exit(code=1)


@app.command()
def person(
    ctx: typer.Context,
    person_id: str = typer.Argument(..., help="Person UUID."),
    include_living: bool = typer.Option(
        False, "--include-living", help="Show living persons (default: hidden).",
    ),
) -> None:
    """Show one person + facts + sources, read-only (GEN-114)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    row = store.get_person(person_id)
    if row is None:
        console.print(f"[red]No such person: {person_id}[/red]")
        raise typer.Exit(code=1)
    claims = store.list_claims(subject_id=person_id, subject_kind="person")
    if is_possibly_living(
        row, claims, cutoff_years=app_config.privacy.living_cutoff_years
    ) and not include_living:
        console.print(
            f"{person_display_name(row)} — [yellow]possibly living, private.[/yellow]\n"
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
) -> None:
    """List research tasks by priority (GEN-040; GEN-032 conflicts included)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    wanted = None if status == "all" else status
    try:
        tasks = queue_module.list_queue(store, status=wanted)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    if not tasks:
        console.print(f"No {status} research tasks.")
        return
    for task in tasks:
        who = ""
        if task.person_id:
            person = store.get_person(task.person_id)
            who = f" — {person_display_name(person)}" if person else ""
        console.print(
            f"  ({task.type}) {task.status} priority {task.priority}{who}: "
            f"{task.due_note or task.id}"
        )


@app.command("scan-gaps")
def scan_gaps(ctx: typer.Context) -> None:
    """Open one task per gap in the tree (GEN-040). Idempotent."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config, auto_sync=True)
    result = queue_module.scan_gaps(store, config=app_config, actor="user")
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
    try:
        pairs = duplicates_module.detect_duplicates(
            store, app_config, llm_client=llm_client
        )
    finally:
        if llm_client is not None:
            llm_client.close()
    if not pairs:
        console.print("No duplicate candidates at or above the review threshold.")
        return
    for pair in pairs:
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
        console.print(
            f"  {name_a} vs {name_b}: score {pair.score}{verdict} "
            f"(name {pair.factors.get('name')} "
            f"dates {pair.factors.get('dates')} "
            f"places {pair.factors.get('places')} "
            f"relatives {pair.factors.get('relatives')})"
        )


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
    reopened = reprioritise(store, app_config)
    if reopened:
        console.print(f"Re-opened {len(reopened)} parked task(s) back in range.")
    tasks = store.list_research_tasks(status="open") + store.list_research_tasks(
        status="in_progress"
    )
    result = plan_tasks(store, tasks, app_config, actor="user")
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
    max_tasks: int = typer.Option(
        1, "--max-tasks", help="How many queue tasks to work this run.",
    ),
) -> None:
    """Work queue tasks with the bounded worker (GEN-048/050).

    Scans for gaps, plans with the configured strategy, and works
    up to ``--max-tasks`` tasks against the enabled source
    providers in ``sources.*`` config (local files, WikiTree,
    Chronicling America; disabled providers are never queried).
    The LLM judge is used only when a real model is configured
    (otherwise results are recorded as leads). Findings go to the
    review queue as proposals — nothing is auto-added.
    """
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config, auto_sync=True)
    llm = get_llm_config()
    llm_client = None
    if not llm.is_placeholder_model:
        try:
            llm_client = build_llm_client(llm)
        except LLMError as exc:
            console.print(f"[yellow]LLM judge unavailable: {exc}[/yellow]")
    worker = Worker(store, app_config, llm_client=llm_client)
    try:
        summary = worker.run_once(max_tasks=max_tasks)
    finally:
        worker.close()
        if llm_client is not None:
            llm_client.close()
    console.print(
        f"Run {run_id}: attempted {summary['tasks_attempted']}, "
        f"done {summary['tasks_done']}, parked {summary['tasks_parked']}, "
        f"blocked {summary['tasks_blocked']}, "
        f"findings {summary['findings']}, proposals {summary['proposals']}, "
        f"errors {summary['errors']}."
    )
    if summary["errors"]:
        raise typer.Exit(code=1)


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
    store = _open_store(app_config)
    claim = store.get_claim(claim_id)
    if claim is None:
        console.print(f"[red]No such claim: {claim_id}[/red]")
        raise typer.Exit(code=1)
    details = citations_module.claim_citation_detail(store, claim_id)
    if not details:
        console.print(f"Claim {claim_id} is unsourced (0 citations).")
        return
    for detail in details:
        console.print(
            f"  {detail.source.title}"
            + (f" p. {detail.citation.page}" if detail.citation.page else "")
            + (f": {detail.citation.quote!r}" if detail.citation.quote else "")
            + (
                f" (evidence: {detail.evidence.file_path})"
                if detail.evidence is not None
                else ""
            )
        )


@app.command()
def unsourced(ctx: typer.Context) -> None:
    """List claims with no citation at all (GEN-030)."""
    obj = ctx.obj or {}
    app_config = _load_app_config(obj.get("config"))
    _, _run_id, _run_dir = _setup_logging(app_config)
    data_dir = Path(app_config.paths.data_dir)
    _require_tree(data_dir)
    store = _open_store(app_config)
    rows = citations_module.list_unsourced_claims(store)
    if not rows:
        console.print("No unsourced claims.")
        return
    for claim in rows:
        who = ""
        if claim.subject_kind == "person":
            person = store.get_person(claim.subject_id)
            who = person_display_name(person) if person is not None else ""
        console.print(
            f"  {claim.id} [{claim.claim_type}] {who}: "
            f"{claim.value_raw or claim.date_raw} {claim.place_raw}"
        )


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
    try:
        text = research_log_module.export_log_markdown(
            store, person_id=person_id, claim_id=claim_id
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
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
    found = conflicts_module.detect_conflicts(store)
    synced = conflicts_module.sync_conflict_tasks(store)
    if not found:
        console.print("No direct contradictions found.")
        return
    for conflict in found:
        who = ""
        if conflict.subject_kind == "person":
            person = store.get_person(conflict.subject_id)
            who = person_display_name(person) if person is not None else ""
        console.print(f"  {who}: {conflict.describe()}")
        sources = conflicts_module.conflict_sources(store, conflict)
        for claim_id, titles in sources.items():
            console.print(f"    claim {claim_id}: {'; '.join(titles) or 'unsourced'}")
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
    proposals = store.list_proposals(status="pending")
    if not proposals:
        console.print("No pending proposals.")
        return
    for proposal in proposals:
        person_id = review_module.proposal_person_id(store, proposal)
        who = ""
        if person_id:
            person = store.get_person(person_id)
            who = person_display_name(person) if person is not None else ""
        console.print(
            f"  {proposal.id} {who}: "
            f"{review_module.proposal_diff(store, proposal)}"
        )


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
    console.print(json.dumps(breakdown, indent=2, sort_keys=True))


@app.command()
def version() -> None:
    """Print the package version."""
    console.print(__version__)


def main() -> None:
    app()

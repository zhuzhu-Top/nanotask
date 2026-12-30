"""NanoTask V2 CLI: run, ui, daemon, inspect, replay, doctor, debug, codegen, db."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import httpx
import typer

from nanotask.acp import McpServerStdio
from nanotask.app import (
    HostRegistry,
    McpToolScope,
    acp_harness,
    coding_harness,
    load_config,
    minimal_harness,
)
from nanotask.cli.supervisor_proc import RELOAD_EXIT_CODE, run_supervised_ui
from nanotask.core import EventKind, RunEvent
from nanotask.gateway import (
    ClientTokenConfig,
    GatewayConfig,
    GatewayRouter,
    UpstreamConfig,
    create_gateway_app,
    load_gateway_config,
)
from nanotask.platform import DirectoryLock, create_secret_store, resolve_app_paths
from nanotask.providers import (
    ProviderKind,
    create_provider,
    infer_api_surface,
)
from nanotask.server import (
    ControlPlaneHub,
    UIProjection,
    create_web_app,
    generate_typescript_protocol,
    serve_ui,
)
from nanotask.server.mcp_bridge import build_bridge_toolkit, serve_mcp_stdio
from nanotask.storage import SQLiteStore

app = typer.Typer(
    name="nanotask",
    help="Cross-platform, microkernel, SDK-first AI agent harness.",
    no_args_is_help=True,
    add_completion=False,
)
debug_app = typer.Typer(help="AI Debug Bridge diagnostics against a live NanoTask server.")
app.add_typer(debug_app, name="debug")


def _build_provider_from_config(
    config_path: Path | None,
    *,
    provider_kind: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_surface: str | None = None,
    reasoning: str | None = None,
) -> Any:
    cfg = load_config(config_path)
    if provider_kind in {"openai", "anthropic", "antigravity", "gateway"}:
        cfg.provider.kind = cast(ProviderKind, provider_kind)
    if base_url:
        cfg.provider.base_url = base_url
    if model:
        cfg.provider.model = model
    if api_surface in {"responses", "chat"}:
        cfg.provider.api_surface = cast(Literal["responses", "chat"], api_surface)
    elif model:
        cfg.provider.api_surface = infer_api_surface(model)
    if reasoning in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
        cfg.provider.reasoning_effort = cast(
            Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"], reasoning
        )

    secrets = create_secret_store(cfg.secret_backend)
    api_key = (
        os.environ.get("NANOTASK_GATEWAY_TOKEN", "").strip()
        or secrets.get(cfg.provider.api_key_ref)
        or None
    )
    if cfg.provider.kind == "anthropic" and not api_key:
        raise typer.BadParameter(f"missing Anthropic API key for {cfg.provider.api_key_ref}")
    resolved_model = (
        model or (cfg.provider.model if cfg.provider.model != "gpt-5.6-sol" else "gemini-4-neon-high")
        if cfg.provider.kind == "antigravity"
        else cfg.provider.model
    )
    resolved_url = (
        base_url or "https://daily-cloudcode-pa.googleapis.com"
        if cfg.provider.kind == "antigravity"
        else cfg.provider.base_url
    )
    resolved_effort = (
        cfg.provider.reasoning_effort
        if (reasoning or cfg.provider.kind not in {"antigravity", "gateway"})
        else "high"
    )
    return create_provider(
        kind=cfg.provider.kind,
        model=resolved_model,
        base_url=resolved_url,
        api_key=api_key,
        api_surface=cfg.provider.api_surface,
        reasoning_effort=resolved_effort,
        timeout=cfg.provider.timeout,
        stall_timeout=cfg.provider.stall_timeout,
        max_retries=cfg.provider.max_retries,
    )


def _build_acp_bridge_servers(
    workspace: Path, *, db_path: Path | None, scope: McpToolScope, expose: bool
) -> tuple[McpServerStdio, ...]:
    if not expose or scope == "none":
        return ()
    args = ["-m", "nanotask", "mcp-bridge", "--workspace", str(workspace), "--scope", scope]
    if db_path is not None:
        args.extend(["--db", str(db_path)])
    return (McpServerStdio(name="nanotask", command=sys.executable, args=args),)


def _build_cli_harness(
    workspace: Path,
    *,
    store: SQLiteStore,
    config_path: Path | None,
    preset: str = "coding",
    target: Any = None,
    backend: str | None = None,
    acp_profile: str | None = None,
    acp_command: str | None = None,
    permission_mode: str | None = None,
    provider_kind: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_surface: str | None = None,
    reasoning: str | None = None,
    db_path: Path | None = None,
) -> Any:
    cfg = load_config(config_path)
    mode = backend if backend in {"provider", "acp"} else cfg.execution_mode
    if mode == "acp":
        acp = cfg.acp
        resolved_perm = (
            permission_mode
            if permission_mode in {"ask", "auto_read", "skip_all"}
            else acp.permission_mode
        )
        return acp_harness(
            workspace,
            profile_id=acp_profile or acp.profile,
            command=acp_command or acp.command,
            extra_args=tuple(acp.args),
            env=acp.env,
            model=model or acp.model,
            effort=reasoning or acp.effort,
            auto_compact_override=acp.auto_compact_override,
            init_timeout=acp.init_timeout,
            mcp_servers=_build_acp_bridge_servers(
                workspace, db_path=db_path, scope=acp.mcp_tool_scope, expose=acp.expose_nanotask_mcp
            ),
            permission_mode=cast(Literal["ask", "auto_read", "skip_all"], resolved_perm),
            context_window_tokens=cfg.context.context_window_tokens,
            store=store,
            target=target,
        )
    provider = _build_provider_from_config(
        config_path,
        provider_kind=provider_kind,
        base_url=base_url,
        model=model,
        api_surface=api_surface,
        reasoning=reasoning,
    )
    if preset == "minimal":
        return minimal_harness(workspace, provider=provider, target=target, store=store)
    return coding_harness(workspace, provider=provider, target=target, store=store)


@app.command()
def run(
    prompt: Annotated[str, typer.Argument(help="Task prompt for the agent.")],
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    preset: Annotated[str, typer.Option("--preset", help="minimal | coding")] = "coding",
    host_id: Annotated[str, typer.Option("--host", help="Host ID (local or ssh://<alias>)")] = "local",
    backend: Annotated[str | None, typer.Option("--backend", help="provider | acp")] = None,
    acp_profile: Annotated[str | None, typer.Option("--acp-profile", help="antigravity | claude_code | codex | opencode | custom_acp")] = None,
    acp_command: Annotated[str | None, typer.Option("--acp-command", help="Override ACP executable command")] = None,
    permission_mode: Annotated[str, typer.Option("--permission-mode", help="ACP headless permission policy: skip_all | auto_read | ask")] = "skip_all",
    provider_kind: Annotated[str | None, typer.Option("--provider-kind", help="openai | anthropic | antigravity | gateway")] = None,
    base_url: Annotated[str | None, typer.Option("--base-url", help="Override provider base URL (e.g. http://127.0.0.1:8765/v1)")] = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    api_surface: Annotated[str | None, typer.Option("--api-surface", help="responses | chat")] = None,
    reasoning: Annotated[str | None, typer.Option("--reasoning", help="off|minimal|low|medium|high|xhigh")] = None,
    config: Annotated[Path | None, typer.Option("--config", "-c")] = None,
    output_format: Annotated[str, typer.Option("--format", help="text | jsonl")] = "text",
) -> None:
    """Run one autonomous task headlessly (local or over SSH)."""

    async def _exec() -> int:
        paths = resolve_app_paths()
        paths.ensure_dirs()
        db_file = paths.data_dir / "nanotask_v2.sqlite3"
        store = SQLiteStore(db_file)
        hosts = HostRegistry()
        target = hosts.create_execution_target(host_id, workspace=str(workspace))
        harness = _build_cli_harness(
            workspace,
            store=store,
            config_path=config,
            preset=preset,
            target=target,
            backend=backend,
            acp_profile=acp_profile,
            acp_command=acp_command,
            permission_mode=permission_mode,
            provider_kind=provider_kind,
            base_url=base_url,
            model=model,
            api_surface=api_surface,
            reasoning=reasoning,
            db_path=db_file,
        )
        if output_format == "jsonl":
            harness.event_bus.add_listener(
                lambda ev: typer.echo(json.dumps(ev.to_dict(), ensure_ascii=False))
            )
        try:
            res = await harness.run(prompt)
            if output_format != "jsonl":
                typer.echo(res.final_text or f"[{res.status.value}] {res.error or ''}")
            return 0 if res.status.value == "completed" else 1
        finally:
            await harness.close()
            store.close()

    raise typer.Exit(asyncio.run(_exec()))


def _build_supervised_ui_args(
    *,
    workspace: Path,
    host: str,
    port: int,
    backend: str | None,
    acp_profile: str | None,
    acp_command: str | None,
    provider_kind: str | None,
    base_url: str | None,
    model: str | None,
    api_surface: str | None,
    reasoning: str | None,
    config: Path | None,
    token: str | None,
    db: Path | None,
) -> list[str]:
    args = ["--workspace", str(workspace), "--host", host, "--port", str(port)]
    pairs = (
        ("--backend", backend),
        ("--acp-profile", acp_profile),
        ("--acp-command", acp_command),
        ("--provider-kind", provider_kind),
        ("--base-url", base_url),
        ("--model", model),
        ("--api-surface", api_surface),
        ("--reasoning", reasoning),
        ("--config", str(config) if config else None),
        ("--token", token),
        ("--db", str(db) if db else None),
    )
    for flag, val in pairs:
        if val:
            args.extend([flag, val])
    return args


@app.command()
def ui(
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    host: Annotated[str, typer.Option("--host", help="Bind address (default 0.0.0.0 for remote access)")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port", "-p", help="UI port (default 8787 to avoid CodeBuddy proxy 8765)")] = 8787,
    backend: Annotated[str | None, typer.Option("--backend", help="provider | acp")] = None,
    acp_profile: Annotated[str | None, typer.Option("--acp-profile")] = None,
    acp_command: Annotated[str | None, typer.Option("--acp-command")] = None,
    provider_kind: Annotated[str | None, typer.Option("--provider-kind", help="openai | anthropic | antigravity | gateway")] = None,
    base_url: Annotated[str | None, typer.Option("--base-url", help="Override provider base URL")] = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    api_surface: Annotated[str | None, typer.Option("--api-surface", help="responses | chat")] = None,
    reasoning: Annotated[str | None, typer.Option("--reasoning")] = None,
    config: Annotated[Path | None, typer.Option("--config", "-c")] = None,
    token: Annotated[str | None, typer.Option("--token", help="Optional Bearer token (disabled by default)")] = None,
    db: Annotated[Path | None, typer.Option("--db", help="Custom SQLite database path (isolated Canary/dev mode)")] = None,
    supervised: Annotated[bool, typer.Option("--supervised", help="Run under watchdog supervisor for safe hot-reload & auto-rollback")] = False,
) -> None:
    """Start the NanoTask V2 Web UI & AI Debug Bridge (binds 0.0.0.0 by default, no token required)."""
    if supervised and os.environ.get("NANOTASK_SUPERVISED") != "1":
        child_args = _build_supervised_ui_args(
            workspace=workspace,
            host=host,
            port=port,
            backend=backend,
            acp_profile=acp_profile,
            acp_command=acp_command,
            provider_kind=provider_kind,
            base_url=base_url,
            model=model,
            api_surface=api_surface,
            reasoning=reasoning,
            config=config,
            token=token,
            db=db,
        )
        rc = run_supervised_ui(child_args, port=port, repo_root=workspace)
        raise typer.Exit(rc)

    from aiohttp import web

    paths = resolve_app_paths()
    paths.ensure_dirs()
    lock_ctx: Any = DirectoryLock(paths.data_dir) if db is None else contextlib.nullcontext()
    db_path = db if db is not None else (paths.data_dir / "nanotask_v2.sqlite3")
    with lock_ctx:
        store = SQLiteStore(db_path)
        hosts = HostRegistry()
        local_harness = _build_cli_harness(
            workspace,
            store=store,
            config_path=config,
            backend=backend,
            acp_profile=acp_profile,
            acp_command=acp_command,
            provider_kind=provider_kind,
            base_url=base_url,
            model=model,
            api_surface=api_surface,
            reasoning=reasoning,
            db_path=db_path,
        )
        hub = ControlPlaneHub(harness=local_harness, hosts=hosts)
        web_app, active_token = create_web_app(hub, token=token)
        suffix = f"/?token={active_token}" if active_token else "/"
        typer.echo(f"NanoTask V2 UI: http://{host}:{port}{suffix} (local: http://127.0.0.1:{port}{suffix})")
        if local_harness.is_acp:
            typer.echo(f"Backend: ACP ({hub.projection.snapshot.settings.acp.profile})")
        else:
            prov = local_harness.engine.provider
            typer.echo(f"Provider: {prov.model} ({getattr(prov, 'api_surface', 'anthropic')})")

        async def _serve_until_stop() -> None:
            runner = web.AppRunner(web_app, shutdown_timeout=2.0)
            await runner.setup()
            site = web.TCPSite(runner, host=host, port=port)
            await site.start()
            connect_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
            hub.set_hub_endpoint(f"http://{connect_host}:{port}", active_token)
            stop_event = asyncio.Event()
            if os.environ.get("NANOTASK_SUPERVISED") == "1":
                hub.set_reload_trigger(stop_event.set)
            try:
                await stop_event.wait()
            except asyncio.CancelledError:
                pass
            finally:
                await runner.cleanup()

        try:
            asyncio.run(_serve_until_stop())
        except KeyboardInterrupt:
            pass
        finally:
            store.close()
        if hub.reload_requested:
            raise typer.Exit(RELOAD_EXIT_CODE)


@app.command()
def daemon(
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    host: Annotated[str, typer.Option("--host")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port", "-p")] = 8787,
    base_url: Annotated[str | None, typer.Option("--base-url")] = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    config: Annotated[Path | None, typer.Option("--config", "-c")] = None,
    token: Annotated[str | None, typer.Option("--token")] = None,
) -> None:
    """Start a headless remote daemon printing `READY`."""
    paths = resolve_app_paths()
    paths.ensure_dirs()
    store = SQLiteStore(paths.data_dir / "nanotask_v2.sqlite3")
    provider = _build_provider_from_config(config, base_url=base_url, model=model)
    harness = coding_harness(workspace, provider=provider, store=store)
    try:
        serve_ui(
            harness,
            host=host,
            port=port,
            token=token,
            hosts=HostRegistry(discover_ssh_config=False),
            daemon_handshake=True,
        )
    finally:
        store.close()


@app.command()
def inspect(
    run_id: Annotated[str, typer.Argument(help="Run ID to inspect from SQLite.")],
    db_path: Annotated[Path | None, typer.Option("--db")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect a run's authoritative projected timeline, context meter, tool calls, and errors."""

    async def _run() -> None:
        database = db_path or (resolve_app_paths().data_dir / "nanotask_v2.sqlite3")
        if not database.exists():
            raise typer.BadParameter(f"database not found: {database}")
        store = SQLiteStore(database)
        try:
            events = await store.list_events(run_id)
            if not events:
                raise typer.BadParameter(f"no events found for run_id: {run_id}")
            proj = UIProjection()
            snap = proj.apply_events(events)
            run_view = snap.runs[run_id]
            if as_json:
                typer.echo(json.dumps(run_view.model_dump(mode="json"), ensure_ascii=False, indent=2))
            else:
                typer.echo(
                    f"run={run_view.run_id} status={run_view.status} turns={run_view.turn} "
                    f"context={run_view.context.occupancy_pct}% cache={run_view.context.cache_hit_pct}%"
                )
                for entry in run_view.timeline:
                    typer.echo(f"  [seq={entry.seq} t={entry.turn} {entry.kind}] {entry.text[:140]}")
        finally:
            store.close()

    asyncio.run(_run())


@app.command()
def replay(
    events_file: Annotated[Path, typer.Argument(help="Path to an events.jsonl fixture file.")],
    as_json: Annotated[bool, typer.Option("--json/--text")] = True,
) -> None:
    """Deterministically replay a recorded events.jsonl into an authoritative UIStateSnapshot."""
    if not events_file.exists():
        raise typer.BadParameter(f"events file not found: {events_file}")
    events: list[RunEvent] = []
    for line in events_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        events.append(
            RunEvent(
                run_id=str(row["run_id"]),
                seq=int(row["seq"]),
                kind=EventKind(row["kind"]),
                payload=dict(row.get("payload", {})),
                timestamp=str(row.get("timestamp", "")),
            )
        )
    snap = UIProjection().apply_events(events)
    if as_json:
        typer.echo(json.dumps(snap.model_dump(mode="json"), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"replayed {len(events)} events across {len(snap.runs)} run(s), seq={snap.seq}")


@app.command()
def doctor(
    as_json: Annotated[bool, typer.Option("--json")] = False,
    probe: Annotated[bool, typer.Option("--probe", help="Actively probe provider /models endpoint")] = False,
    base_url: Annotated[str | None, typer.Option("--base-url")] = None,
    config: Annotated[Path | None, typer.Option("--config", "-c")] = None,
) -> None:
    """Diagnose platform paths, optional extras, SSH config discovery, database, and provider health."""
    paths = resolve_app_paths()
    hosts = HostRegistry()
    extras: dict[str, bool] = {
        mod: importlib.util.find_spec(mod) is not None
        for mod in ("aiohttp", "mcp", "keyring")
    }

    provider_probe: dict[str, Any] | None = None
    if probe:
        async def _probe() -> dict[str, Any]:
            prov = _build_provider_from_config(config, base_url=base_url)
            try:
                if hasattr(prov, "health"):
                    cap = await prov.health()
                    return {"healthy": cap.healthy, "models": list(cap.models), "api_surface": cap.api_surface}
                return {"healthy": False, "error": "provider does not support health probe"}
            finally:
                await prov.close()

        provider_probe = asyncio.run(_probe())

    report: dict[str, Any] = {
        "python": sys.version.split()[0],
        "home": str(paths.home),
        "database_exists": (paths.data_dir / "nanotask_v2.sqlite3").exists(),
        "extras": extras,
        "discovered_hosts": [h.id for h in hosts.list_hosts()],
    }
    if provider_probe is not None:
        report["provider_probe"] = provider_probe
    if as_json:
        typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for k, v in report.items():
            typer.echo(f"{k}: {v}")


@app.command()
def codegen(
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("ui/src/generated/protocol.ts"),
    check: Annotated[bool, typer.Option("--check", help="Fail with exit code 1 if file is out of date.")] = False,
) -> None:
    """Generate TypeScript protocol types from Pydantic schemas (or verify zero drift with --check)."""
    rendered = generate_typescript_protocol()
    if check:
        if not out.exists() or out.read_text(encoding="utf-8") != rendered:
            typer.echo(f"DRIFT DETECTED: {out} is out of date; run `nanotask codegen`", err=True)
            raise typer.Exit(1)
        typer.echo(f"OK: {out} is up to date")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rendered, encoding="utf-8")
    typer.echo(f"Wrote {out}")


@app.command()
def db(
    db_path: Annotated[Path | None, typer.Option("--db")] = None,
    prune_deltas: Annotated[bool, typer.Option("--prune-deltas")] = False,
    prune_checkpoints: Annotated[bool, typer.Option("--prune-checkpoints")] = False,
    checkpoint: Annotated[bool, typer.Option("--checkpoint")] = False,
    vacuum: Annotated[bool, typer.Option("--vacuum")] = False,
) -> None:
    """Inspect or maintain the V2 SQLite database."""

    async def _run() -> None:
        database = db_path or (resolve_app_paths().data_dir / "nanotask_v2.sqlite3")
        if not database.exists():
            raise typer.BadParameter(f"database not found: {database}")
        store = SQLiteStore(database)
        try:
            if prune_deltas:
                typer.echo(f"pruned_deltas: {await store.prune_stream_deltas()}")
            if prune_checkpoints:
                typer.echo(f"pruned_checkpoints: {await store.prune_old_checkpoints()}")
            if checkpoint:
                typer.echo(f"wal_checkpoint: {await store.wal_checkpoint()}")
            if vacuum:
                await store.vacuum()
                typer.echo("vacuum: ok")
            typer.echo(f"stats: {json.dumps(await store.stats())}")
        finally:
            store.close()

    asyncio.run(_run())


@debug_app.command("ui-state")
def debug_ui_state(
    url: Annotated[str, typer.Option("--url")] = "http://127.0.0.1:8787",
    token: Annotated[str | None, typer.Option("--token", envvar="NANOTASK_TOKEN")] = None,
    diff: Annotated[bool, typer.Option("--diff")] = False,
) -> None:
    """Query the live AI Debug Bridge for authoritative projection, frontend telemetry, and state diff."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = httpx.get(
        f"{url.rstrip('/')}/api/debug/ui-state",
        params={"diff": "1" if diff else "0"},
        headers=headers,
        timeout=10.0,
    )
    resp.raise_for_status()
    typer.echo(json.dumps(resp.json(), ensure_ascii=False, indent=2))


@debug_app.command("ui-action")
def debug_ui_action(
    action_json: Annotated[str, typer.Argument(help="JSON object describing semantic UI store action.")],
    url: Annotated[str, typer.Option("--url")] = "http://127.0.0.1:8787",
    token: Annotated[str | None, typer.Option("--token", envvar="NANOTASK_TOKEN")] = None,
) -> None:
    """Dispatch a semantic action to the connected UI store via AI Debug Bridge."""
    payload = json.loads(action_json)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = httpx.post(
        f"{url.rstrip('/')}/api/debug/ui-action",
        json=payload,
        headers=headers,
        timeout=10.0,
    )
    resp.raise_for_status()
    typer.echo(json.dumps(resp.json(), ensure_ascii=False, indent=2))


@app.command("gateway")
def gateway_serve(
    config: Annotated[Path | None, typer.Option("--config", "-c", help="Path to gateway.toml / gateway.json")] = None,
    host: Annotated[str | None, typer.Option("--host", help="Bind address (e.g. 0.0.0.0 for LAN)")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="Gateway port (default 8766)")] = None,
    antigravity: Annotated[bool, typer.Option("--antigravity/--no-antigravity", help="Expose local Antigravity OAuth upstream when --config is omitted")] = True,
    openai_url: Annotated[str | None, typer.Option("--openai-url", help="Optional additional OpenAI-compatible upstream URL (e.g. http://127.0.0.1:8765/v1)")] = None,
    client_entry: Annotated[list[str] | None, typer.Option("--client", help="Colleague token in 'user:token' format (repeatable)")] = None,
    admin_token: Annotated[str | None, typer.Option("--admin-token", help="Bearer token for /admin/usage")] = None,
    usage_log: Annotated[Path | None, typer.Option("--usage-log", help="Optional JSONL metadata-only usage log path")] = None,
) -> None:
    """Start the isolated LAN Model Gateway (LLM inference only; zero host file/shell access)."""
    from aiohttp import web

    if config is not None:
        cfg = load_gateway_config(config)
        if host is not None or port is not None:
            cfg = cfg.model_copy(update={
                **({"host": host} if host is not None else {}),
                **({"port": port} if port is not None else {}),
            })
            GatewayConfig.model_validate(cfg.model_dump())
    else:
        upstreams: list[UpstreamConfig] = []
        if antigravity:
            upstreams.append(
                UpstreamConfig(
                    id="antigravity",
                    kind="antigravity",
                    models=["gemini-*", "claude-*"],
                )
            )
        if openai_url:
            upstreams.append(
                UpstreamConfig(
                    id="openai",
                    kind="openai",
                    base_url=openai_url,
                    models=["*"],
                )
            )
        if not upstreams:
            raise typer.BadParameter("configure at least one upstream via --config, --antigravity, or --openai-url")
        clients: list[ClientTokenConfig] = []
        for entry in client_entry or ():
            user, sep, tok = entry.partition(":")
            if not sep or not user.strip() or not tok.strip():
                raise typer.BadParameter(f"invalid --client {entry!r}; expected 'user:token'")
            clients.append(ClientTokenConfig(user=user.strip(), token=tok.strip()))
        cfg = GatewayConfig(
            host=host or "127.0.0.1",
            port=port or 8766,
            admin_token=admin_token or "",
            usage_log_path=str(usage_log) if usage_log else "",
            upstreams=upstreams,
            clients=clients,
        )

    router = GatewayRouter(cfg)
    gw_app = create_gateway_app(router)
    typer.echo(
        f"NanoTask Model Gateway: http://{cfg.host}:{cfg.port}/ "
        f"(upstreams={[u.id for u in cfg.upstreams]}, clients={len(cfg.clients)})"
    )
    web.run_app(gw_app, host=cfg.host, port=cfg.port, print=None)


@app.command("mcp-bridge")
def mcp_bridge(
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    scope: Annotated[str, typer.Option("--scope", help="remote_and_selfdev | all")] = "remote_and_selfdev",
    read_only: Annotated[bool, typer.Option("--read-only")] = False,
    db_path: Annotated[Path | None, typer.Option("--db")] = None,
    hosts_json: Annotated[str, typer.Option("--hosts-json")] = "",
    hub_url: Annotated[str, typer.Option("--hub-url")] = "",
    deny_tool: Annotated[list[str] | None, typer.Option("--deny-tool")] = None,
    redact_secrets: Annotated[bool, typer.Option("--redact-secrets/--no-redact-secrets")] = True,
    self_dev: Annotated[bool, typer.Option("--self-dev/--no-self-dev")] = True,
) -> None:
    """Run NanoTask stdio MCP bridge for ACP agents (exposes SSH/SelfDev/Pack tools)."""
    if scope not in {"remote_and_selfdev", "all"}:
        raise typer.BadParameter(f"invalid bridge scope: {scope!r}")
    hub_token = os.environ.get("NANOTASK_HUB_TOKEN", "")

    async def _serve() -> None:
        toolkit = await build_bridge_toolkit(
            workspace=workspace,
            scope=cast(McpToolScope, scope),
            read_only=read_only,
            db_path=db_path,
            hosts_json=hosts_json,
            deny_tools=tuple(deny_tool or ()),
            redact_secrets=redact_secrets,
            self_dev_enabled=self_dev,
            hub_url=hub_url,
            hub_token=hub_token,
        )
        await serve_mcp_stdio(toolkit)

    asyncio.run(_serve())


if __name__ == "__main__":
    app()

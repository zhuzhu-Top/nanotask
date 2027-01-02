"""Built-in clean presets: minimal() (Freehand-style) and coding()."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from nanotask.acp import AcpSessionPool, McpServerStdio
from nanotask.app.acp_driver import AcpRunDriver, PermissionMode
from nanotask.app.builder import Harness, HarnessBuilder
from nanotask.app.handle import RunHandle
from nanotask.app.rules import discover_workspace_rules, discover_workspace_skill_dirs
from nanotask.core import (
    ExecutionTarget,
    Provider,
    RunBudget,
    RunEvent,
    RunResult,
    RunState,
    RunStatus,
    Store,
)
from nanotask.packs import (
    BackgroundProcessManager,
    ChildRunRequest,
    ContextPack,
    FsPack,
    GitIsoPack,
    GuardrailPack,
    HostDirectory,
    MCPGateway,
    MCPPack,
    MemoryGraphReader,
    MemoryPack,
    PolicyPack,
    PolicyRule,
    ReloadCallback,
    RemoteHostsPack,
    SelfDevManager,
    SelfDevPack,
    ShellPack,
    SkillsPack,
    SubagentPack,
    SubagentRegistry,
)
from nanotask.packs.shell import ExecRecorder
from nanotask.packs.subagents import BudgetWrapUpHook
from nanotask.packs.web import WebPack
from nanotask.platform import LocalTarget, SSHTarget, local_shell_info, resolve_app_paths
from nanotask.storage import InMemoryStore


def minimal_harness(
    workspace: str | Path,
    *,
    provider: Provider,
    target: ExecutionTarget | None = None,
    store: Store | None = None,
    budget: RunBudget | None = None,
) -> Harness:
    """Bitter-Lesson minimal preset: one shell pack, self-managed context, and meter."""
    paths = resolve_app_paths()
    exec_target = target or LocalTarget(workspace, extra_read_roots=(paths.artifacts_dir,))
    builder = (
        HarnessBuilder(target=exec_target)
        .with_provider(provider)
        .with_system_prompt(
            f"You are an autonomous agent working in workspace: {exec_target.workspace}. "
            "Use your tools directly to inspect, build, and verify results."
        )
        .with_pack(ShellPack(exec_target))
        .with_pack(ContextPack(artifacts_dir=paths.artifacts_dir, allow_self_manage=True))
        .with_pack(PolicyPack(default_action="allow"))
    )
    if store is not None:
        builder.with_store(store)
    if budget is not None:
        builder.with_budget(budget)
    return builder.build()


def _build_coding_system_prompt(
    exec_target: ExecutionTarget,
    *,
    read_only: bool,
    host_directory: HostDirectory | None,
    custom_system_prompt: str,
    preloaded_skill_bodies: Sequence[tuple[str, str]],
    has_memory_graph: bool = False,
) -> str:
    mode_note = (
        "\n[READ-ONLY MODE]\n"
        "Inspect, search, and analyze only. Do NOT create, modify, move, or delete any local or remote files, "
        "do NOT run mutating shell commands (such as rm, mv, sed -i, redirects, git commit/reset/checkout), "
        "and do NOT transfer or mutate state."
        if read_only
        else ""
    )
    memory_note = (
        "\n[Shared Memory Graph]\n"
        "An independent background auditor continuously compiles your execution history, dead ends, root causes, "
        "and reusable pitfalls into a persistent Memory Graph. Whenever you need prior attempts, ruled-out paths, "
        "or cross-session project experience (especially after long runs or on a fresh session), call "
        "`memory_search` / `memory_trace` instead of repeating failed investigations."
        if has_memory_graph
        else ""
    )
    sys_parts = [
        f"You are a software engineering and research agent. Your default workspace is '{exec_target.name}' "
        f"at '{exec_target.workspace}'. Read before editing, prefer surgical patches, and verify changes.\n\n"
        "<maximize_parallel_tool_calls>\n"
        "- NEVER waste turns issuing one tiny independent read/check per turn. Every round-trip costs 10-25s.\n"
        "- Batch independent read-only calls (`read`, `list_dir`, `view_image`, and `exec(..., read_only=True)`) "
        "in parallel in a single turn whenever there are no data dependencies between them.\n"
        "- When running multiple related read-only shell diagnostics on the same target or SSH host "
        "(logs, process state, symbols, configs, git status), combine them into ONE cohesive shell/python "
        "script inside a single `exec(..., read_only=True)` call instead of 3-5 separate turns.\n"
        "- Keep `exec` output high-signal and bounded (`rg`, `git grep`, `head`, `tail`, targeted filters); "
        "never run unbounded recursive `grep -rn` across giant build/tmp trees that hit the 60s timeout or "
        "flood context. Pass explicit `timeout` (up to `600`) for long builds/tests.\n"
        "- Pass all edited file paths together in one `read_lints(paths=[...])` call.\n"
        "</maximize_parallel_tool_calls>\n\n"
        "<maximize_context_understanding>\n"
        "- Gather the FULL picture before editing or running heavy verification loops: trace definitions, "
        "callers, error paths, and binary/framework symbols completely in one pass.\n"
        "- For unknown binaries, private frameworks, or XPC/protocol interfaces, dump the relevant symbol table, "
        "strings, or disassembly up front instead of guessing names/casing across multiple edit-fail turns.\n"
        "- Fast verification first: before triggering slow physical loops (VM reboot, image mount, full deploy), "
        "verify syntax/compilation locally first (e.g., compiler syntax check, targeted build, or unit test) "
        "so slow restarts are never wasted on typos or type errors.\n"
        "- For broad multi-module investigation, cross-device checks, or independent reviews, proactively "
        "delegate parallel read-only exploration via `spawn_subagent(role=\"explore\", background=True, ...)` "
        "and collect with `subagent(action=\"wait\")` so your main context stays lean and fast.\n"
        "</maximize_context_understanding>"
        f"{memory_note}{mode_note}"
    ]
    if host_directory is not None:
        host_lines = []
        for item in host_directory.list_hosts_info():
            status = "connected" if item.get("connected") else "idle"
            os_tag = f" ({item['os_info']})" if item.get("os_info") else ""
            host_lines.append(
                f"- {item['id']} -> {item.get('host', 'localhost')} | workspace={item.get('workspace', '.')} | {status}{os_tag}"
            )
        sys_parts.append(
            "[Multi-Device Collaboration]\n"
            "This session is NOT restricted to a single device. You can inspect, connect, edit, run commands, "
            "and transfer files across ALL configured local & SSH devices within the same conversation using "
            "`host_list`, `host_connect`, and `host_transfer`, and the `host` argument on file tools and `exec` "
            "(accepting short names like 'mac', 'ios', 'android', 'local').\n"
            f"Configured devices:\n{chr(10).join(host_lines)}"
        )
    if isinstance(exec_target, LocalTarget):
        sh_info = local_shell_info()
        sys_parts.append(
            f"[Local Execution Environment]\n"
            f"OS: {sh_info['os']} | `exec` shell: {sh_info['shell']} "
            f"(use {sh_info['shell']} syntax, NOT PowerShell cmdlets when shell is cmd.exe) | "
            f"Active Python: {sh_info['python']}"
        )
        for rule_label, rule_body in discover_workspace_rules(exec_target.workspace):
            sys_parts.append(f"[Workspace Rule: {rule_label}]\n{rule_body}")
    if custom_system_prompt.strip():
        sys_parts.append(f"[User Global Instructions]\n{custom_system_prompt.strip()}")
    for skill_name, skill_body in preloaded_skill_bodies:
        sys_parts.append(f"[Preloaded Skill: {skill_name}]\n{skill_body}")
    return "\n\n".join(sys_parts)


def _clone_provider_for_model(provider: Provider, requested_model: str) -> tuple[Provider, bool]:
    """Return (provider_to_use, owns_provider) honoring optional subagent model override."""
    target = requested_model.strip()
    if not target:
        return provider, False
    with_model_fn = getattr(provider, "with_model", None)
    if callable(with_model_fn):
        cloned: Any = with_model_fn(target)
        return cloned, cloned is not provider
    return provider, False


def _partial_child_summary(state: RunState, status: RunStatus) -> str:
    """Recover pinned facts and last assistant text when a child terminates without final_text."""
    sections: list[str] = []
    if state.pinned_facts:
        sections.append("Pinned facts:\n" + "\n".join(f"- {f}" for f in state.pinned_facts[-12:]))
    for msg in reversed(state.messages):
        if msg.role == "assistant":
            text = msg.plain_text().strip()
            if text:
                sections.append(f"Last assistant note (turn {msg.turn}):\n{text[:1200]}")
                break
    if not sections:
        return ""
    return f"[Partial child output before {status.value}]\n" + "\n\n".join(sections)


def _make_subagent_pack(
    *,
    exec_target: ExecutionTarget,
    provider: Provider,
    store: Store,
    budget: RunBudget | None,
    context_window: int,
    mcp_gateway: MCPGateway | None,
    skill_paths: Sequence[str | Path],
    preloaded_skill_bodies: Sequence[tuple[str, str]],
    custom_system_prompt: str,
    exec_policy: str,
    ask_tools: Iterable[str],
    deny_tools: Iterable[str],
    media_retention_turns: int,
    process_manager: BackgroundProcessManager | None,
    host_directory: HostDirectory | None,
    exec_recorder: ExecRecorder | None,
    subagent_registry: SubagentRegistry | None,
    child_event_listener: Callable[[RunEvent], Awaitable[None] | None] | None,
    on_child_handle: Callable[[RunHandle], None] | None,
) -> SubagentPack:
    async def _spawn_child(req: ChildRunRequest, admission: AbstractAsyncContextManager[None]) -> RunResult:
        requested = req.max_turns if req.max_turns > 0 else req.role.default_max_turns
        parent_cap = budget.max_turns if budget is not None else 0
        child_max_turns = min(parent_cap, requested) if parent_cap > 0 else requested
        child_budget = RunBudget(
            max_turns=child_max_turns,
            context_window_tokens=context_window,
        )
        child_host_id = exec_target.name
        child_target = exec_target
        if req.host and host_directory is not None:
            child_host_id = host_directory.resolve_host_id(req.host)
            child_target = host_directory.get_target(child_host_id)

        child_provider, owns_provider = _clone_provider_for_model(provider, req.model)
        child_model_name = str(getattr(child_provider, "model", "") or req.model)
        child = coding_harness(
            child_target.workspace,
            provider=child_provider,
            target=child_target,
            store=store,
            budget=child_budget,
            read_only=not req.role.can_write,
            enable_subagents=False,
            mcp_gateway=mcp_gateway,
            skill_paths=skill_paths,
            preloaded_skill_bodies=preloaded_skill_bodies,
            custom_system_prompt=custom_system_prompt,
            exec_policy=exec_policy,
            ask_tools=ask_tools,
            deny_tools=deny_tools,
            media_retention_turns=media_retention_turns,
            process_manager=process_manager,
            host_directory=host_directory,
            exec_recorder=exec_recorder,
            child_event_listener=child_event_listener,
        )
        if child_event_listener is not None:
            child.event_bus.add_listener(child_event_listener)
        child.engine.hooks.add(BudgetWrapUpHook(child_max_turns))
        handle = child.start(
            f"[Role: {req.role.name} | Scope: {req.scope}]\n{req.prompt}",
            user_metadata={"display_prompt": req.prompt},
            run_id=req.child_run_id,
            thread_id=req.thread_id or None,
            cancel=req.cancel,
            admission=admission,
            metadata={
                "host_id": child_host_id, "workspace": child_target.workspace, "role": req.role.name,
                "background": req.background, "read_only": not req.role.can_write, "model": child_model_name,
            },
        )
        handle.state.parent_run_id = req.parent_run_id
        handle.state.pack_data["subagent_depth"] = req.depth
        handle.state.pack_data["root_run_id"] = req.root_run_id
        try:
            if on_child_handle is not None:
                on_child_handle(handle)
            res = await asyncio.shield(handle.wait())
            if not res.final_text and res.status != RunStatus.COMPLETED:
                partial = _partial_child_summary(handle.state, res.status)
                if partial:
                    res = RunResult(
                        run_id=res.run_id, status=res.status, outcome=res.outcome,
                        final_text=partial, error=res.error, turns=res.turns,
                        usage=res.usage, artifacts=res.artifacts,
                    )
            return res
        finally:
            if not handle.done:
                handle.cancel("child runner stopped")
                await asyncio.gather(handle.wait(), return_exceptions=True)
            if owns_provider:
                close_fn = getattr(child_provider, "close", None)
                if callable(close_fn):
                    await close_fn()

    return SubagentPack(
        _spawn_child,
        max_depth=2,
        max_concurrency=3,
        registry=subagent_registry,
    )


def _has_git_context(target: ExecutionTarget) -> bool:
    if isinstance(target, SSHTarget):
        return True
    if not isinstance(target, LocalTarget):
        return False
    root = Path(target.workspace).resolve()
    return any((parent / ".git").exists() for parent in (root, *root.parents))


def _host_resolver(directory: HostDirectory) -> Callable[[str], ExecutionTarget]:
    def resolve(host: str) -> ExecutionTarget:
        return directory.get_target(directory.resolve_host_id(host))

    return resolve


def coding_harness(
    workspace: str | Path,
    *,
    provider: Provider,
    target: ExecutionTarget | None = None,
    store: Store | None = None,
    budget: RunBudget | None = None,
    read_only: bool = False,
    enable_subagents: bool = True,
    mcp_gateway: MCPGateway | None = None,
    skill_paths: Sequence[str | Path] = (),
    preloaded_skill_bodies: Sequence[tuple[str, str]] = (),
    custom_system_prompt: str = "",
    exec_policy: str = "allow",
    ask_tools: Iterable[str] = (),
    deny_tools: Iterable[str] = (),
    media_retention_turns: int = 3,
    process_manager: BackgroundProcessManager | None = None,
    host_directory: HostDirectory | None = None,
    exec_recorder: ExecRecorder | None = None,
    subagent_registry: SubagentRegistry | None = None,
    child_event_listener: Callable[[RunEvent], Awaitable[None] | None] | None = None,
    on_child_handle: Callable[[RunHandle], None] | None = None,
    selfdev_manager: SelfDevManager | None = None,
    self_dev_enabled: bool = False,
    on_selfdev_reload: ReloadCallback | None = None,
    memory_graph: MemoryGraphReader | None = None,
    memory_scope: str = "",
) -> Harness:
    """Full-featured engineering harness: Fs + Shell + Git + Hosts + Context + Memory + Policy + Skills + MCP + Subagents + Guardrails."""
    # The trace tool and child harnesses must read from the same store the engine writes to.
    if store is None:
        store = InMemoryStore()
    paths = resolve_app_paths()
    exec_target = target or LocalTarget(workspace, extra_read_roots=(paths.artifacts_dir,))
    system_prompt = _build_coding_system_prompt(
        exec_target,
        read_only=read_only,
        host_directory=host_directory,
        custom_system_prompt=custom_system_prompt,
        preloaded_skill_bodies=preloaded_skill_bodies,
        has_memory_graph=memory_graph is not None,
    )

    rules: list[PolicyRule] = []
    if exec_policy in {"ask", "deny"}:
        for pat in ("exec", "process"):
            rules.append(
                PolicyRule(
                    tool_pattern=pat,
                    action="ask" if exec_policy == "ask" else "deny",
                    risk="high",
                    reason=f"Shell execution policy is set to '{exec_policy}'",
                )
            )

    target_resolver = _host_resolver(host_directory) if host_directory is not None else None
    shell_pack = ShellPack(
        exec_target,
        logs_dir=paths.logs_dir if isinstance(exec_target, LocalTarget) and process_manager is None else None,
        target_resolver=target_resolver,
        exec_recorder=exec_recorder,
    )
    if process_manager is not None and isinstance(exec_target, LocalTarget):
        shell_pack.bg = process_manager

    context_window = budget.context_window_tokens if budget is not None else 128_000
    builder = (
        HarnessBuilder(target=exec_target)
        .with_provider(provider)
        .with_store(store)
        .with_system_prompt(system_prompt)
        .with_pack(FsPack(exec_target, read_only=False, target_resolver=target_resolver))
        .with_pack(WebPack())
        .with_pack(
            ContextPack(
                artifacts_dir=paths.artifacts_dir,
                context_window_tokens=context_window,
                media_retention_turns=media_retention_turns,
                compaction_provider=provider,
            )
        )
        .with_pack(
            PolicyPack(
                rules=rules,
                ask_tools=ask_tools,
                deny_tools=deny_tools,
                default_action="allow",
            )
        )
        .with_pack(GuardrailPack())
    )
    if _has_git_context(exec_target):
        builder.with_pack(GitIsoPack(exec_target))
    builder.with_pack(shell_pack)
    builder.with_pack(
        SelfDevPack(
            exec_target,
            read_only=False,
            store=store,
            manager=selfdev_manager,
            self_dev_enabled=self_dev_enabled,
            on_reload=on_selfdev_reload,
        )
    )
    if host_directory is not None:
        builder.with_pack(RemoteHostsPack(host_directory, read_only=False))
    merged_skill_paths = list(skill_paths)
    if isinstance(exec_target, LocalTarget):
        for local_sd in discover_workspace_skill_dirs(exec_target.workspace):
            if str(local_sd) not in {str(p) for p in merged_skill_paths}:
                merged_skill_paths.append(local_sd)
    if merged_skill_paths:
        builder.with_pack(SkillsPack(paths=merged_skill_paths))
    if mcp_gateway is not None:
        builder.with_pack(MCPPack(mcp_gateway))
    if memory_graph is not None:
        scope_id = memory_scope.strip() or f"{exec_target.name}:{exec_target.workspace}"
        builder.with_pack(MemoryPack(memory_graph, scope=scope_id))

    if enable_subagents:
        builder.with_pack(
            _make_subagent_pack(
                exec_target=exec_target,
                provider=provider,
                store=store,
                budget=budget,
                context_window=context_window,
                mcp_gateway=mcp_gateway,
                skill_paths=skill_paths,
                preloaded_skill_bodies=preloaded_skill_bodies,
                custom_system_prompt=custom_system_prompt,
                exec_policy=exec_policy,
                ask_tools=ask_tools,
                deny_tools=deny_tools,
                media_retention_turns=media_retention_turns,
                process_manager=process_manager,
                host_directory=host_directory,
                exec_recorder=exec_recorder,
                subagent_registry=subagent_registry,
                child_event_listener=child_event_listener,
                on_child_handle=on_child_handle,
            )
        )
    if budget is not None:
        builder.with_budget(budget)
    return builder.build()


def acp_harness(
    workspace: str | Path,
    *,
    profile_id: str = "antigravity",
    command: str = "",
    extra_args: Sequence[str] = (),
    env: dict[str, str] | None = None,
    model: str = "",
    effort: str = "",
    auto_compact_override: str = "",
    init_timeout: float | None = None,
    mcp_servers: Sequence[McpServerStdio] = (),
    advertised_tools: Sequence[str] = (),
    permission_mode: PermissionMode = "skip_all",
    ask_tools: Iterable[str] = (),
    deny_tools: Iterable[str] = (),
    self_dev_enabled: bool = False,
    context_window_tokens: int = 128_000,
    custom_system_prompt: str = "",
    skill_paths: Sequence[str | Path] = (),
    preloaded_skill_bodies: Sequence[tuple[str, str]] = (),
    host_directory: HostDirectory | None = None,
    read_only: bool = False,
    pool: AcpSessionPool | None = None,
    store: Store | None = None,
    target: ExecutionTarget | None = None,
) -> Harness:
    """Harness backed by an external ACP agent process (e.g. `agy acp`, Claude Code, Codex)."""
    from nanotask.core import EventBus

    active_store = store or InMemoryStore()
    bus = EventBus()
    paths = resolve_app_paths()
    exec_target = target or LocalTarget(workspace, extra_read_roots=(paths.artifacts_dir,))
    local_ws = str(Path(workspace).resolve()) if isinstance(exec_target, LocalTarget) else str(Path.cwd())
    system_prompt = _build_coding_system_prompt(
        exec_target,
        read_only=read_only,
        host_directory=host_directory,
        custom_system_prompt=custom_system_prompt,
        preloaded_skill_bodies=preloaded_skill_bodies,
    )
    if (Path(local_ws) / "nanotask").is_dir() and self_dev_enabled:
        system_prompt = (
            f"{system_prompt}\n\n"
            "[NanoTask Self-Iteration via `nanotask` MCP Server]\n"
            "This workspace is NanoTask itself and Self-Dev Mode is enabled. "
            "Use the `nanotask` MCP tools for safe isolated self-iteration:\n"
            "- `worktree(action=\"start|list|diff|verify|apply|discard|activate|deactivate\")`\n"
            "- `read_lints(paths=[...])` for ruff/mypy/tsc diagnostics\n"
            "- `inspect_run_trace` / `ui_state_inspect` to inspect runs and live WebUI state\n"
            "- `selfdev_reload(reason=...)` to trigger a supervised hot-reload (requires `nanotask ui --supervised`)."
        )
    if skill_paths:
        skill_lines = "\n".join(f"- {Path(p).as_posix()}" for p in skill_paths)
        system_prompt = f"{system_prompt}\n\n[Enabled Skill Directories]\n{skill_lines}"
    active_pool = pool or AcpSessionPool()
    driver = AcpRunDriver(
        pool=active_pool,
        store=active_store,
        event_bus=bus,
        profile_id=profile_id,
        workspace=local_ws,
        command=command,
        extra_args=extra_args,
        env=env,
        model=model,
        effort=effort,
        auto_compact_override=auto_compact_override,
        init_timeout=init_timeout,
        mcp_servers=mcp_servers,
        advertised_tools=advertised_tools,
        permission_mode=permission_mode,
        ask_tools=tuple(ask_tools),
        deny_tools=tuple(deny_tools),
        context_window_tokens=context_window_tokens,
        system_prompt=system_prompt,
        owns_pool=pool is None,
    )
    return (
        HarnessBuilder(target=exec_target)
        .with_executor(driver)
        .with_store(active_store)
        .with_event_bus(bus)
        .with_system_prompt(system_prompt)
        .build()
    )

"""MemoryPack: read-only tools and Block-2 directory hook for the shared SQLite Memory Graph."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Protocol

from nanotask.core import (
    BaseHook,
    HookDecision,
    PackRegistrar,
    PromptContext,
    RunState,
    ToolContext,
    ToolResult,
    tool,
)


class MemoryGraphReader(Protocol):
    async def search(
        self,
        query: str,
        *,
        scope: str | None = None,
        run_id: str | None = None,
        kinds: Iterable[str] | None = None,
        include_refuted: bool = True,
        limit: int = 10,
    ) -> dict[str, Any]: ...

    async def trace(self, node_id: str, *, depth: int = 1) -> dict[str, Any]: ...

    async def build_directory_hook(self, scope: str, *, max_items: int = 8) -> str: ...


class _MemoryDirectoryHook(BaseHook):
    """Injects an ultra-compact Block-2 directory index on Turn 1 and after L3 handoffs (KV-cache safe)."""

    name = "memory_graph_directory"
    priority = 65

    def __init__(self, reader: MemoryGraphReader, scope: str) -> None:
        self._reader = reader
        self._scope = scope

    async def before_model(self, state: RunState, ctx: PromptContext) -> HookDecision:
        is_handoff = bool(state.messages and state.messages[0].metadata.get("structured_handoff"))
        if state.turn == 1 or (is_handoff and state.turn != state.pack_data.get("last_mem_hook_turn")):
            directory = await self._reader.build_directory_hook(self._scope, max_items=8)
            if directory:
                ctx.ephemeral_tail.append(directory)
                state.pack_data["last_mem_hook_turn"] = state.turn
        return HookDecision.allow()


class MemoryPack:
    """Exposes read-only Memory Graph query tools (`memory_search`, `memory_trace`) to the working agent."""

    name = "memory"
    version = "1.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(self, reader: MemoryGraphReader, *, scope: str) -> None:
        self.reader = reader
        self.scope = scope

    def register(self, registrar: PackRegistrar) -> None:
        reader = self.reader
        default_scope = self.scope

        @tool(
            name="memory_search",
            description=(
                "Search the shared Memory Graph compiled in the background by the independent auditor "
                "(past attempts, errors/obstacles, ruled-out dead ends, verified root causes, and reusable pitfalls). "
                "Pass scope='project' (default), 'run', or 'all'; optional kind='pitfall|obstacle|finding|attempt|goal'."
            ),
            read_only=True,
            idempotent=True,
        )
        async def memory_search(
            query: str = "",
            kind: str = "",
            scope: str = "project",
            limit: int = 8,
            ctx: ToolContext | None = None,
        ) -> str:
            sc = scope.strip().lower()
            target_scope: str | None = default_scope if sc == "project" else None
            target_run: str | None = (ctx.run_id if ctx is not None else None) if sc == "run" else None
            kinds = [k.strip().lower() for k in kind.split(",") if k.strip()] if kind.strip() else None
            result = await reader.search(
                query,
                scope=target_scope,
                run_id=target_run,
                kinds=kinds,
                include_refuted=True,
                limit=max(1, min(int(limit), 20)),
            )
            return json.dumps(result, ensure_ascii=False, indent=2)

        @tool(
            name="memory_trace",
            description=(
                "Walk 1-2 causal hops around a Memory Graph node_id to inspect why an attempt failed, "
                "what refuted an earlier hypothesis, or which reusable pitfall was derived."
            ),
            read_only=True,
            idempotent=True,
        )
        async def memory_trace(node_id: str, depth: int = 1) -> ToolResult | str:
            clean_id = node_id.strip()
            if not clean_id:
                return ToolResult.error("node_id is required", name="memory_trace")
            try:
                result = await reader.trace(clean_id, depth=depth)
            except KeyError as exc:
                return ToolResult.error(str(exc), name="memory_trace")
            return json.dumps(result, ensure_ascii=False, indent=2)

        registrar.add_tool(memory_search)
        registrar.add_tool(memory_trace)
        registrar.add_hook(_MemoryDirectoryHook(reader, default_scope))

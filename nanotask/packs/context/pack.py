"""ContextPack: CacheFirstContextAssembler + L1 Offloading + Archive Search."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from nanotask.core import (
    BaseHook,
    HookDecision,
    PackRegistrar,
    Provider,
    RunState,
    ToolCall,
    ToolContext,
    ToolResult,
    tool,
)
from nanotask.packs.context.compaction import search_archived_messages
from nanotask.packs.context.layout import CacheFirstContextAssembler
from nanotask.packs.context.offload import OutputOffloader


class _OffloadHook(BaseHook):
    name = "context_offload"
    priority = 40

    def __init__(self, offloader: OutputOffloader) -> None:
        self._offloader = offloader

    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision:
        offloaded = self._offloader.offload_if_needed(state.run_id, result)
        if offloaded is result:
            return HookDecision.allow()
        return HookDecision.modify(offloaded, reason="offloaded oversized output to artifact file")


class AskHumanHook(BaseHook):
    name = "ask_human"
    priority = 80

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        if call.name != "ask_human":
            return HookDecision.allow()
        question = call.arguments.get("question")
        options = call.arguments.get("options")
        if not isinstance(question, str) or not question.strip():
            return HookDecision.deny("A non-empty question is required.")
        if options is not None and (not isinstance(options, list) or not all(isinstance(o, str) for o in options)):
            return HookDecision.deny("options must be a list of strings.")
        reason = question.strip()
        if options:
            reason += "\n" + "\n".join(f"{i}. {option}" for i, option in enumerate(options, 1))
        return HookDecision.need_human(reason)


class ContextPack:
    name = "context"
    version = "2.2.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        artifacts_dir: str | Path | None = None,
        context_window_tokens: int = 128_000,
        soft_clear_ratio: float = 0.72,
        soft_clear_max_tokens: int = 240_000,
        hard_handoff_ratio: float = 0.86,
        offload_threshold_chars: int = 12_000,
        media_retention_turns: int = 4,
        tail_turns: int = 6,
        extra_slots: Sequence[str] = (),
        allow_self_manage: bool = True,
        compaction_provider: Provider | None = None,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir is not None else None
        self.offload_threshold_chars = offload_threshold_chars
        self.extra_slots = tuple(extra_slots)
        self.allow_self_manage = allow_self_manage
        self.assembler = CacheFirstContextAssembler(
            context_window_tokens=context_window_tokens,
            soft_clear_ratio=soft_clear_ratio,
            soft_clear_max_tokens=soft_clear_max_tokens,
            hard_handoff_ratio=hard_handoff_ratio,
            media_retention_turns=media_retention_turns,
            tail_turns=tail_turns,
            extra_slots=self.extra_slots,
            artifacts_dir=self.artifacts_dir,
            compaction_provider=compaction_provider,
        )

    def register(self, registrar: PackRegistrar) -> None:
        registrar.set_context_assembler(self.assembler)

        @tool(name="ask_human", description="Pause for a user decision on a genuine ambiguity. Options are optional.")
        async def ask_human(question: str, options: list[str] | None = None) -> ToolResult:
            return ToolResult.error("The ask_human hook must handle this call.", name="ask_human")

        registrar.add_tool(ask_human)
        registrar.add_hook(AskHumanHook())

        if self.artifacts_dir is not None:
            offloader = OutputOffloader(
                self.artifacts_dir,
                threshold_chars=self.offload_threshold_chars,
            )
            registrar.add_hook(_OffloadHook(offloader))

        if not self.allow_self_manage:
            return

        artifacts_dir = self.artifacts_dir

        @tool(
            name="search_run_archive",
            description="Search raw earlier-phase transcripts that were archived during semantic compaction.",
            read_only=True,
        )
        async def search_run_archive(query: str, limit: int = 12, ctx: ToolContext | None = None) -> str:
            if ctx is None:
                return json.dumps({"query": query, "hits": []}, ensure_ascii=False)
            bounded = max(1, min(int(limit), 50))
            hits = search_archived_messages(artifacts_dir, ctx.run_id, query, max_hits=bounded)
            return json.dumps({"query": query, "hits": hits}, ensure_ascii=False, indent=2)

        registrar.add_tool(search_run_archive)

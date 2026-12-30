"""Execution runner protocols bridging RunEngine and external ACP agent drivers."""

from __future__ import annotations

from typing import Protocol

from nanotask.core import CancellationToken, RunResult, RunState


class RunExecutor(Protocol):
    """Common execution contract implemented by RunEngine and AcpRunDriver."""

    async def run(
        self,
        state: RunState,
        *,
        cancel: CancellationToken | None = None,
        approved_call_ids: set[str] | None = None,
    ) -> RunResult: ...

    def result_for_state(self, state: RunState) -> RunResult: ...


class LiveControlAdapter(Protocol):
    """Optional live in-flight controls for stateful external runtimes like ACP."""

    async def steer(self, state: RunState, text: str) -> bool: ...

    def resolve_approval(
        self,
        run_id: str,
        *,
        approve: bool,
        call_id: str | None = None,
        reason: str = "",
    ) -> bool: ...

    def resolve_human_input(self, run_id: str, text: str) -> bool: ...

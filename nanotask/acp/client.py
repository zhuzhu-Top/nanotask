"""High-level ACP client managing initialization, sessions, updates, permissions, and cancel."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nanotask.acp.dialect import AcpAgentProfile, AcpDialect
from nanotask.acp.protocol import (
    AcpError,
    ElicitationRequestParams,
    InitializeResult,
    ListSessionsResult,
    LoadSessionResult,
    McpServerStdio,
    NewSessionResult,
    PermissionRequestParams,
    PromptResult,
)
from nanotask.acp.transport import StdioJsonRpcTransport

SessionUpdateCallback = Callable[[dict[str, Any]], Awaitable[None]]
PermissionCallback = Callable[[PermissionRequestParams], Awaitable[dict[str, Any]]]
ElicitationCallback = Callable[[ElicitationRequestParams], Awaitable[dict[str, Any]]]


@dataclass(slots=True)
class SessionHandlers:
    on_update: SessionUpdateCallback
    on_permission: PermissionCallback
    on_elicitation: ElicitationCallback | None = None


class AcpClient:
    """Stateful JSON-RPC ACP client bound to one agent subprocess and dialect."""

    def __init__(
        self,
        profile: AcpAgentProfile,
        dialect: AcpDialect,
        *,
        command: str,
        extra_args: tuple[str, ...] = (),
        cwd: Path,
        env: Mapping[str, str] | None = None,
        auto_compact_override: str = "",
        init_timeout: float = 15.0,
    ) -> None:
        self.profile = profile
        self.dialect = dialect
        self.command = command
        self.extra_args = extra_args
        self.cwd = cwd
        self.init_timeout = init_timeout
        self.effective_env = dialect.build_env(
            env or {},
            auto_compact_override=auto_compact_override,
        )
        argv = dialect.build_launch_args(
            profile,
            command=command,
            extra_args=extra_args,
            workspace=str(cwd),
        )
        self._transport = StdioJsonRpcTransport(
            argv,
            cwd=cwd,
            env=self.effective_env,
            on_request=self._handle_request,
            on_notification=self._handle_notification,
        )
        self._init_lock = asyncio.Lock()
        self.initialized: InitializeResult | None = None
        self._sessions: dict[str, SessionHandlers] = {}

    @property
    def is_alive(self) -> bool:
        return self._transport.is_alive and self.initialized is not None

    async def connect(self) -> InitializeResult:
        async with self._init_lock:
            if self.is_alive and self.initialized is not None:
                return self.initialized
            await self._transport.start()
            raw = await self._transport.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "elicitation": {"form": {}},
                    },
                    "clientInfo": {"name": "nanotask", "version": "2.0.0"},
                },
                timeout=self.init_timeout,
            )
            init = InitializeResult.model_validate(raw)
            self.dialect.validate_initialize(self.profile, init)
            self.initialized = init
            return init

    def bind_session(self, session_id: str, handlers: SessionHandlers) -> None:
        self._sessions[session_id] = handlers

    def unbind_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def new_session(
        self,
        cwd: str,
        *,
        mcp_servers: Sequence[McpServerStdio] = (),
        timeout: float = 30.0,
    ) -> NewSessionResult:
        raw = await self._transport.request(
            "session/new",
            {
                "cwd": cwd,
                "mcpServers": [srv.model_dump(mode="json") for srv in mcp_servers],
            },
            timeout=timeout,
        )
        return NewSessionResult.model_validate(raw)

    async def load_session(
        self,
        session_id: str,
        cwd: str,
        *,
        mcp_servers: Sequence[McpServerStdio] = (),
        timeout: float = 30.0,
    ) -> LoadSessionResult:
        raw = await self._transport.request(
            "session/load",
            {
                "sessionId": session_id,
                "cwd": cwd,
                "mcpServers": [srv.model_dump(mode="json") for srv in mcp_servers],
            },
            timeout=timeout,
        )
        result = LoadSessionResult.model_validate(raw)
        if not result.session_id:
            result.session_id = session_id
        return result

    async def list_sessions(
        self,
        *,
        cwd: str | None = None,
        timeout: float = 15.0,
    ) -> ListSessionsResult:
        params: dict[str, Any] = {}
        if cwd is not None:
            params["cwd"] = cwd
        raw = await self._transport.request("session/list", params, timeout=timeout)
        return ListSessionsResult.model_validate(raw)

    async def set_model(self, session_id: str, model_id: str, *, timeout: float = 15.0) -> None:
        await self._transport.request(
            "session/set_model",
            {"sessionId": session_id, "modelId": model_id},
            timeout=timeout,
        )

    async def set_config_option(
        self,
        session_id: str,
        config_id: str,
        value: str,
        *,
        timeout: float = 15.0,
    ) -> None:
        await self._transport.request(
            "session/set_config_option",
            {"sessionId": session_id, "configId": config_id, "value": value},
            timeout=timeout,
        )

    async def prompt(
        self,
        session_id: str,
        prompt_blocks: Sequence[dict[str, Any]],
        *,
        timeout: float = 0.0,
    ) -> PromptResult:
        raw = await self._transport.request(
            "session/prompt",
            {"sessionId": session_id, "prompt": list(prompt_blocks)},
            timeout=timeout,
        )
        return PromptResult.model_validate(raw)

    async def cancel(self, session_id: str) -> None:
        with contextlib.suppress(AcpError):
            await self._transport.notify("session/cancel", {"sessionId": session_id})

    async def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method != "session/update":
            return
        sid = str(params.get("sessionId") or "")
        handlers = self._sessions.get(sid)
        if handlers is None:
            return
        update = params.get("update")
        if isinstance(update, dict):
            await handlers.on_update(update)

    async def _handle_request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "session/request_permission":
            req = PermissionRequestParams.model_validate(params)
            handlers = self._sessions.get(req.session_id)
            if handlers is None:
                return {"outcome": {"outcome": "cancelled"}}
            return await handlers.on_permission(req)
        if method in {"elicitation/create", "elicitation"}:
            ereq = ElicitationRequestParams.model_validate(params)
            handlers = self._sessions.get(ereq.session_id)
            if handlers is None or handlers.on_elicitation is None:
                return {"action": "decline"}
            return await handlers.on_elicitation(ereq)
        raise AcpError(f"Unsupported ACP client callback: {method}", code=-32601)

    async def close(self) -> None:
        self._sessions.clear()
        self.initialized = None
        await self._transport.close()

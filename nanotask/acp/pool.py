"""Reusable ACP process/client pool keyed by (profile, command, workspace, env)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from collections.abc import Mapping
from pathlib import Path

from nanotask.acp.client import AcpClient
from nanotask.acp.dialect import get_acp_dialect, get_acp_profile
from nanotask.acp.protocol import AcpError


def resolve_acp_command(profile_id: str, command: str = "") -> str:
    profile = get_acp_profile(profile_id)
    resolved = command.strip() or profile.default_command
    if resolved == "agy" and shutil.which("agy") is None:
        for candidate in (
            Path.home() / ".gemini" / "bin" / "agy.exe",
            Path.home() / ".gemini" / "bin" / "agy",
        ):
            if candidate.is_file():
                return str(candidate)
    return resolved


def _env_digest(env: Mapping[str, str]) -> str:
    encoded = json.dumps(sorted(env.items()), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


class AcpSessionPool:
    """Keeps initialized ACP agent processes warm per profile/workspace/env."""

    def __init__(self) -> None:
        self._clients: dict[tuple[str, str, tuple[str, ...], str, str, str], AcpClient] = {}
        self._lock = asyncio.Lock()

    async def acquire(
        self,
        *,
        profile_id: str,
        command: str = "",
        extra_args: tuple[str, ...] = (),
        cwd: Path,
        env: Mapping[str, str] | None = None,
        auto_compact_override: str = "",
        init_timeout: float | None = None,
    ) -> AcpClient:
        profile = get_acp_profile(profile_id)
        dialect = get_acp_dialect(profile.dialect_id)
        resolved_cmd = resolve_acp_command(profile_id, command)
        if not resolved_cmd:
            raise AcpError(f"ACP profile {profile_id!r} requires a non-empty executable command")

        resolved_cwd = cwd.resolve()
        env_map = dict(env or {})
        key = (
            profile.id,
            resolved_cmd,
            tuple(extra_args),
            str(resolved_cwd),
            _env_digest(env_map),
            auto_compact_override.strip(),
        )
        async with self._lock:
            existing = self._clients.get(key)
            if existing is not None and existing.is_alive:
                return existing
            if existing is not None:
                self._clients.pop(key, None)
                await existing.close()

            client = AcpClient(
                profile,
                dialect,
                command=resolved_cmd,
                extra_args=tuple(extra_args),
                cwd=resolved_cwd,
                env=env_map,
                auto_compact_override=auto_compact_override,
                init_timeout=profile.default_init_timeout if init_timeout is None else init_timeout,
            )
            try:
                await client.connect()
            except BaseException:
                await client.close()
                raise
            self._clients[key] = client
            return client

    async def evict(self, client: AcpClient) -> None:
        async with self._lock:
            for k, v in list(self._clients.items()):
                if v is client:
                    self._clients.pop(k, None)
        await client.close()

    async def close_all(self) -> None:
        async with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            await client.close()

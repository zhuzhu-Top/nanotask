"""Strict configuration schema for the decoupled LAN NanoTask Model Gateway."""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

UpstreamKind = Literal["openai", "anthropic", "antigravity"]
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def resolve_secret_value(raw: str, *, field_name: str) -> str:
    """Resolve plain value or `env:VAR_NAME` indirection (fail-fast if env var is missing)."""
    val = raw.strip()
    if not val:
        return ""
    if val.startswith("env:"):
        env_name = val.removeprefix("env:").strip()
        if not env_name:
            raise ValueError(f"{field_name}: empty env variable name in {raw!r}")
        resolved = os.environ.get(env_name, "").strip()
        if not resolved:
            raise ValueError(f"{field_name}: environment variable {env_name!r} is not set or empty")
        return resolved
    return val


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpstreamConfig(_StrictModel):
    id: str = Field(min_length=1)
    kind: UpstreamKind
    base_url: str = ""
    api_key: str = ""
    api_surface: Literal["responses", "chat"] = "responses"
    models: list[str] = Field(default_factory=lambda: ["*"])
    timeout: float = Field(default=120.0, gt=0)
    stall_timeout: float = Field(default=90.0, ge=0)
    max_retries: int = Field(default=4, ge=0)


class ClientTokenConfig(_StrictModel):
    user: str = Field(min_length=1)
    token: str = Field(min_length=1)
    allowed_models: list[str] = Field(default_factory=lambda: ["*"])
    max_concurrent: int = Field(default=3, ge=1)
    rpm: int = Field(default=60, ge=1)


class GatewayConfig(_StrictModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8766, ge=1, le=65535)
    admin_token: str = ""
    usage_log_path: str = ""
    upstreams: list[UpstreamConfig] = Field(min_length=1)
    clients: list[ClientTokenConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_security_posture(self) -> GatewayConfig:
        if self.host.strip() not in _LOOPBACK_HOSTS and not self.clients:
            raise ValueError(
                f"refusing to bind gateway on non-loopback host {self.host!r} without at least one client token"
            )
        seen_ids: set[str] = set()
        for up in self.upstreams:
            if up.id in seen_ids:
                raise ValueError(f"duplicate upstream id: {up.id!r}")
            seen_ids.add(up.id)
        seen_users: set[str] = set()
        for cl in self.clients:
            if cl.user in seen_users:
                raise ValueError(f"duplicate client user: {cl.user!r}")
            seen_users.add(cl.user)
        return self


def load_gateway_config(path: str | Path) -> GatewayConfig:
    cfg_path = Path(path).expanduser()
    if not cfg_path.is_file():
        raise FileNotFoundError(f"gateway config not found: {cfg_path}")
    suffix = cfg_path.suffix.casefold()
    if suffix == ".toml":
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    elif suffix == ".json":
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    else:
        raise ValueError(f"unsupported gateway config format: {cfg_path.suffix}")
    if not isinstance(data, dict):
        raise ValueError("gateway config root must be an object")
    # Support optional [server] section in TOML for clean config files.
    if "server" in data and isinstance(data["server"], dict):
        merged = {**data["server"], **{k: v for k, v in data.items() if k != "server"}}
        return GatewayConfig.model_validate(merged)
    return GatewayConfig.model_validate(data)

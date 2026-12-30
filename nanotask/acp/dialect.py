"""Pluggable ACP Dialect interface and declarative AcpAgentProfile registry."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from nanotask.acp.protocol import (
    AcpConfigOption,
    AcpError,
    AcpModelsState,
    InitializeResult,
    PermissionOption,
)


@dataclass(frozen=True, slots=True)
class NormalizedToolUpdate:
    call_id: str
    name: str
    status: str
    arguments: dict[str, Any] = field(default_factory=dict)
    output: str = ""
    is_error: bool = False
    kind: str = ""


@dataclass(frozen=True, slots=True)
class AcpErrorClassification:
    category: Literal["auth", "quota", "session_lost", "provider", "unknown"]
    message: str
    retryable: bool = False
    replaces_session: bool = False


@dataclass(frozen=True, slots=True)
class AcpQuotaBucket:
    group: str
    id: str
    name: str
    window: str
    remaining_fraction: float
    reset_time: str = ""


@dataclass(frozen=True, slots=True)
class AcpQuotaSnapshot:
    supported: bool
    buckets: tuple[AcpQuotaBucket, ...] = ()
    summary_text: str = ""
    error: str = ""


@dataclass(frozen=True, slots=True)
class AcpModelVariant:
    effort: str
    label: str
    model_id: str


@dataclass(frozen=True, slots=True)
class AcpModelFamily:
    family_id: str
    display_name: str
    group: str = ""
    quota_group: str = ""
    default_model_id: str = ""
    description: str = ""
    variants: tuple[AcpModelVariant, ...] = ()


@dataclass(frozen=True, slots=True)
class AcpAgentProfile:
    id: str
    display_name: str
    default_command: str
    default_args: tuple[str, ...] = ("acp",)
    dialect_id: str = "generic"
    expected_agent_name: str = ""
    min_version: str = ""
    supports_quota: bool = False
    supports_auto_compact_override: bool = False
    default_init_timeout: float = 15.0


class AcpDialect(Protocol):
    dialect_id: str

    def build_launch_args(
        self,
        profile: AcpAgentProfile,
        *,
        command: str,
        extra_args: tuple[str, ...],
        workspace: str,
    ) -> list[str]: ...

    def build_env(
        self,
        base_env: Mapping[str, str],
        *,
        auto_compact_override: str = "",
    ) -> dict[str, str]: ...

    def validate_initialize(
        self,
        profile: AcpAgentProfile,
        init: InitializeResult,
    ) -> None: ...

    def normalize_tool_update(self, raw: Mapping[str, Any]) -> NormalizedToolUpdate: ...

    def extract_permission_warning(self, options: tuple[PermissionOption, ...]) -> str: ...

    def classify_error(self, error: AcpError) -> AcpErrorClassification: ...

    def classify_notice(self, text: str) -> AcpErrorClassification | None: ...

    def resolve_context_window(
        self,
        reported_tokens: int,
        *,
        model_id: str,
        env: Mapping[str, str],
    ) -> int: ...

    async def probe_quota(
        self,
        *,
        command: str,
        env: Mapping[str, str],
        cwd: str,
    ) -> AcpQuotaSnapshot: ...

    def build_model_catalog(
        self,
        models: AcpModelsState | None,
        config_options: Sequence[AcpConfigOption] = (),
    ) -> tuple[AcpModelFamily, ...]: ...


class GenericAcpDialect:
    """Standards-compliant ACP v1 dialect for agents without vendor-specific quirks."""

    dialect_id = "generic"

    def build_launch_args(
        self,
        profile: AcpAgentProfile,
        *,
        command: str,
        extra_args: tuple[str, ...],
        workspace: str,
    ) -> list[str]:
        return [command, *profile.default_args, *extra_args]

    def build_env(
        self,
        base_env: Mapping[str, str],
        *,
        auto_compact_override: str = "",
    ) -> dict[str, str]:
        return dict(base_env)

    def validate_initialize(
        self,
        profile: AcpAgentProfile,
        init: InitializeResult,
    ) -> None:
        if init.protocol_version != 1:
            raise AcpError(f"Unsupported ACP protocolVersion: {init.protocol_version}")
        if profile.expected_agent_name and init.agent_info.name != profile.expected_agent_name:
            raise AcpError(
                f"Expected ACP agent {profile.expected_agent_name!r}, got {init.agent_info.name!r}"
            )

    def normalize_tool_update(self, raw: Mapping[str, Any]) -> NormalizedToolUpdate:
        call_id = str(raw.get("toolCallId") or raw.get("callId") or raw.get("id") or "")
        name = str(raw.get("title") or raw.get("name") or raw.get("kind") or "tool")
        status = str(raw.get("status") or "in_progress")
        raw_input = raw.get("rawInput")
        args = dict(raw_input) if isinstance(raw_input, dict) else {}
        output = _extract_raw_output(raw.get("rawOutput"))
        is_error = status in {"failed", "error"} or bool(
            isinstance(raw.get("rawOutput"), dict) and raw["rawOutput"].get("isError")
        )
        return NormalizedToolUpdate(
            call_id=call_id,
            name=name,
            status=status,
            arguments=args,
            output=output,
            is_error=is_error,
            kind=str(raw.get("kind") or ""),
        )

    def extract_permission_warning(self, options: tuple[PermissionOption, ...]) -> str:
        return ""

    def classify_error(self, error: AcpError) -> AcpErrorClassification:
        return AcpErrorClassification(
            category="unknown",
            message=str(error),
            retryable=error.retryable,
        )

    def classify_notice(self, text: str) -> AcpErrorClassification | None:
        return None

    def resolve_context_window(
        self,
        reported_tokens: int,
        *,
        model_id: str,
        env: Mapping[str, str],
    ) -> int:
        return reported_tokens

    async def probe_quota(
        self,
        *,
        command: str,
        env: Mapping[str, str],
        cwd: str,
    ) -> AcpQuotaSnapshot:
        return AcpQuotaSnapshot(supported=False, error="Quota probing is not supported by this ACP agent")

    def build_model_catalog(
        self,
        models: AcpModelsState | None,
        config_options: Sequence[AcpConfigOption] = (),
    ) -> tuple[AcpModelFamily, ...]:
        if models is None or not models.available_models:
            return ()
        families: list[AcpModelFamily] = []
        for choice in models.available_models:
            families.append(
                AcpModelFamily(
                    family_id=choice.model_id,
                    display_name=choice.name or choice.model_id,
                    group="Models",
                    default_model_id=choice.model_id,
                    description=choice.description,
                    variants=(
                        AcpModelVariant(
                            effort="",
                            label="Default",
                            model_id=choice.model_id,
                        ),
                    ),
                )
            )
        return tuple(families)


def _extract_raw_output(raw_output: Any) -> str:
    if raw_output is None:
        return ""
    if isinstance(raw_output, str):
        return raw_output
    if isinstance(raw_output, Mapping):
        for key in ("stdout", "output", "text", "content", "combinedOutput", "combined_output"):
            val = raw_output.get(key)
            if isinstance(val, str) and val:
                return val
    return str(raw_output)


BUILTIN_PROFILES: dict[str, AcpAgentProfile] = {
    "antigravity": AcpAgentProfile(
        id="antigravity",
        display_name="Antigravity (agy)",
        default_command="agy",
        default_args=("acp", "--stdio"),
        dialect_id="antigravity",
        expected_agent_name="Antigravity ACP Server",
        min_version="1.5.16",
        supports_quota=True,
        supports_auto_compact_override=True,
        default_init_timeout=15.0,
    ),
    "claude_code": AcpAgentProfile(
        id="claude_code",
        display_name="Claude Code (ACP)",
        default_command="claude-agent-acp",
        default_args=(),
        dialect_id="generic",
    ),
    "codex": AcpAgentProfile(
        id="codex",
        display_name="Codex CLI (ACP)",
        default_command="codex-acp",
        default_args=(),
        dialect_id="generic",
    ),
    "opencode": AcpAgentProfile(
        id="opencode",
        display_name="OpenCode (ACP)",
        default_command="opencode",
        default_args=("acp",),
        dialect_id="generic",
    ),
    "custom_acp": AcpAgentProfile(
        id="custom_acp",
        display_name="Custom ACP Agent",
        default_command="",
        default_args=(),
        dialect_id="generic",
    ),
}

_DIALECTS: dict[str, AcpDialect] = {
    "generic": GenericAcpDialect(),
}


def register_acp_dialect(dialect: AcpDialect) -> None:
    _DIALECTS[dialect.dialect_id] = dialect


def register_acp_profile(profile: AcpAgentProfile) -> None:
    BUILTIN_PROFILES[profile.id] = profile


def get_acp_profile(profile_id: str) -> AcpAgentProfile:
    if profile_id not in BUILTIN_PROFILES:
        known = ", ".join(sorted(BUILTIN_PROFILES))
        raise KeyError(f"unknown ACP profile {profile_id!r}; expected one of: {known}")
    return BUILTIN_PROFILES[profile_id]


def list_acp_profiles() -> tuple[AcpAgentProfile, ...]:
    return tuple(BUILTIN_PROFILES.values())


def get_acp_dialect(dialect_id: str) -> AcpDialect:
    if dialect_id not in _DIALECTS:
        raise KeyError(f"unregistered ACP dialect: {dialect_id!r}")
    return _DIALECTS[dialect_id]

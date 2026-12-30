"""Typed Agent Client Protocol (ACP) schemas and error hierarchy."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from nanotask.core.protocols import ProviderError


class AcpError(ProviderError):
    """Protocol or runtime error from an ACP agent server."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        data: Any = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, status_code=code, retryable=retryable)
        self.code = code
        self.data = data


class AcpOutboundModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AcpInboundModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class McpEnvVar(AcpOutboundModel):
    name: str
    value: str


class McpServerStdio(AcpOutboundModel):
    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    env: list[McpEnvVar] = Field(default_factory=list)


class AcpAgentInfo(AcpInboundModel):
    name: str = ""
    title: str = ""
    version: str = ""


class AcpSessionCapabilities(AcpInboundModel):
    list: dict[str, Any] | bool | None = None
    resume: dict[str, Any] | bool | None = None


class AcpPromptCapabilities(AcpInboundModel):
    image: bool = False
    embedded_context: bool = Field(default=False, alias="embeddedContext")


class AcpCapabilities(AcpInboundModel):
    load_session: bool = Field(default=False, alias="loadSession")
    prompt_capabilities: AcpPromptCapabilities = Field(
        default_factory=AcpPromptCapabilities, alias="promptCapabilities"
    )
    session_capabilities: AcpSessionCapabilities = Field(
        default_factory=AcpSessionCapabilities, alias="sessionCapabilities"
    )


class InitializeResult(AcpInboundModel):
    protocol_version: int = Field(alias="protocolVersion")
    agent_info: AcpAgentInfo = Field(default_factory=AcpAgentInfo, alias="agentInfo")
    agent_capabilities: AcpCapabilities = Field(
        default_factory=AcpCapabilities, alias="agentCapabilities"
    )
    auth_methods: list[dict[str, Any]] = Field(default_factory=list, alias="authMethods")


class AcpModelChoice(AcpInboundModel):
    model_id: str = Field(alias="modelId")
    name: str = ""
    description: str = ""


class AcpModelsState(AcpInboundModel):
    current_model_id: str = Field(default="", alias="currentModelId")
    available_models: list[AcpModelChoice] = Field(default_factory=list, alias="availableModels")


class AcpConfigOptionValue(AcpInboundModel):
    value: str
    name: str = ""
    description: str = ""


class AcpConfigOption(AcpInboundModel):
    id: str
    name: str = ""
    category: str = ""
    type: str = "select"
    current_value: str = Field(default="", alias="currentValue")
    options: list[AcpConfigOptionValue] = Field(default_factory=list)


class NewSessionResult(AcpInboundModel):
    session_id: str = Field(alias="sessionId")
    models: AcpModelsState | None = None
    config_options: list[AcpConfigOption] = Field(default_factory=list, alias="configOptions")
    modes: dict[str, Any] | None = None


class LoadSessionResult(AcpInboundModel):
    session_id: str = Field(default="", alias="sessionId")
    models: AcpModelsState | None = None
    config_options: list[AcpConfigOption] = Field(default_factory=list, alias="configOptions")
    modes: dict[str, Any] | None = None


class SessionListEntry(AcpInboundModel):
    session_id: str = Field(alias="sessionId")
    cwd: str = ""
    title: str = ""
    updated_at: str = Field(default="", alias="updatedAt")


class ListSessionsResult(AcpInboundModel):
    sessions: list[SessionListEntry] = Field(default_factory=list)
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class AcpUsageReport(AcpInboundModel):
    input_tokens: int = Field(default=0, alias="inputTokens")
    output_tokens: int = Field(default=0, alias="outputTokens")
    cached_read_tokens: int = Field(default=0, alias="cachedReadTokens")
    cached_write_tokens: int = Field(default=0, alias="cachedWriteTokens")
    thought_tokens: int = Field(default=0, alias="thoughtTokens")
    total_tokens: int = Field(default=0, alias="totalTokens")


class PromptResult(AcpInboundModel):
    stop_reason: str = Field(default="end_turn", alias="stopReason")
    usage: AcpUsageReport | None = None


class PermissionOption(AcpInboundModel):
    option_id: str = Field(alias="optionId")
    name: str
    kind: str = ""
    meta: dict[str, Any] = Field(default_factory=dict, alias="_meta")


class PermissionRequestParams(AcpInboundModel):
    session_id: str = Field(alias="sessionId")
    tool_call: dict[str, Any] = Field(default_factory=dict, alias="toolCall")
    options: list[PermissionOption] = Field(default_factory=list)


class ElicitationRequestParams(AcpInboundModel):
    session_id: str = Field(default="", alias="sessionId")
    message: str = ""
    requested_schema: dict[str, Any] = Field(default_factory=dict, alias="requestedSchema")

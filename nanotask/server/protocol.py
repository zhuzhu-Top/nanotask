"""Authoritative Pydantic V2 protocol schemas and deterministic TypeScript codegen."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from nanotask.server.ts_codegen import generate_typescript_protocol as generate_typescript_protocol


class ProtocolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HostView(ProtocolModel):
    id: str
    mode: Literal["local", "ssh_daemon", "ssh_agentless"]
    host: str
    workspace: str
    port: int | None = None
    identity_file: str = ""
    has_password: bool = False
    connected: bool
    os_info: str = ""
    last_error: str = ""


class ProviderSettingsView(ProtocolModel):
    kind: Literal["openai", "anthropic", "antigravity", "gateway"] = "openai"
    base_url: str = "http://127.0.0.1:8765/v1"
    model: str = "gpt-5.6-sol"
    api_surface: Literal["responses", "chat"] = "responses"
    reasoning_effort: Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"] = "off"
    available_models: list[str] = Field(default_factory=list)
    healthy: bool = False
    last_error: str = ""


class AcpProfileView(ProtocolModel):
    id: str
    display_name: str
    default_command: str = ""
    supports_quota: bool = False
    supports_auto_compact_override: bool = False


class AcpQuotaBucketView(ProtocolModel):
    group: str = ""
    id: str = ""
    name: str = ""
    window: str = ""
    remaining_fraction: float = 0.0
    reset_time: str = ""


class AcpModelVariantView(ProtocolModel):
    effort: str = ""
    label: str = ""
    model_id: str


class AcpModelFamilyView(ProtocolModel):
    family_id: str
    display_name: str
    group: str = ""
    quota_group: str = ""
    default_model_id: str = ""
    description: str = ""
    variants: list[AcpModelVariantView] = Field(default_factory=list)


class AcpSettingsView(ProtocolModel):
    profile: str = "antigravity"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    model: str = ""
    effort: str = ""
    auto_compact_override: str = ""
    expose_nanotask_mcp: bool = True
    mcp_tool_scope: Literal["remote_and_selfdev", "all", "none"] = "remote_and_selfdev"
    permission_mode: Literal["ask", "auto_read", "skip_all"] = "skip_all"
    available_profiles: list[AcpProfileView] = Field(default_factory=list)
    available_models: list[str] = Field(default_factory=list)
    available_efforts: list[str] = Field(default_factory=list)
    model_catalog: list[AcpModelFamilyView] = Field(default_factory=list)
    quota_buckets: list[AcpQuotaBucketView] = Field(default_factory=list)
    quota_summary: str = ""
    healthy: bool = False
    agent_version: str = ""
    last_error: str = ""


class MCPServerView(ProtocolModel):
    name: str
    transport: Literal["stdio", "sse", "streamableHttp"] = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    tool_timeout: float = 30.0
    health: Literal["online", "degraded", "error", "offline"] = "offline"
    tool_count: int = 0
    tools: list[str] = Field(default_factory=list)
    error: str = ""


class SkillItemView(ProtocolModel):
    name: str
    path: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    preload: bool = False


class PolicySettingsView(ProtocolModel):
    default_exec_policy: Literal["allow", "ask", "deny"] = "allow"
    ask_tools: list[str] = Field(default_factory=list)
    deny_tools: list[str] = Field(default_factory=list)
    max_turns: int = 0
    max_seconds: float = 0.0
    context_window_tokens: int = 128_000
    media_retention_turns: int = 3
    self_dev_enabled: bool = False
    self_dev_require_approval: bool = False


class GatewayClientView(ProtocolModel):
    user: str
    token: str
    allowed_models: list[str] = Field(default_factory=lambda: ["*"])
    max_concurrent: int = 3
    rpm: int = 60
    requests: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0


class GatewaySettingsView(ProtocolModel):
    enabled: bool = False
    running: bool = False
    bind_host: str = "0.0.0.0"
    port: int = 8766
    lan_urls: list[str] = Field(default_factory=list)
    expose_antigravity: bool = True
    expose_current_provider: bool = False
    clients: list[GatewayClientView] = Field(default_factory=list)
    last_error: str = ""


class ObserverSettingsView(ProtocolModel):
    enabled: bool = True
    model: str = ""
    turn_interval: int = 3
    min_interval_seconds: float = 8.0
    max_idle_seconds: float = 25.0


class SettingsView(ProtocolModel):
    execution_mode: Literal["provider", "acp"] = "provider"
    provider: ProviderSettingsView = Field(default_factory=ProviderSettingsView)
    acp: AcpSettingsView = Field(default_factory=AcpSettingsView)
    gateway: GatewaySettingsView = Field(default_factory=GatewaySettingsView)
    observer: ObserverSettingsView = Field(default_factory=ObserverSettingsView)
    custom_system_prompt: str = ""
    skill_paths: list[str] = Field(default_factory=list)
    skills: list[SkillItemView] = Field(default_factory=list)
    mcp_servers: list[MCPServerView] = Field(default_factory=list)
    policy: PolicySettingsView = Field(default_factory=PolicySettingsView)

    def active_model(self, mode: Literal["provider", "acp"] | None = None) -> str:
        effective = mode if mode is not None else self.execution_mode
        if effective == "acp":
            return self.acp.model or self.acp.profile
        return self.provider.model

    def active_healthy(self, mode: Literal["provider", "acp"] | None = None) -> bool:
        effective = mode if mode is not None else self.execution_mode
        return self.acp.healthy if effective == "acp" else self.provider.healthy


class ObserverReportView(ProtocolModel):
    seq: int = 0
    turn: int = 0
    updated_at: str = ""
    model: str = ""
    status: Literal["idle", "analyzing", "ready", "error"] = "idle"
    current_action: str = ""
    decisions_and_deviations: list[str] = Field(default_factory=list)
    file_intents: list[str] = Field(default_factory=list)
    risk_level: Literal["ok", "warn", "alert"] = "ok"
    risk_note: str = ""
    last_error: str = ""
    node_count: int = 0
    pitfall_count: int = 0
    deviation_count: int = 0
    obstacle_count: int = 0
    graph_version: int = 0


class SideReviewMessageView(ProtocolModel):
    role: Literal["user", "assistant"]
    text: str
    created_at: str = ""


class SideReviewView(ProtocolModel):
    review_id: str = ""
    run_id: str = ""
    thread_id: str = ""
    paused_at_turn: int = 0
    status: Literal["idle", "active", "thinking", "resolved"] = "idle"
    resolution: str = ""
    model: str = ""
    messages: list[SideReviewMessageView] = Field(default_factory=list)
    draft_instruction: str = ""
    error: str = ""


class ArtifactView(ProtocolModel):
    id: str
    kind: str
    title: str
    path: str = ""
    mime_type: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class ToolCallView(ProtocolModel):
    call_id: str
    name: str
    status: Literal["running", "completed", "error", "waiting_approval"] = "running"
    arguments: dict[str, Any] = Field(default_factory=dict)
    preview: str = ""
    output: str = ""
    duration_ms: int = 0
    is_error: bool = False
    started_at: str = ""


class AttachmentView(ProtocolModel):
    id: str = ""
    kind: Literal["file", "folder", "range", "image", "pasted", "changes"] = "file"
    label: str = ""
    path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    preview: str = ""
    url: str = ""
    mime_type: str = ""
    line_count: int = 0


class TimelineEntry(ProtocolModel):
    seq: int
    kind: str
    turn: int = 0
    role: str = ""
    text: str = ""
    reasoning_summary: str = ""
    tool_name: str = ""
    call_id: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = 0
    is_error: bool = False
    pinned: bool = False
    artifact_id: str = ""
    attachments: list[AttachmentView] = Field(default_factory=list)
    timestamp: str = ""


class ApprovalView(ProtocolModel):
    approval_id: str
    run_id: str
    call_id: str
    tool: str
    reason: str
    risk: str = "medium"


class ContextMeterView(ProtocolModel):
    estimated_tokens: int = 0
    context_window_tokens: int = 128_000
    total_tokens: int = 0
    compactions: int = 0
    last_real_input_tokens: int = 0
    last_cached_tokens: int = 0
    occupancy_pct: float = 0.0
    cache_hit_pct: float = 0.0
    decayed_images: int = 0
    pinned_facts: list[str] = Field(default_factory=list)


class ThreadView(ProtocolModel):
    thread_id: str
    host_id: str = "local"
    workspace: str = "."
    title: str = "New Session"
    run_ids: list[str] = Field(default_factory=list)
    updated_at: str = ""


class RunView(ProtocolModel):
    run_id: str
    thread_id: str
    parent_run_id: str | None = None
    role: str = ""
    background: bool = False
    host_id: str = "local"
    workspace: str = "."
    execution_mode: Literal["provider", "acp"] = "provider"
    model: str = ""
    system_prompt: str = ""
    tools: list[str] = Field(default_factory=list)
    user_prompt: str = ""
    checkpoint_snapshot_id: str = ""
    checkpoint_backend: str = ""
    status: str = "created"
    can_resume: bool = False
    outcome: str | None = None
    turn: int = 0
    streaming_text: str = ""
    streaming_thought: str = ""
    final_text: str = ""
    error: str | None = None
    pending_approval: ApprovalView | None = None
    human_request_reason: str = ""
    context: ContextMeterView = Field(default_factory=ContextMeterView)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    tool_calls: list[ToolCallView] = Field(default_factory=list)
    artifacts: list[ArtifactView] = Field(default_factory=list)
    observer: ObserverReportView | None = None
    side_review: SideReviewView | None = None


class WorkspaceMetadata(ProtocolModel):
    seq: int = 0
    active_host_id: str = "local"
    active_thread_id: str = ""
    active_run_id: str = ""
    last_undo_snapshot_id: str = ""
    last_undo_label: str = ""
    hosts: list[HostView] = Field(default_factory=list)
    threads: dict[str, ThreadView] = Field(default_factory=dict)
    settings: SettingsView = Field(default_factory=SettingsView)


class UIStateSnapshot(WorkspaceMetadata):
    runs: dict[str, RunView] = Field(default_factory=dict)


class RunSummary(ProtocolModel):
    run_id: str
    thread_id: str
    parent_run_id: str | None
    role: str
    background: bool
    host_id: str
    model: str
    status: str
    turn: int
    prompt_preview: str = Field(max_length=160)
    tool_call_count: int
    has_observer: bool = False
    observer_risk: Literal["ok", "warn", "alert"] = "ok"


class WorkspaceSnapshot(WorkspaceMetadata):
    runs: dict[str, RunSummary] = Field(default_factory=dict)


class RunEventView(ProtocolModel):
    run_id: str
    seq: int
    kind: str
    payload: dict[str, Any]
    timestamp: str


class StatePatch(ProtocolModel):
    seq: int
    run_id: str
    event: RunEventView
    run: RunView | None = None
    summary: RunSummary | None = None
    thread: ThreadView | None = None
    active_run_id: str | None = None
    active_thread_id: str | None = None


class RunDetail(ProtocolModel):
    run: RunView


class DebugTelemetry(ProtocolModel):
    url: str = ""
    active_panel: str = "timeline"
    active_run_id: str = ""
    client_seq: int = 0
    window_errors: list[str] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    store_summary: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = ""


class ClientCommand(ProtocolModel):
    type: Literal[
        "cmd.run.start",
        "cmd.run.cancel",
        "cmd.run.steer",
        "cmd.run.fork",
        "cmd.run.resume",
        "cmd.run.detail",
        "cmd.approval.decide",
        "cmd.human.respond",
        "cmd.host.switch",
        "cmd.host.configure",
        "cmd.host.upsert",
        "cmd.host.delete",
        "cmd.host.test",
        "cmd.thread.create",
        "cmd.thread.select",
        "cmd.thread.rename",
        "cmd.thread.delete",
        "cmd.context.pin",
        "cmd.settings.update",
        "cmd.settings.test_provider",
        "cmd.settings.test_acp",
        "cmd.acp.refresh_quota",
        "cmd.mcp.upsert",
        "cmd.mcp.delete",
        "cmd.mcp.test",
        "cmd.mcp.import_json",
        "cmd.skills.add_path",
        "cmd.skills.remove_path",
        "cmd.skills.toggle",
        "cmd.policy.update",
        "cmd.gateway.update",
        "cmd.gateway.client.create",
        "cmd.gateway.client.delete",
        "cmd.gateway.refresh_usage",
        "cmd.observer.refresh",
        "cmd.observer.pause_and_review",
        "cmd.observer.review_chat",
        "cmd.observer.resolve_review",
        "cmd.memory.annotate",
        "cmd.memory.add",
        "cmd.memory.delete",
        "debug.telemetry",
        "debug.action_ack",
    ]
    request_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class ServerMessage(ProtocolModel):
    type: Literal["state.snapshot", "state.patch", "state.run_detail", "debug.action", "error"]
    seq: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)

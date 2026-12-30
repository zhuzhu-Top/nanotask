"""Authoritative Pydantic V2 protocol schemas and deterministic TypeScript codegen."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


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
    redact_secrets: bool = True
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


class SettingsView(ProtocolModel):
    execution_mode: Literal["provider", "acp"] = "provider"
    provider: ProviderSettingsView = Field(default_factory=ProviderSettingsView)
    acp: AcpSettingsView = Field(default_factory=AcpSettingsView)
    gateway: GatewaySettingsView = Field(default_factory=GatewaySettingsView)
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


class MissionPhaseView(ProtocolModel):
    id: str
    title: str
    status: Literal["planned", "in_progress", "completed", "skipped"] = "planned"
    objective: str = ""
    outcome: str = ""


class MissionDiscoveryView(ProtocolModel):
    id: str
    fact: str
    evidence: str = ""
    status: Literal["verified", "hypothesis"] = "verified"


class MissionView(ProtocolModel):
    goal: str = ""
    phases: list[MissionPhaseView] = Field(default_factory=list)
    discoveries: list[MissionDiscoveryView] = Field(default_factory=list)
    dead_ends: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    replan_log: list[str] = Field(default_factory=list)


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
    mission: MissionView | None = None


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
    has_mission: bool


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
        "debug.telemetry",
        "debug.action_ack",
    ]
    request_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class ServerMessage(ProtocolModel):
    type: Literal["state.snapshot", "state.patch", "state.run_detail", "debug.action", "error"]
    seq: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)


def generate_typescript_protocol() -> str:
    """Deterministically generate `ui/src/generated/protocol.ts` from Pydantic schemas."""
    return """// AUTO-GENERATED by `nanotask codegen` from nanotask/server/protocol.py.
// DO NOT EDIT BY HAND.

export type HostMode = "local" | "ssh_daemon" | "ssh_agentless";
export type ApiSurface = "responses" | "chat";
export type ReasoningEffort = "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export interface HostView {
  id: string;
  mode: HostMode;
  host: string;
  workspace: string;
  port: number | null;
  identity_file: string;
  has_password: boolean;
  connected: boolean;
  os_info: string;
  last_error: string;
}

export type ExecutionMode = "provider" | "acp";
export type AcpMcpScope = "remote_and_selfdev" | "all" | "none";
export type AcpPermissionMode = "ask" | "auto_read" | "skip_all";

export interface ProviderSettingsView {
  kind: "openai" | "anthropic" | "antigravity" | "gateway";
  base_url: string;
  model: string;
  api_surface: ApiSurface;
  reasoning_effort: ReasoningEffort;
  available_models: string[];
  healthy: boolean;
  last_error: string;
}

export interface AcpProfileView {
  id: string;
  display_name: string;
  default_command: string;
  supports_quota: boolean;
  supports_auto_compact_override: boolean;
}

export interface AcpQuotaBucketView {
  group: string;
  id: string;
  name: string;
  window: string;
  remaining_fraction: number;
  reset_time: string;
}

export interface AcpModelVariantView {
  effort: string;
  label: string;
  model_id: string;
}

export interface AcpModelFamilyView {
  family_id: string;
  display_name: string;
  group: string;
  quota_group: string;
  default_model_id: string;
  description: string;
  variants: AcpModelVariantView[];
}

export interface AcpSettingsView {
  profile: string;
  command: string;
  args: string[];
  model: string;
  effort: string;
  auto_compact_override: string;
  expose_nanotask_mcp: boolean;
  mcp_tool_scope: AcpMcpScope;
  permission_mode: AcpPermissionMode;
  available_profiles: AcpProfileView[];
  available_models: string[];
  available_efforts: string[];
  model_catalog: AcpModelFamilyView[];
  quota_buckets: AcpQuotaBucketView[];
  quota_summary: string;
  healthy: boolean;
  agent_version: string;
  last_error: string;
}

export interface MCPServerView {
  name: string;
  transport: "stdio" | "sse" | "streamableHttp";
  command: string;
  args: string[];
  url: string;
  env: Record<string, string>;
  headers: Record<string, string>;
  enabled: boolean;
  tool_timeout: number;
  health: "online" | "degraded" | "error" | "offline";
  tool_count: number;
  tools: string[];
  error: string;
}

export interface SkillItemView {
  name: string;
  path: string;
  description: string;
  tags: string[];
  enabled: boolean;
  preload: boolean;
}

export interface PolicySettingsView {
  default_exec_policy: "allow" | "ask" | "deny";
  ask_tools: string[];
  deny_tools: string[];
  redact_secrets: boolean;
  max_turns: number;
  max_seconds: number;
  context_window_tokens: number;
  media_retention_turns: number;
  self_dev_enabled: boolean;
  self_dev_require_approval: boolean;
}

export interface GatewayClientView {
  user: string;
  token: string;
  allowed_models: string[];
  max_concurrent: number;
  rpm: number;
  requests: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
}

export interface GatewaySettingsView {
  enabled: boolean;
  running: boolean;
  bind_host: string;
  port: number;
  lan_urls: string[];
  expose_antigravity: boolean;
  expose_current_provider: boolean;
  clients: GatewayClientView[];
  last_error: string;
}

export interface SettingsView {
  execution_mode: ExecutionMode;
  provider: ProviderSettingsView;
  acp: AcpSettingsView;
  gateway: GatewaySettingsView;
  custom_system_prompt: string;
  skill_paths: string[];
  skills: SkillItemView[];
  mcp_servers: MCPServerView[];
  policy: PolicySettingsView;
}

export interface MissionPhaseView {
  id: string;
  title: string;
  status: "planned" | "in_progress" | "completed" | "skipped";
  objective: string;
  outcome: string;
}

export interface MissionDiscoveryView {
  id: string;
  fact: string;
  evidence: string;
  status: "verified" | "hypothesis";
}

export interface MissionView {
  goal: string;
  phases: MissionPhaseView[];
  discoveries: MissionDiscoveryView[];
  dead_ends: string[];
  open_questions: string[];
  replan_log: string[];
}

export interface ArtifactView {
  id: string;
  kind: string;
  title: string;
  path: string;
  mime_type: string;
  data: Record<string, unknown>;
}

export interface ToolCallView {
  call_id: string;
  name: string;
  status: "running" | "completed" | "error" | "waiting_approval";
  arguments: Record<string, unknown>;
  preview: string;
  output: string;
  duration_ms: number;
  is_error: boolean;
  started_at?: string;
}

export type AttachmentKind = "file" | "folder" | "range" | "image" | "pasted" | "changes";

export interface AttachmentView {
  id: string;
  kind: AttachmentKind;
  label: string;
  path: string;
  start_line: number | null;
  end_line: number | null;
  preview: string;
  url: string;
  mime_type: string;
  line_count: number;
}

export interface TimelineEntry {
  seq: number;
  kind: string;
  turn: number;
  role: string;
  text: string;
  reasoning_summary: string;
  tool_name: string;
  call_id: string;
  arguments: Record<string, unknown>;
  duration_ms: number;
  is_error: boolean;
  pinned: boolean;
  artifact_id: string;
  attachments: AttachmentView[];
  timestamp: string;
}

export interface ApprovalView {
  approval_id: string;
  run_id: string;
  call_id: string;
  tool: string;
  reason: string;
  risk: string;
}

export interface ContextMeterView {
  estimated_tokens: number;
  context_window_tokens: number;
  total_tokens: number;
  compactions: number;
  last_real_input_tokens: number;
  last_cached_tokens: number;
  occupancy_pct: number;
  cache_hit_pct: number;
  decayed_images: number;
  pinned_facts: string[];
}

export interface ThreadView {
  thread_id: string;
  host_id: string;
  workspace: string;
  title: string;
  run_ids: string[];
  updated_at: string;
}

export interface RunView {
  run_id: string;
  thread_id: string;
  parent_run_id: string | null;
  role: string;
  background: boolean;
  host_id: string;
  workspace: string;
  execution_mode: ExecutionMode;
  model: string;
  system_prompt: string;
  tools: string[];
  user_prompt: string;
  checkpoint_snapshot_id: string;
  checkpoint_backend: string;
  status: string;
  can_resume: boolean;
  outcome: string | null;
  turn: number;
  streaming_text: string;
  streaming_thought: string;
  final_text: string;
  error: string | null;
  pending_approval: ApprovalView | null;
  human_request_reason: string;
  context: ContextMeterView;
  timeline: TimelineEntry[];
  tool_calls: ToolCallView[];
  artifacts: ArtifactView[];
  mission: MissionView | null;
}

export interface RunSummary {
  run_id: string;
  thread_id: string;
  parent_run_id: string | null;
  role: string;
  background: boolean;
  host_id: string;
  model: string;
  status: string;
  turn: number;
  prompt_preview: string;
  tool_call_count: number;
  has_mission: boolean;
}

export interface WorkspaceSnapshot {
  seq: number;
  active_host_id: string;
  active_thread_id: string;
  active_run_id: string;
  last_undo_snapshot_id: string;
  last_undo_label: string;
  hosts: HostView[];
  threads: Record<string, ThreadView>;
  runs: Record<string, RunSummary>;
  settings: SettingsView;
}

export interface RunEventView {
  run_id: string;
  seq: number;
  kind: string;
  payload: Record<string, unknown>;
  timestamp: string;
}

export interface StatePatch {
  seq: number;
  run_id: string;
  event: RunEventView;
  run?: RunView;
  summary?: RunSummary;
  thread?: ThreadView;
  active_run_id?: string;
  active_thread_id?: string;
}

export interface RunDetail {
  run: RunView;
}

export interface DebugTelemetry {
  url: string;
  active_panel: string;
  active_run_id: string;
  client_seq: number;
  window_errors: string[];
  console_errors: string[];
  store_summary: Record<string, unknown>;
  timestamp: string;
}

export type ClientCommandType =
  | "cmd.run.start"
  | "cmd.run.cancel"
  | "cmd.run.steer"
  | "cmd.run.fork"
  | "cmd.run.resume"
  | "cmd.run.detail"
  | "cmd.approval.decide"
  | "cmd.human.respond"
  | "cmd.host.switch"
  | "cmd.host.configure"
  | "cmd.host.upsert"
  | "cmd.host.delete"
  | "cmd.host.test"
  | "cmd.thread.create"
  | "cmd.thread.select"
  | "cmd.thread.rename"
  | "cmd.thread.delete"
  | "cmd.context.pin"
  | "cmd.settings.update"
  | "cmd.settings.test_provider"
  | "cmd.settings.test_acp"
  | "cmd.acp.refresh_quota"
  | "cmd.mcp.upsert"
  | "cmd.mcp.delete"
  | "cmd.mcp.test"
  | "cmd.mcp.import_json"
  | "cmd.skills.add_path"
  | "cmd.skills.remove_path"
  | "cmd.skills.toggle"
  | "cmd.policy.update"
  | "cmd.gateway.update"
  | "cmd.gateway.client.create"
  | "cmd.gateway.client.delete"
  | "cmd.gateway.refresh_usage"
  | "debug.telemetry"
  | "debug.action_ack";

export interface ClientCommand {
  type: ClientCommandType;
  request_id?: string;
  payload: Record<string, unknown>;
}

export type ServerMessage =
  | { type: "state.snapshot"; seq: number; payload: WorkspaceSnapshot }
  | { type: "state.patch"; seq: number; payload: StatePatch }
  | { type: "state.run_detail"; seq: number; payload: RunDetail }
  | { type: "debug.action"; seq: number; payload: Record<string, unknown> }
  | { type: "error"; seq: number; payload: Record<string, unknown> };
"""

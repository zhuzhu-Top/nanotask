import { create } from "zustand";
import type {
  AttachmentKind, RunEventView, RunSummary, RunView, ServerMessage, SettingsView, WorkspaceSnapshot,
} from "../generated/protocol";
import { resolveActiveBackend } from "./activeBackend";
import { reduceRunEvent, summarizeTitle } from "./runProjection";

export type PanelKind =
  | "timeline" | "files" | "changes" | "observer" | "terminal" | "artifacts" | "context" | "subagents";
export type ConnectionState = "disconnected" | "connecting" | "connected" | "auth_required" | "fixture";

export interface ComposerAttachment {
  id: string;
  kind: AttachmentKind;
  label: string;
  path?: string;
  start_line?: number;
  end_line?: number;
  content?: string;
  upload_id?: string;
  url?: string;
  mime_type?: string;
  line_count?: number;
}

interface AppStoreState {
  snapshot: WorkspaceSnapshot;
  snapshotEpoch: number;
  runDetails: Record<string, RunView>;
  selectedRunId: string;
  activePanel: PanelKind;
  selectedFilePath: string;
  composerDraft: string;
  composerAttachments: ComposerAttachment[];
  settingsOpen: boolean;
  connectionState: ConnectionState;
  token: string;
  lastError: string | null;
  windowErrors: string[];
  consoleErrors: string[];
  setActivePanel: (panel: PanelKind) => void;
  setSelectedFilePath: (path: string) => void;
  setComposerDraft: (text: string) => void;
  appendComposerDraft: (snippet: string) => void;
  addComposerAttachment: (att: Omit<ComposerAttachment, "id"> & { id?: string }) => void;
  removeComposerAttachment: (id: string) => void;
  clearComposerAttachments: () => void;
  setSettingsOpen: (open: boolean) => void;
  setActiveRunId: (runId: string) => void;
  setConnectionState: (state: ConnectionState) => void;
  setToken: (token: string) => void;
  setLastError: (err: string | null) => void;
  recordWindowError: (msg: string) => void;
  recordConsoleError: (msg: string) => void;
  applyServerMessage: (msg: ServerMessage) => void;
  applyServerMessages: (msgs: ServerMessage[]) => void;
  applyFixtureJsonl: (jsonlText: string) => void;
  executeDebugAction: (action: Record<string, unknown>) => Record<string, unknown>;
  reset: () => void;
}

const DEFAULT_SETTINGS: SettingsView = {
  execution_mode: "provider",
  provider: {
    kind: "openai", base_url: "http://127.0.0.1:8765/v1", model: "gpt-5.6-sol", api_surface: "responses",
    reasoning_effort: "off", available_models: [], healthy: false, last_error: "",
  },
  acp: {
    profile: "antigravity",
    command: "",
    args: [],
    model: "",
    effort: "",
    auto_compact_override: "",
    expose_nanotask_mcp: true,
    mcp_tool_scope: "remote_and_selfdev",
    permission_mode: "skip_all",
    available_profiles: [
      { id: "antigravity", display_name: "Antigravity (agy)", default_command: "agy", supports_quota: true, supports_auto_compact_override: true },
      { id: "claude_code", display_name: "Claude Code (ACP)", default_command: "claude-agent-acp", supports_quota: false, supports_auto_compact_override: false },
      { id: "codex", display_name: "Codex CLI (ACP)", default_command: "codex-acp", supports_quota: false, supports_auto_compact_override: false },
      { id: "opencode", display_name: "OpenCode (ACP)", default_command: "opencode", supports_quota: false, supports_auto_compact_override: false },
      { id: "custom_acp", display_name: "Custom ACP Agent", default_command: "", supports_quota: false, supports_auto_compact_override: false },
    ],
    available_models: [],
    available_efforts: [],
    model_catalog: [],
    quota_buckets: [],
    quota_summary: "",
    healthy: false,
    agent_version: "",
    last_error: "",
  },
  gateway: {
    enabled: false,
    running: false,
    bind_host: "0.0.0.0",
    port: 8766,
    lan_urls: [],
    expose_antigravity: true,
    expose_current_provider: false,
    clients: [],
    last_error: "",
  },
  observer: {
    enabled: true,
    model: "",
    turn_interval: 3,
    min_interval_seconds: 8.0,
    max_idle_seconds: 25.0,
  },
  custom_system_prompt: "",
  skill_paths: [],
  skills: [],
  mcp_servers: [],
  policy: {
    default_exec_policy: "allow", ask_tools: [], deny_tools: [],
    max_turns: 0, max_seconds: 0, context_window_tokens: 128000, media_retention_turns: 3,
    self_dev_enabled: false, self_dev_require_approval: false,
  },
};

const EMPTY_SNAPSHOT: WorkspaceSnapshot = {
  seq: 0, active_host_id: "local", active_thread_id: "", active_run_id: "", last_undo_snapshot_id: "", last_undo_label: "",
  hosts: [{ id: "local", mode: "local", host: "localhost", workspace: ".", port: null,
    identity_file: "", has_password: false, connected: true, os_info: "", last_error: "" }],
  threads: {}, runs: {}, settings: DEFAULT_SETTINGS,
};

const initial = () => ({
  snapshot: structuredClone(EMPTY_SNAPSHOT), snapshotEpoch: 0, runDetails: {}, selectedRunId: "",
  activePanel: "timeline" as PanelKind, selectedFilePath: "", composerDraft: "", composerAttachments: [],
  settingsOpen: false, connectionState: "disconnected" as ConnectionState, token: "", lastError: null,
  windowErrors: [], consoleErrors: [],
});

function fixtureRun(event: RunEventView, settings: SettingsView): RunView {
  const queued = event.kind === "run.queued";
  const p = queued ? event.payload : {};
  return {
    run_id: event.run_id, thread_id: String(p.thread_id ?? event.run_id),
    parent_run_id: p.parent_run_id == null ? null : String(p.parent_run_id),
    role: String(p.role ?? ""), background: Boolean(p.background),
    host_id: String(p.host_id ?? "local"), workspace: String(p.workspace ?? "."),
    execution_mode: p.execution_mode === "acp" ? "acp" : "provider",
    model: queued ? String(p.model || resolveActiveBackend(settings).modelId) : "", system_prompt: "", tools: [],
    user_prompt: "", checkpoint_snapshot_id: "", checkpoint_backend: "", status: queued ? "created" : "running",
    can_resume: false, outcome: null, turn: 0, streaming_text: "", streaming_thought: "", final_text: "", error: null, pending_approval: null, human_request_reason: "",
    context: { estimated_tokens: 0, total_tokens: 0, compactions: 0,
      context_window_tokens: settings.policy.context_window_tokens, last_real_input_tokens: 0,
      last_cached_tokens: 0, occupancy_pct: 0, cache_hit_pct: 0, decayed_images: 0, pinned_facts: [] },
    timeline: [], tool_calls: [], artifacts: [], observer: null, side_review: null,
  };
}

export function summarizeRun(run: RunView): RunSummary {
  const { run_id, thread_id, parent_run_id, role, background, host_id, model, status, turn } = run;
  return { run_id, thread_id, parent_run_id, role, background, host_id, model, status, turn,
    prompt_preview: Array.from(run.user_prompt).slice(0, 160).join(""),
    tool_call_count: run.tool_calls.length,
    has_observer: run.observer !== null,
    observer_risk: run.observer?.risk_level ?? "ok" };
}

function projectFixture(jsonlText: string) {
  const snapshot = structuredClone(EMPTY_SNAPSHOT);
  const runDetails: Record<string, RunView> = Object.create(null);
  snapshot.threads = Object.create(null);
  snapshot.runs = Object.create(null);
  for (const line of jsonlText.split("\n")) {
    if (!line.trim()) continue;
    const row = JSON.parse(line) as Partial<RunEventView>;
    const event: RunEventView = {
      run_id: row.run_id ?? "fixture_run", seq: row.seq ?? snapshot.seq + 1,
      kind: row.kind ?? "", payload: row.payload ?? {}, timestamp: row.timestamp ?? "",
    };
    const runId = event.run_id;
    const existing = runDetails[runId];
    const before = existing ?? fixtureRun(event, snapshot.settings);
    const threadId = before.thread_id;
    let thread = Object.hasOwn(snapshot.threads, threadId) ? snapshot.threads[threadId] : undefined;
    if (!thread) thread = { thread_id: threadId, host_id: before.host_id, workspace: before.workspace,
      title: "New Session", run_ids: [], updated_at: event.timestamp };
    if (!existing && before.parent_run_id === null) {
      thread.run_ids.push(runId);
      thread.updated_at = event.timestamp;
      snapshot.active_run_id = runId;
      snapshot.active_thread_id = threadId;
    }
    const after = reduceRunEvent(before, event);
    if (["", "New Session", "Session"].includes(thread.title)) {
      const candidate = event.kind === "model.completed" ? String(event.payload.text || before.streaming_text)
        : event.kind === "run.started" ? String(event.payload.prompt ?? "")
          : event.kind === "user.message" ? String(event.payload.text ?? "") : "";
      thread.title = summarizeTitle(candidate) || thread.title;
    }
    Object.defineProperty(snapshot.threads, threadId, { value: thread, enumerable: true, configurable: true, writable: true });
    runDetails[runId] = after;
    Object.defineProperty(snapshot.runs, runId, { value: summarizeRun(after), enumerable: true, configurable: true, writable: true });
    // Historic fixtures may reuse event sequences; the workspace cursor never goes backwards.
    snapshot.seq = Math.max(snapshot.seq + 1, event.seq);
  }
  return { snapshot, runDetails, selectedRunId: "", connectionState: "fixture" as const, lastError: null };
}

const TERMINAL_RUN_STATUSES = new Set(["completed", "failed", "cancelled", "interrupted"]);

function retainUnchangedTerminalRuns(
  prevRuns: Record<string, RunView>,
  nextSummaries: Record<string, RunSummary>,
): Record<string, RunView> {
  const retained: Record<string, RunView> = {};
  for (const [id, detail] of Object.entries(prevRuns)) {
    const summary = Object.hasOwn(nextSummaries, id) ? nextSummaries[id] : undefined;
    if (
      summary &&
      TERMINAL_RUN_STATUSES.has(detail.status) &&
      TERMINAL_RUN_STATUSES.has(summary.status) &&
      detail.status === summary.status &&
      detail.turn === summary.turn &&
      detail.tool_calls.length === summary.tool_call_count
    ) {
      retained[id] = detail;
    }
  }
  return retained;
}

function seedCreatedActiveRun(
  retained: Record<string, RunView>,
  snapshot: WorkspaceSnapshot,
): Record<string, RunView> {
  const activeId = snapshot.active_run_id;
  if (!activeId || Object.hasOwn(retained, activeId)) return retained;
  const summary = Object.hasOwn(snapshot.runs, activeId) ? snapshot.runs[activeId] : undefined;
  if (!summary || summary.status !== "created") return retained;
  return {
    ...retained,
    [activeId]: {
      run_id: summary.run_id,
      thread_id: summary.thread_id,
      parent_run_id: summary.parent_run_id,
      role: summary.role,
      background: summary.background,
      host_id: summary.host_id,
      workspace: snapshot.threads[summary.thread_id]?.workspace ?? ".",
      execution_mode: snapshot.settings.execution_mode,
      model: summary.model,
      system_prompt: "",
      tools: [],
      user_prompt: "",
      checkpoint_snapshot_id: "",
      checkpoint_backend: "",
      status: "created",
      can_resume: false,
      outcome: null,
      turn: summary.turn,
      streaming_text: "",
      streaming_thought: "",
      final_text: "",
      error: null,
      pending_approval: null,
      human_request_reason: "",
      context: {
        estimated_tokens: 0,
        total_tokens: 0,
        compactions: 0,
        context_window_tokens: snapshot.settings.policy.context_window_tokens,
        last_real_input_tokens: 0,
        last_cached_tokens: 0,
        occupancy_pct: 0,
        cache_hit_pct: 0,
        decayed_images: 0,
        pinned_facts: [],
      },
      timeline: [],
      tool_calls: [],
      artifacts: [],
      observer: null,
      side_review: null,
    },
  };
}

export const useAppStore = create<AppStoreState>((set, get) => ({
  ...initial(),
  setActivePanel: (activePanel) => set({ activePanel }),
  setSelectedFilePath: (selectedFilePath) => set({ selectedFilePath }),
  setComposerDraft: (composerDraft) => set({ composerDraft }),
  appendComposerDraft: (snippet) =>
    set((s) => ({ composerDraft: s.composerDraft ? `${s.composerDraft}\n${snippet}` : snippet })),
  addComposerAttachment: (att) => set((s) => {
    const id = att.id || `att_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
    const isDuplicate = (att.kind === "file" || att.kind === "folder" || att.kind === "changes") &&
      s.composerAttachments.some((x) => x.kind === att.kind && x.path === att.path);
    return isDuplicate ? s : { composerAttachments: [...s.composerAttachments, { ...att, id }] };
  }),
  removeComposerAttachment: (id) => set((s) => ({ composerAttachments: s.composerAttachments.filter((a) => a.id !== id) })),
  clearComposerAttachments: () => set({ composerAttachments: [] }),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setActiveRunId: (selectedRunId) => set({ selectedRunId }),
  setConnectionState: (connectionState) => set({ connectionState }),
  setToken: (token) => set({ token }),
  setLastError: (lastError) => set({ lastError }),
  recordWindowError: (msg) => set((s) => ({ windowErrors: [...s.windowErrors.slice(-49), msg] })),
  recordConsoleError: (msg) => set((s) => ({ consoleErrors: [...s.consoleErrors.slice(-49), msg] })),

  applyServerMessage: (msg) => get().applyServerMessages([msg]),
  applyServerMessages: (msgs) => set((s) => {
    let { snapshot, snapshotEpoch, runDetails, selectedRunId, lastError } = s;
    for (const msg of msgs) {
      if (msg.type === "state.snapshot") {
        const prevSnapshot = snapshot;
        snapshot = msg.payload;
        snapshotEpoch += 1;
        runDetails = seedCreatedActiveRun(retainUnchangedTerminalRuns(runDetails, snapshot.runs), snapshot);
        if (
          selectedRunId &&
          (!Object.hasOwn(snapshot.runs, selectedRunId) ||
            snapshot.active_run_id !== prevSnapshot.active_run_id ||
            snapshot.active_thread_id !== prevSnapshot.active_thread_id)
        ) {
          selectedRunId = "";
        }
        lastError = null;
      } else if (msg.type === "state.run_detail") {
        const { run } = msg.payload;
        // Ordered by the server with patches, and only requested for runs in the workspace.
        if (Object.hasOwn(snapshot.runs, run.run_id)) runDetails = { ...runDetails, [run.run_id]: run };
      } else if (msg.type === "state.patch") {
        const patch = msg.payload;
        if (patch.seq <= snapshot.seq) continue;
        const previous = Object.hasOwn(runDetails, patch.run_id) ? runDetails[patch.run_id] : undefined;
        const base = patch.run ?? previous;
        if (base) {
          const run = reduceRunEvent(base, patch.event);
          if (run !== previous) runDetails = { ...runDetails, [patch.run_id]: run };
        }
        snapshot = {
          ...snapshot, seq: patch.seq,
          runs: patch.summary ? { ...snapshot.runs, [patch.run_id]: patch.summary } : snapshot.runs,
          threads: patch.thread ? { ...snapshot.threads, [patch.thread.thread_id]: patch.thread } : snapshot.threads,
          active_run_id: patch.active_run_id ?? snapshot.active_run_id,
          active_thread_id: patch.active_thread_id ?? snapshot.active_thread_id,
        };
      } else if (msg.type === "error") {
        lastError = String(msg.payload.message ?? "server error");
      }
    }
    return snapshot === s.snapshot && snapshotEpoch === s.snapshotEpoch && runDetails === s.runDetails && selectedRunId === s.selectedRunId && lastError === s.lastError
      ? s : { snapshot, snapshotEpoch, runDetails, selectedRunId, lastError };
  }),
  applyFixtureJsonl: (jsonlText) => set(projectFixture(jsonlText)),
  executeDebugAction: (action) => {
    const kind = String(action.type ?? "");
    if (kind === "select_panel") {
      get().setActivePanel(String(action.panel ?? "timeline") as PanelKind);
    } else if (kind === "open_settings") {
      get().setSettingsOpen(Boolean(action.open ?? true));
    } else if (kind === "select_run") {
      get().setActiveRunId(String(action.run_id ?? ""));
    } else if (kind === "load_fixture" && typeof action.jsonl === "string") {
      get().applyFixtureJsonl(action.jsonl);
    }
    const cur = get();
    return { active_panel: cur.activePanel, settings_open: cur.settingsOpen,
      active_run_id: cur.selectedRunId || cur.snapshot.active_run_id, client_seq: cur.snapshot.seq,
      run_count: Object.keys(cur.snapshot.runs).length, thread_count: Object.keys(cur.snapshot.threads).length };
  },
  reset: () => set(initial()),
}));

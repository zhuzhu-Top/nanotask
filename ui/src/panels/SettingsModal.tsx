import { useEffect, useState } from "react";
import { LOCALES, setLocale, t, useLocale } from "../i18n";
import { ContextWindowPresets } from "./QuickModelBar";
import { AcpModelPicker, formatAcpModelLabel } from "./AcpModelPicker";
import { GatewayTab } from "./GatewayTab";
import {
  BookOpen,
  CheckCircle2,
  FileJson,
  Palette,
  Plug,
  Plus,
  Radio,
  RefreshCw,
  RotateCcw,
  Settings,
  Shield,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import type {
  AcpMcpScope,
  AcpPermissionMode,
  ApiSurface,
  ExecutionMode,
  MCPServerView,
  PolicySettingsView,
  ReasoningEffort,
  SettingsView,
} from "../generated/protocol";
import {
  DEFAULT_APPEARANCE,
  DENSITY_SCALE,
  READ_WIDTH_MAP,
  THEME_PRESETS,
  type AppearanceConfig,
  type FontDensity,
  type ReadWidthPreset,
} from "../theme/presets";

type SettingsTab = "provider" | "gateway" | "mcp" | "skills" | "policy" | "appearance";

interface Props {
  open: boolean;
  settings: SettingsView;
  isSupervised?: boolean;
  appearance: AppearanceConfig;
  onUpdateAppearance: (next: AppearanceConfig) => void;
  onClose: () => void;
    onTestProvider: (payload: { kind?: "openai" | "anthropic" | "antigravity" | "gateway"; base_url: string; api_surface: ApiSurface; api_key?: string }) => void;
  onTestAcp: (payload: { profile?: string; command?: string; args?: string[]; auto_compact_override?: string }) => void;
  onRefreshAcpQuota: () => void;
  onSaveProvider: (payload: Record<string, unknown>) => void;
  onUpsertMcp: (server: Partial<MCPServerView>) => void;
  onDeleteMcp: (name: string) => void;
  onTestMcp: (name: string) => void;
  onImportMcpJson: (rawJson: string) => void;
  onAddSkillPath: (path: string) => void;
  onRemoveSkillPath: (path: string) => void;
  onToggleSkill: (name: string, patch: { enabled?: boolean; preload?: boolean }) => void;
  onUpdatePolicy: (policy: PolicySettingsView) => void;
  onUpdateGateway: (payload: Record<string, unknown>) => void;
  onCreateGatewayClient: (payload: { user: string; allowed_models?: string[]; max_concurrent?: number; rpm?: number }) => void;
  onDeleteGatewayClient: (user: string) => void;
  onRefreshGatewayUsage: () => void;
}

const ACCENT_SWATCHES = ["#d97757", "#4f8ff7", "#3fb984", "#c084fc", "#e5a93c", "#f43f5e"];

export function SettingsModal({
  open,
  settings,
  isSupervised = false,
  appearance,
  onUpdateAppearance,
  onClose,
  onTestProvider,
  onTestAcp,
  onRefreshAcpQuota,
  onSaveProvider,
  onUpsertMcp,
  onDeleteMcp,
  onTestMcp,
  onImportMcpJson,
  onAddSkillPath,
  onRemoveSkillPath,
  onToggleSkill,
  onUpdatePolicy,
  onUpdateGateway,
  onCreateGatewayClient,
  onDeleteGatewayClient,
  onRefreshGatewayUsage,
}: Props) {
  const locale = useLocale();
  const [tab, setTab] = useState<SettingsTab>("provider");
  const p = settings.provider;
  const acp = settings.acp;

  // Backend mode & HTTP Provider state
  const [execMode, setExecMode] = useState<ExecutionMode>(settings.execution_mode);
  const [providerKind, setProviderKind] = useState<"openai" | "anthropic" | "antigravity" | "gateway">(p.kind);
  const [baseUrl, setBaseUrl] = useState(p.base_url);
  const [model, setModel] = useState(p.model);
  const [apiSurface, setApiSurface] = useState<ApiSurface>(p.api_surface);
  const [reasoning, setReasoning] = useState<ReasoningEffort>(p.reasoning_effort);
  const [apiKey, setApiKey] = useState("");
  const [customPrompt, setCustomPrompt] = useState(settings.custom_system_prompt);

  // ACP Agent state
  const [acpProfile, setAcpProfile] = useState(acp.profile);
  const [acpCommand, setAcpCommand] = useState(acp.command);
  const [acpArgsStr, setAcpArgsStr] = useState(acp.args.join(" "));
  const [acpModel, setAcpModel] = useState(acp.model);
  const [acpEffort, setAcpEffort] = useState(acp.effort);
  const [acpAutoCompact, setAcpAutoCompact] = useState(acp.auto_compact_override);
  const [acpExposeMcp, setAcpExposeMcp] = useState(acp.expose_nanotask_mcp);
  const [acpMcpScope, setAcpMcpScope] = useState<AcpMcpScope>(acp.mcp_tool_scope);
  const [acpPermissionMode, setAcpPermissionMode] = useState<AcpPermissionMode>(acp.permission_mode);

  // MCP state
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"stdio" | "sse" | "streamableHttp">("stdio");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [showMcpImport, setShowMcpImport] = useState(false);
  const [mcpImportText, setMcpImportText] = useState("");

  // Skills state
  const [skillPathDraft, setSkillPathDraft] = useState("");

  // Policy state
  const [policyDraft, setPolicyDraft] = useState<PolicySettingsView>(settings.policy);
  const [askToolsStr, setAskToolsStr] = useState(settings.policy.ask_tools.join(", "));
  const [denyToolsStr, setDenyToolsStr] = useState(settings.policy.deny_tools.join(", "));

  // Appearance JSON override state
  const [tokenJsonDraft, setTokenJsonDraft] = useState("");
  const [tokenJsonErr, setTokenJsonErr] = useState("");

  useEffect(() => {
    setExecMode(settings.execution_mode);
    setProviderKind(p.kind);
    setBaseUrl(p.base_url);
    setModel(p.model);
    setApiSurface(p.api_surface);
    setReasoning(p.reasoning_effort);
    setCustomPrompt(settings.custom_system_prompt);
    setAcpProfile(acp.profile);
    setAcpCommand(acp.command);
    setAcpArgsStr(acp.args.join(" "));
    setAcpModel(acp.model);
    setAcpEffort(acp.effort);
    setAcpAutoCompact(acp.auto_compact_override);
    setAcpExposeMcp(acp.expose_nanotask_mcp);
    setAcpMcpScope(acp.mcp_tool_scope);
    setAcpPermissionMode(acp.permission_mode);
    setPolicyDraft(settings.policy);
    setAskToolsStr(settings.policy.ask_tools.join(", "));
    setDenyToolsStr(settings.policy.deny_tools.join(", "));
  }, [
    settings.execution_mode,
    p.kind,
    p.base_url,
    p.model,
    p.api_surface,
    p.reasoning_effort,
    acp.profile,
    acp.command,
    acp.args,
    acp.model,
    acp.effort,
    acp.auto_compact_override,
    acp.expose_nanotask_mcp,
    acp.mcp_tool_scope,
    acp.permission_mode,
    settings.custom_system_prompt,
    settings.policy,
    open,
  ]);

  useEffect(() => {
    if (open) {
      setTokenJsonDraft(JSON.stringify(appearance.tokenOverrides, null, 2));
      setTokenJsonErr("");
    }
  }, [open, appearance.tokenOverrides]);

  if (!open) return null;

  const models = Array.from(new Set([model, ...p.available_models].filter(Boolean)));

  const handleAddMcp = () => {
    const cleanName = mcpName.trim();
    if (!cleanName) return;
    onUpsertMcp({
      name: cleanName,
      transport: mcpTransport,
      command: mcpCommand.trim(),
      args: mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [],
      url: mcpUrl.trim(),
      enabled: true,
      tool_timeout: 30,
    });
    setMcpName("");
    setMcpCommand("");
    setMcpArgs("");
    setMcpUrl("");
  };

  const applyTokenOverrides = () => {
    try {
      const parsed = JSON.parse(tokenJsonDraft || "{}") as Record<string, string>;
      onUpdateAppearance({ ...appearance, tokenOverrides: parsed });
      setTokenJsonErr("");
    } catch (err) {
      setTokenJsonErr(err instanceof Error ? err.message : String(err));
    }
  };

  const tabs: { id: SettingsTab; label: string; icon: React.ReactNode }[] = [
    { id: "provider", label: t("Provider"), icon: <Settings className="h-3.5 w-3.5" /> },
    {
      id: "gateway",
      label: `内网共享${settings.gateway.running ? " · ON" : ""}`,
      icon: <Radio className={`h-3.5 w-3.5 ${settings.gateway.running ? "text-ok" : ""}`} />,
    },
    { id: "mcp", label: `MCP (${settings.mcp_servers.length})`, icon: <Plug className="h-3.5 w-3.5" /> },
    { id: "skills", label: `${t("Skills")} (${settings.skills.length})`, icon: <BookOpen className="h-3.5 w-3.5" /> },
    { id: "policy", label: t("Policy"), icon: <Shield className="h-3.5 w-3.5" /> },
    { id: "appearance", label: t("Appearance & Theme"), icon: <Palette className="h-3.5 w-3.5" /> },
  ];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-line bg-surface p-5 shadow-2xl">
        <div className="flex items-center justify-between border-b border-line pb-3">
          <div className="flex items-center gap-2">
            <Settings className="h-4 w-4 text-accent" />
            <span className="text-base font-semibold text-ink">{t("Provider & Harness Settings")}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-3 flex flex-wrap gap-1.5 border-b border-line pb-3 text-xs sm:text-sm">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                tab === t.id
                  ? "bg-accent text-accent-ink"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {t.icon} {t.label}
            </button>
          ))}
        </div>

        {/* TAB 1: PROVIDER / EXECUTION BACKEND & GLOBAL INSTRUCTIONS */}
        {tab === "provider" && (
          <>
            <div className="mt-4 space-y-4 text-sm">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Execution Backend")}</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setExecMode("provider")}
                    className={`rounded-lg border px-3 py-2 text-left text-xs font-medium transition ${
                      execMode === "provider"
                        ? "border-accent bg-accent/10 text-ink"
                        : "border-line-strong bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <div className="font-semibold">{t("LLM Provider (HTTP)")}</div>
                    <div className="text-[11px] text-ink-muted">{t("NanoTask RunEngine loop via OpenAI / Anthropic API")}</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => setExecMode("acp")}
                    className={`rounded-lg border px-3 py-2 text-left text-xs font-medium transition ${
                      execMode === "acp"
                        ? "border-accent bg-accent/10 text-ink"
                        : "border-line-strong bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <div className="font-semibold">{t("ACP Agent (CLI)")}</div>
                    <div className="text-[11px] text-ink-muted">{t("Antigravity (agy), Claude Code, Codex via stdio ACP")}</div>
                  </button>
                </div>
              </div>

              {execMode === "provider" ? (
                <>
                  <div className="space-y-1.5">
                    <label className="font-medium text-ink-secondary">{t("Provider Kind")}</label>
                    <select
                      value={providerKind}
                      onChange={(e) => {
                        const next = e.target.value as "openai" | "anthropic" | "antigravity" | "gateway";
                        setProviderKind(next);
                        if (next === "antigravity") {
                          if (!baseUrl || baseUrl.includes("127.0.0.1")) {
                            setBaseUrl("https://daily-cloudcode-pa.googleapis.com");
                          }
                          if (!model || model === "gpt-5.6-sol") setModel("gemini-4-neon-high");
                          if (reasoning === "off") setReasoning("high");
                        } else if (next === "gateway") {
                          if (!baseUrl || baseUrl.includes("googleapis.com") || baseUrl.endsWith(":8765/v1")) {
                            setBaseUrl("http://127.0.0.1:8766");
                          }
                          if (reasoning === "off") setReasoning("high");
                        }
                      }}
                      className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                    >
                      <option value="openai">OpenAI-Compatible (/responses or /chat/completions)</option>
                      <option value="anthropic">Anthropic Messages API (/v1/messages)</option>
                      <option value="antigravity">Antigravity Direct (Cloud Code Assist OAuth)</option>
                      <option value="gateway">NanoTask Model Gateway (LAN Shared)</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label className="font-medium text-ink-secondary">{t("OpenAI-Compatible Base URL")}</label>
                    <div className="flex gap-2">
                      <input
                        value={baseUrl}
                        onChange={(e) => setBaseUrl(e.target.value)}
                        placeholder={t("http://127.0.0.1:8765/v1")}
                        className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() =>
                          onTestProvider({
                            kind: providerKind,
                            base_url: baseUrl.trim(),
                            api_surface: apiSurface,
                            api_key: apiKey.trim() || undefined,
                          })
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface-hover px-3 py-2 text-sm font-medium text-ink hover:opacity-90"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        {t("Test / Models")}
                      </button>
                    </div>
                    <div className="flex items-center gap-1.5 pt-0.5 text-xs">
                      {p.healthy ? (
                        <span className="flex items-center gap-1 text-ok">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {t("Online ({n} models advertised)", { n: p.available_models.length })}
                        </span>
                      ) : (
                        <span className="flex items-center gap-1 text-warn">
                          <XCircle className="h-3.5 w-3.5" />
                          {p.last_error || t("Not verified yet — click Test / Models")}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="font-medium text-ink-secondary">{t("Model")}</label>
                    {p.available_models.length > 0 && (
                      <select
                        aria-label={t("Model")}
                        value={model}
                        onChange={(e) => setModel(e.target.value)}
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                      >
                        {models.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                      </select>
                    )}
                    <input
                      value={model}
                      onChange={(e) => setModel(e.target.value)}
                      placeholder={t("e.g. MiniMax-Internal-Model or gpt-5.6-sol")}
                      className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                    />
                  </div>

                  <div className={`grid grid-cols-1 gap-3 ${providerKind === "openai" ? "sm:grid-cols-2" : ""}`}>
                    {providerKind === "openai" && (
                      <div className="space-y-1.5">
                        <label className="font-medium text-ink-secondary">{t("API Surface")}</label>
                        <select
                          value={apiSurface}
                          onChange={(e) => setApiSurface(e.target.value as ApiSurface)}
                          className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                        >
                          <option value="responses">{t("Responses API (/responses)")}</option>
                          <option value="chat">{t("Chat Completions (/chat/completions)")}</option>
                        </select>
                      </div>
                    )}

                    <div className="space-y-1.5">
                      <label className="font-medium text-ink-secondary">{t("Reasoning Effort")}</label>
                      <select
                        value={reasoning}
                        onChange={(e) => setReasoning(e.target.value as ReasoningEffort)}
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                      >
                        <option value="off">{t("off (wire: none)")}</option>
                        <option value="minimal">{t("minimal")}</option>
                        <option value="low">{t("low")}</option>
                        <option value="medium">{t("medium")}</option>
                        <option value="high">{t("high")}</option>
                        <option value="xhigh">{t("xhigh")}</option>
                        <option value="max">{t("max")}</option>
                      </select>
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="font-medium text-ink-secondary">
                      {providerKind === "antigravity"
                        ? "OAuth Token"
                        : providerKind === "gateway"
                        ? "Gateway Token"
                        : t("API Key")}{" "}
                      <span className="text-ink-muted">
                        {providerKind === "antigravity"
                          ? "(自动读取系统凭据 gemini:antigravity-unified，通常留空)"
                          : providerKind === "gateway"
                          ? "(内网网关管理员分配的 Bearer Token)"
                          : t("(optional for local CodeBuddy proxy)")}
                      </span>
                    </label>
                    <input
                      type="password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={
                        providerKind === "antigravity"
                          ? "留空则自动使用本机 agy login 登录态"
                          : providerKind === "gateway"
                          ? "例如 nt_sk_alice_xxxx"
                          : t("Leave blank if using local proxy without auth")
                      }
                      className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                    />
                  </div>
                </>
              ) : (
                <>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label className="font-medium text-ink-secondary">{t("ACP Agent Profile")}</label>
                      <select
                        value={acpProfile}
                        onChange={(e) => setAcpProfile(e.target.value)}
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                      >
                        {acp.available_profiles.map((prof) => (
                          <option key={prof.id} value={prof.id}>
                            {prof.display_name}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="space-y-1.5">
                      <label className="font-medium text-ink-secondary">{t("Permission Mode")}</label>
                      <select
                        value={acpPermissionMode}
                        onChange={(e) => setAcpPermissionMode(e.target.value as AcpPermissionMode)}
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                      >
                        <option value="ask">{t("Ask before sensitive actions")}</option>
                        <option value="auto_read">{t("Auto-approve read/search only")}</option>
                        <option value="skip_all">{t("Auto-approve all tool calls")}</option>
                      </select>
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label className="font-medium text-ink-secondary">{t("Agent Executable Command")}</label>
                    <div className="flex gap-2">
                      <input
                        value={acpCommand}
                        onChange={(e) => setAcpCommand(e.target.value)}
                        placeholder={
                          acp.available_profiles.find((prof) => prof.id === acpProfile)?.default_command ||
                          t("Leave blank for profile default (e.g. agy)")
                        }
                        className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() =>
                          onTestAcp({
                            profile: acpProfile,
                            command: acpCommand.trim(),
                            args: acpArgsStr.trim() ? acpArgsStr.trim().split(/\s+/) : [],
                            auto_compact_override: acpAutoCompact.trim(),
                          })
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface-hover px-3 py-2 text-sm font-medium text-ink hover:opacity-90"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        {t("Test / Discover")}
                      </button>
                    </div>
                    <div className="flex items-center gap-1.5 pt-0.5 text-xs">
                      {acp.healthy ? (
                        <span className="flex items-center gap-1 text-ok">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {t("ACP Ready ({ver}, {n} models)", {
                            ver: acp.agent_version || "v1",
                            n: acp.available_models.length,
                          })}
                        </span>
                      ) : (
                        <span className="flex items-center gap-1 text-warn">
                          <XCircle className="h-3.5 w-3.5" />
                          {acp.last_error || t("Not verified yet — click Test / Discover")}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <label className="font-medium text-ink-secondary">{t("Model & Reasoning Effort")}</label>
                      <span className="font-mono text-xs text-ink-muted">
                        {acpModel
                          ? `${formatAcpModelLabel(acp.model_catalog, acpModel, acpProfile)} (${acpModel})`
                          : t("Agent default")}
                      </span>
                    </div>
                    <AcpModelPicker
                      catalog={acp.model_catalog}
                      fallbackModels={acp.available_models}
                      quotaBuckets={acp.quota_buckets}
                      selectedModelId={acpModel}
                      selectedEffort={acpEffort}
                      onRefresh={() =>
                        onTestAcp({
                          profile: acpProfile,
                          command: acpCommand.trim(),
                          args: acpArgsStr.trim() ? acpArgsStr.trim().split(/\s+/) : [],
                          auto_compact_override: acpAutoCompact.trim(),
                        })
                      }
                      onSelect={(mid, eff) => {
                        setAcpModel(mid);
                        setAcpEffort(eff);
                      }}
                    />
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label className="font-medium text-ink-secondary">{t("Extra CLI Args")}</label>
                      <input
                        value={acpArgsStr}
                        onChange={(e) => setAcpArgsStr(e.target.value)}
                        placeholder="--sandbox"
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between">
                        <label className="font-medium text-ink-secondary">{t("Auto-Compact Override")}</label>
                        <div className="flex gap-1">
                          {(["", "800K", "900K", "95%"] as const).map((preset) => (
                            <button
                              key={preset || "default"}
                              type="button"
                              onClick={() => setAcpAutoCompact(preset)}
                              className={`rounded border px-1.5 py-0.5 text-[10px] ${
                                acpAutoCompact === preset
                                  ? "border-accent bg-accent/15 text-accent"
                                  : "border-line bg-canvas text-ink-muted hover:text-ink"
                              }`}
                            >
                              {preset || t("Default (512K)")}
                            </button>
                          ))}
                        </div>
                      </div>
                      <input
                        value={acpAutoCompact}
                        onChange={(e) => setAcpAutoCompact(e.target.value)}
                        placeholder="e.g. 800K / 900K / 90%"
                        className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                  </div>

                  <div className="space-y-2 rounded-xl border border-line bg-canvas p-3">
                    <div className="flex items-center justify-between gap-2">
                      <label className="flex items-center gap-2 text-xs font-medium text-ink">
                        <input
                          type="checkbox"
                          checked={acpExposeMcp}
                          onChange={(e) => setAcpExposeMcp(e.target.checked)}
                        />
                        {t("Expose NanoTask Tools via stdio MCP Bridge (SSH / SelfDev)")}
                      </label>
                      <select
                        value={acpMcpScope}
                        onChange={(e) => setAcpMcpScope(e.target.value as AcpMcpScope)}
                        disabled={!acpExposeMcp}
                        className="rounded-md border border-line-strong bg-surface px-2 py-1 text-xs text-ink"
                      >
                        <option value="remote_and_selfdev">{t("SSH + SelfDev")}</option>
                        <option value="all">{t("All NanoTask Packs")}</option>
                        <option value="none">{t("Disabled")}</option>
                      </select>
                    </div>
                  </div>

                  {acp.available_profiles.find((prof) => prof.id === acpProfile)?.supports_quota && (
                    <div className="space-y-2 rounded-xl border border-line bg-canvas p-3">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-ink">{t("Account Quota")}</span>
                        <button
                          type="button"
                          onClick={onRefreshAcpQuota}
                          className="inline-flex items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover"
                        >
                          <RefreshCw className="h-3 w-3" /> {t("Refresh Quota")}
                        </button>
                      </div>
                      {acp.quota_buckets.length > 0 ? (
                        <div className="grid grid-cols-1 gap-1.5 text-xs sm:grid-cols-2">
                          {acp.quota_buckets.map((b) => (
                            <div key={`${b.group}:${b.id}`} className="flex items-center justify-between rounded-md border border-line bg-surface px-2.5 py-1.5">
                              <span className="truncate text-ink-secondary">{b.group} · {b.window || b.name}</span>
                              <span className="font-mono font-semibold text-ink">{Math.round(b.remaining_fraction * 100)}%</span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="text-xs text-ink-muted">{t("Click Refresh Quota to query live Antigravity quota.")}</p>
                      )}
                    </div>
                  )}
                </>
              )}

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Global Custom System Instructions")} <span className="text-ink-muted">{t("(injected into Block 0)")}</span>
                </label>
                <textarea
                  rows={3}
                  value={customPrompt}
                  onChange={(e) => setCustomPrompt(e.target.value)}
                  placeholder={t("e.g. Always respond in concise Chinese. Verify code changes with tests before concluding.")}
                  className="w-full rounded-lg border border-line-strong bg-canvas p-2.5 text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="mt-5 flex justify-end gap-2 border-t border-line pt-3">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-line-strong px-4 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
              >
                {t("Cancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  onSaveProvider({
                    execution_mode: execMode,
                    provider: {
                      kind: providerKind,
                      base_url: baseUrl.trim(),
                      model: model.trim(),
                      api_surface: apiSurface,
                      reasoning_effort: reasoning,
                      ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                    },
                    acp: {
                      profile: acpProfile,
                      command: acpCommand.trim(),
                      args: acpArgsStr.trim() ? acpArgsStr.trim().split(/\s+/) : [],
                      model: acpModel.trim(),
                      effort: acpEffort.trim(),
                      auto_compact_override: acpAutoCompact.trim(),
                      expose_nanotask_mcp: acpExposeMcp,
                      mcp_tool_scope: acpMcpScope,
                      permission_mode: acpPermissionMode,
                    },
                    custom_system_prompt: customPrompt,
                  });
                  onClose();
                }}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Save & Apply")}
              </button>
            </div>
          </>
        )}

        {/* TAB 2: MCP SERVERS */}
        {tab === "mcp" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="flex items-center justify-between">
              <p className="text-xs text-ink-muted">
                {t("MCP tools use lazy discovery (`discover_dynamic_tools` -> `call_dynamic_tool`) so initial prompt context stays tiny.")}
              </p>
              <button
                type="button"
                onClick={() => setShowMcpImport((v) => !v)}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong bg-canvas px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
              >
                <FileJson className="h-3.5 w-3.5 text-accent" /> {t("Import mcp.json")}
              </button>
            </div>

            {showMcpImport && (
              <div className="space-y-2 rounded-xl border border-accent/40 bg-canvas p-3">
                <div className="text-xs font-medium text-ink">
                  {t("Paste Claude Desktop / Cursor / CodeBuddy `mcp.json`:")}
                </div>
                <textarea
                  rows={5}
                  value={mcpImportText}
                  onChange={(e) => setMcpImportText(e.target.value)}
                  placeholder='{"mcpServers": {"trace": {"command": "python", "args": ["-m", "trace_mcp"]}}}'
                  className="w-full rounded-lg border border-line-strong bg-codebg p-2.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setShowMcpImport(false)}
                    className="rounded-lg border border-line px-3 py-1 text-xs text-ink-secondary"
                  >
                    {t("Cancel")}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (!mcpImportText.trim()) return;
                      onImportMcpJson(mcpImportText);
                      setMcpImportText("");
                      setShowMcpImport(false);
                    }}
                    className="rounded-lg bg-accent px-3 py-1 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
                  >
                    {t("Import & Connect")}
                  </button>
                </div>
              </div>
            )}

            {/* Existing MCP Servers */}
            <div className="space-y-2">
              {settings.mcp_servers.length === 0 ? (
                <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
                  {t("No MCP servers configured yet. Add one below or click Import mcp.json.")}
                </div>
              ) : (
                settings.mcp_servers.map((srv) => (
                  <div
                    key={srv.name}
                    className="rounded-xl border border-line bg-canvas p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold text-ink">{srv.name}</span>
                        <span className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                          {srv.transport}
                        </span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            srv.health === "online"
                              ? "bg-ok/20 text-ok"
                              : srv.health === "error"
                              ? "bg-bad/20 text-bad"
                              : "bg-codebg text-ink-muted"
                          }`}
                        >
                          {t(srv.health)} ({t("{n} tools", { n: srv.tool_count })})
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onTestMcp(srv.name)}
                          className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        >
                          {t("Reconnect")}
                        </button>
                        <button
                          type="button"
                          onClick={() => onUpsertMcp({ ...srv, enabled: !srv.enabled })}
                          className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        >
                          {srv.enabled ? t("Disable") : t("Enable")}
                        </button>
                        <button
                          type="button"
                          onClick={() => onDeleteMcp(srv.name)}
                          className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                    <div className="mt-1 truncate font-mono text-[11px] text-ink-muted">
                      {srv.transport === "stdio"
                        ? `${srv.command} ${srv.args.join(" ")}`
                        : srv.url}
                    </div>
                    {srv.error && <div className="mt-1 text-bad">{srv.error}</div>}
                    {srv.tools.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {srv.tools.slice(0, 12).map((t) => (
                          <span
                            key={t}
                            className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-accent"
                          >
                            {t}
                          </span>
                        ))}
                        {srv.tools.length > 12 && (
                          <span className="text-[10px] text-ink-muted">
                            {t("+{n} more", { n: srv.tools.length - 12 })}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>

            {/* Add new MCP server form */}
            <div className="space-y-2.5 rounded-xl border border-line bg-canvas p-3.5 text-xs">
              <div className="font-semibold text-ink">{t("Add MCP Server")}</div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  value={mcpName}
                  onChange={(e) => setMcpName(e.target.value)}
                  placeholder={t("Server name (e.g. trace)")}
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                />
                <select
                  value={mcpTransport}
                  onChange={(e) =>
                    setMcpTransport(e.target.value as "stdio" | "sse" | "streamableHttp")
                  }
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
                >
                  <option value="stdio">{t("stdio (local process)")}</option>
                  <option value="streamableHttp">{t("streamableHttp (URL)")}</option>
                  <option value="sse">{t("sse (URL)")}</option>
                </select>
              </div>
              {mcpTransport === "stdio" ? (
                <div className="grid grid-cols-2 gap-2">
                  <input
                    value={mcpCommand}
                    onChange={(e) => setMcpCommand(e.target.value)}
                    placeholder={t("Command (e.g. python / npx)")}
                    className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                  />
                  <input
                    value={mcpArgs}
                    onChange={(e) => setMcpArgs(e.target.value)}
                    placeholder={t("Args space-separated")}
                    className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                  />
                </div>
              ) : (
                <input
                  value={mcpUrl}
                  onChange={(e) => setMcpUrl(e.target.value)}
                  placeholder={t("http://127.0.0.1:8083/mcp")}
                  className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                />
              )}
              <button
                type="button"
                onClick={handleAddMcp}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover"
              >
                <Plus className="h-3.5 w-3.5" /> {t("Add & Connect Server")}
              </button>
            </div>
          </div>
        )}

        {/* TAB 3: SKILLS */}
        {tab === "skills" && (
          <div className="mt-4 space-y-4 text-sm">
            <p className="text-xs text-ink-muted">
              {t("Point to any directory containing `SKILL.md` files (e.g. `C:\\Users\\...\\skills`). Enabled skills are searchable via `search_skills`/`load_skill`; Preloaded skills are pinned directly into Block 0.")}
            </p>

            <div className="flex gap-2">
              <input
                value={skillPathDraft}
                onChange={(e) => setSkillPathDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && skillPathDraft.trim()) {
                    onAddSkillPath(skillPathDraft.trim());
                    setSkillPathDraft("");
                  }
                }}
                placeholder={t("Folder or SKILL.md path (e.g. ~/.cursor/skills)")}
                className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
              <button
                type="button"
                onClick={() => {
                  if (!skillPathDraft.trim()) return;
                  onAddSkillPath(skillPathDraft.trim());
                  setSkillPathDraft("");
                }}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
              >
                <Plus className="h-3.5 w-3.5" /> {t("Add Path")}
              </button>
            </div>

            {settings.skill_paths.length > 0 && (
              <div className="space-y-1">
                <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                  {t("Registered Directories ({n})", { n: settings.skill_paths.length })}
                </div>
                {settings.skill_paths.map((sp) => (
                  <div
                    key={sp}
                    className="flex items-center justify-between rounded-lg border border-line bg-canvas px-3 py-1.5 font-mono text-xs text-ink-secondary"
                  >
                    <span className="truncate">{sp}</span>
                    <button
                      type="button"
                      onClick={() => onRemoveSkillPath(sp)}
                      className="ml-2 rounded p-1 text-ink-muted hover:text-bad"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                {t("Discovered Skills ({n})", { n: settings.skills.length })}
              </div>
              {settings.skills.length === 0 ? (
                <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
                  {t("No skills discovered yet. Add a folder containing `SKILL.md` above.")}
                </div>
              ) : (
                settings.skills.map((sk) => (
                  <div
                    key={sk.name}
                    className="flex items-start justify-between gap-3 rounded-xl border border-line bg-canvas p-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-mono text-sm font-semibold text-ink">{sk.name}</div>
                      {sk.description && (
                        <div className="line-clamp-2 text-ink-secondary">{sk.description}</div>
                      )}
                      <div className="truncate font-mono text-[10px] text-ink-muted">{sk.path}</div>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1.5">
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                        <input
                          type="checkbox"
                          checked={sk.enabled}
                          onChange={(e) => onToggleSkill(sk.name, { enabled: e.target.checked })}
                        />
                        {t("Enabled")}
                      </label>
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                        <input
                          type="checkbox"
                          checked={sk.preload}
                          disabled={!sk.enabled}
                          onChange={(e) => onToggleSkill(sk.name, { preload: e.target.checked })}
                        />
                        {t("Preload")}
                      </label>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* TAB 4: POLICY & BUDGETS */}
        {tab === "policy" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Shell Execution Policy")}</label>
                <select
                  value={policyDraft.default_exec_policy}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      default_exec_policy: e.target.value as "allow" | "ask" | "deny",
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  <option value="allow">{t("Allow automatically")}</option>
                  <option value="ask">{t("Ask human approval (HITL)")}</option>
                  <option value="deny">{t("Deny all shell commands")}</option>
                </select>
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Max Turns per Run (0 = unlimited)")}
                </label>
                <input
                  type="number"
                  min={0}
                  value={policyDraft.max_turns}
                  onChange={(e) => {
                    const n = Number(e.target.value);
                    setPolicyDraft({
                      ...policyDraft,
                      max_turns: Number.isNaN(n) ? 0 : Math.max(0, n),
                    });
                  }}
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Context Window (Tokens)")}</label>
                <input
                  type="number"
                  min={4000}
                  step={4000}
                  value={policyDraft.context_window_tokens}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      context_window_tokens: Number(e.target.value) || 128000,
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
                <ContextWindowPresets value={policyDraft.context_window_tokens} onSelect={(tokens) =>
                  setPolicyDraft({ ...policyDraft, context_window_tokens: tokens })
                } />
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Image Retention Window (Turns)")}
                </label>
                <input
                  type="number"
                  min={0}
                  value={policyDraft.media_retention_turns}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      media_retention_turns: Math.max(0, Number(e.target.value) || 0),
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-ink-secondary">
                {t("Require Approval Tools (comma-separated patterns)")}
              </label>
              <input
                value={askToolsStr}
                onChange={(e) => setAskToolsStr(e.target.value)}
                placeholder={t("e.g. delete, exec, mcp_*")}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-ink-secondary">
                {t("Denied Tools (comma-separated patterns)")}
              </label>
              <input
                value={denyToolsStr}
                onChange={(e) => setDenyToolsStr(e.target.value)}
                placeholder={t("e.g. delete")}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink-secondary">
              <input
                type="checkbox"
                checked={policyDraft.redact_secrets}
                onChange={(e) =>
                  setPolicyDraft({ ...policyDraft, redact_secrets: e.target.checked })
                }
              />
              {t("Enable bidirectional secret & high-entropy token redaction")}
            </label>

            <div className="space-y-2 rounded-xl border border-accent/40 bg-canvas p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-semibold uppercase tracking-wider text-ink">
                  {t("NanoTask Self-Iteration Mode (Opt-In)")}
                </div>
                <span
                  className={`rounded-md border px-2 py-0.5 font-mono text-[11px] font-medium ${
                    isSupervised
                      ? "border-ok/40 bg-ok/10 text-ok"
                      : "border-warn/40 bg-warn/10 text-warn"
                  }`}
                >
                  {isSupervised ? t("Supervised: ON") : t("Supervised: OFF")}
                </span>
              </div>
              <label className="flex cursor-pointer items-start gap-2.5 text-sm text-ink">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={Boolean(policyDraft.self_dev_enabled)}
                  onChange={(e) =>
                    setPolicyDraft({ ...policyDraft, self_dev_enabled: e.target.checked })
                  }
                />
                <span>
                  <span className="font-medium">{t("Enable NanoTask Self-Dev Tools (worktree / trace / reload)")}</span>
                  <span className="block text-xs text-ink-muted">
                    {t("Exposes isolated `worktree`, `read_lints`, `inspect_run_trace`, `ui_state_inspect`, and `selfdev_reload` (also via MCP in ACP mode).")}
                  </span>
                </span>
              </label>
              {!isSupervised && (
                <div className="ml-6 rounded-md border border-warn/30 bg-warn/10 px-2.5 py-1.5 text-xs text-warn">
                  {t("Launch with `nanotask ui --supervised` to enable automatic hot-reload and rollback for `selfdev_reload`.")}
                </div>
              )}

              {policyDraft.self_dev_enabled && (
                <label className="ml-6 flex cursor-pointer items-center gap-2 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={Boolean(policyDraft.self_dev_require_approval)}
                    onChange={(e) =>
                      setPolicyDraft({
                        ...policyDraft,
                        self_dev_require_approval: e.target.checked,
                      })
                    }
                  />
                  {t("Require human approval before executing supervised hot-reload")}
                </label>
              )}
            </div>

            <div className="flex justify-end gap-2 border-t border-line pt-3">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-line-strong px-4 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
              >
                {t("Cancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  onUpdatePolicy({
                    ...policyDraft,
                    ask_tools: askToolsStr
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                    deny_tools: denyToolsStr
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  });
                  onClose();
                }}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Save Policy")}
              </button>
            </div>
          </div>
        )}

        {/* TAB 5: APPEARANCE & EXTENSIBLE THEME */}
        {tab === "gateway" && (
          <GatewayTab
            gateway={settings.gateway}
            onUpdateGateway={onUpdateGateway}
            onCreateClient={onCreateGatewayClient}
            onDeleteClient={onDeleteGatewayClient}
            onRefreshUsage={onRefreshGatewayUsage}
          />
        )}

        {tab === "appearance" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">{t("Language")}</label>
              <select
                value={locale}
                onChange={(e) => setLocale(e.target.value as typeof locale)}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
              >
                {LOCALES.map((loc) => (
                  <option key={loc.id} value={loc.id}>
                    {loc.label}
                  </option>
                ))}
              </select>
              <p className="text-xs text-ink-muted">{t("Select interface language. Takes effect immediately.")}</p>
            </div>
            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">
                {t("Theme Preset (Extensible Token Registry)")}
              </label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {Object.values(THEME_PRESETS).map((preset) => {
                  const selected = appearance.presetId === preset.id;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() =>
                        onUpdateAppearance({ ...appearance, presetId: preset.id, customAccent: "" })
                      }
                      className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-left transition ${
                        selected
                          ? "border-accent bg-accent-soft text-ink"
                          : "border-line bg-canvas text-ink-secondary hover:bg-surface-hover"
                      }`}
                    >
                      <span className="font-medium">{preset.label}</span>
                      <span className="flex items-center gap-1">
                        <span
                          className="h-3.5 w-3.5 rounded-full border border-black/20"
                          style={{ background: preset.tokens.bgCanvas }}
                        />
                        <span
                          className="h-3.5 w-3.5 rounded-full border border-black/20"
                          style={{ background: preset.tokens.accent }}
                        />
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">{t("Accent Color Override")}</label>
              <div className="flex flex-wrap items-center gap-2">
                {ACCENT_SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    title={hex}
                    onClick={() => onUpdateAppearance({ ...appearance, customAccent: hex })}
                    className={`h-7 w-7 rounded-full border-2 transition ${
                      appearance.customAccent === hex ? "scale-110 border-ink" : "border-transparent"
                    }`}
                    style={{ backgroundColor: hex }}
                  />
                ))}
                <input
                  value={appearance.customAccent}
                  onChange={(e) => onUpdateAppearance({ ...appearance, customAccent: e.target.value })}
                  placeholder="#d97757"
                  className="w-28 rounded-lg border border-line-strong bg-canvas px-2.5 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Font Size & Density")}</label>
                <select
                  value={appearance.density}
                  onChange={(e) =>
                    onUpdateAppearance({ ...appearance, density: e.target.value as FontDensity })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  {(Object.keys(DENSITY_SCALE) as FontDensity[]).map((k) => (
                    <option key={k} value={k}>
                      {t(DENSITY_SCALE[k].label)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Reading Column Width")}</label>
                <select
                  value={appearance.readWidth}
                  onChange={(e) =>
                    onUpdateAppearance({
                      ...appearance,
                      readWidth: e.target.value as ReadWidthPreset,
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  {(Object.keys(READ_WIDTH_MAP) as ReadWidthPreset[]).map((k) => (
                    <option key={k} value={k}>
                      {t(READ_WIDTH_MAP[k].label)}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Custom Sans Font Stack")}</label>
                <input
                  value={appearance.sansFont}
                  onChange={(e) => onUpdateAppearance({ ...appearance, sansFont: e.target.value })}
                  placeholder='e.g. "LXGW WenKai", Inter, sans-serif'
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Custom Mono Font Stack")}</label>
                <input
                  value={appearance.monoFont}
                  onChange={(e) => onUpdateAppearance({ ...appearance, monoFont: e.target.value })}
                  placeholder='e.g. "JetBrains Mono", Consolas'
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="font-medium text-ink-secondary">
                  {t("Advanced Token Overrides (JSON)")}
                </label>
                <button
                  type="button"
                  onClick={applyTokenOverrides}
                  className="rounded-md bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent hover:opacity-90"
                >
                  {t("Apply JSON")}
                </button>
              </div>
              <textarea
                rows={3}
                value={tokenJsonDraft}
                onChange={(e) => setTokenJsonDraft(e.target.value)}
                placeholder='{"bgCanvas": "#18181b", "accent": "#10b981", "synKeyword": "#f472b6"}'
                className="w-full rounded-lg border border-line-strong bg-codebg p-2.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
              {tokenJsonErr && <div className="text-xs text-bad">{tokenJsonErr}</div>}
            </div>

            <div className="flex items-center justify-between border-t border-line pt-3">
              <button
                type="button"
                onClick={() => onUpdateAppearance({ ...DEFAULT_APPEARANCE })}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong px-3 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover"
              >
                <RotateCcw className="h-3.5 w-3.5" /> {t("Reset Defaults")}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg bg-accent px-4 py-1.5 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Done")}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

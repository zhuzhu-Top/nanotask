import { useEffect, useState } from "react";
import { CheckCircle2, RefreshCw, XCircle } from "lucide-react";
import type {
  AcpMcpScope,
  AcpPermissionMode,
  ApiSurface,
  ExecutionMode,
  ReasoningEffort,
  SettingsView,
} from "../generated/protocol";
import { t } from "../i18n";
import { Select } from "../shared/Select";
import { AcpConfigSection } from "./AcpConfigSection";

interface Props {
  open: boolean;
  settings: SettingsView;
  onClose: () => void;
  onTestProvider: (payload: {
    kind?: "openai" | "anthropic" | "antigravity" | "gateway";
    base_url: string;
    api_surface: ApiSurface;
    api_key?: string;
  }) => void;
  onTestAcp: (payload: {
    profile?: string;
    command?: string;
    args?: string[];
    auto_compact_override?: string;
  }) => void;
  onRefreshAcpQuota: () => void;
  onSaveProvider: (payload: Record<string, unknown>) => void;
}

export function ProviderTab({
  open,
  settings,
  onClose,
  onTestProvider,
  onTestAcp,
  onRefreshAcpQuota,
  onSaveProvider,
}: Props) {
  const p = settings.provider;
  const acp = settings.acp;

  const [execMode, setExecMode] = useState<ExecutionMode>(settings.execution_mode);
  const [providerKind, setProviderKind] = useState<"openai" | "anthropic" | "antigravity" | "gateway">(p.kind);
  const [baseUrl, setBaseUrl] = useState(p.base_url);
  const [model, setModel] = useState(p.model);
  const [apiSurface, setApiSurface] = useState<ApiSurface>(p.api_surface);
  const [reasoning, setReasoning] = useState<ReasoningEffort>(p.reasoning_effort);
  const [apiKey, setApiKey] = useState("");
  const [customPrompt, setCustomPrompt] = useState(settings.custom_system_prompt);

  const [acpProfile, setAcpProfile] = useState(acp.profile);
  const [acpCommand, setAcpCommand] = useState(acp.command);
  const [acpArgsStr, setAcpArgsStr] = useState(acp.args.join(" "));
  const [acpModel, setAcpModel] = useState(acp.model);
  const [acpEffort, setAcpEffort] = useState(acp.effort);
  const [acpAutoCompact, setAcpAutoCompact] = useState(acp.auto_compact_override);
  const [acpExposeMcp, setAcpExposeMcp] = useState(acp.expose_nanotask_mcp);
  const [acpMcpScope, setAcpMcpScope] = useState<AcpMcpScope>(acp.mcp_tool_scope);
  const [acpPermissionMode, setAcpPermissionMode] = useState<AcpPermissionMode>(acp.permission_mode);
  const [obsEnabled, setObsEnabled] = useState(settings.observer.enabled);
  const [obsModel, setObsModel] = useState(settings.observer.model);
  const [obsInterval, setObsInterval] = useState(String(settings.observer.turn_interval));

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
    setObsEnabled(settings.observer.enabled);
    setObsModel(settings.observer.model);
    setObsInterval(String(settings.observer.turn_interval));
  }, [
    settings.execution_mode, p.kind, p.base_url, p.model, p.api_surface, p.reasoning_effort,
    acp.profile, acp.command, acp.args, acp.model, acp.effort, acp.auto_compact_override,
    acp.expose_nanotask_mcp, acp.mcp_tool_scope, acp.permission_mode,
    settings.observer, settings.custom_system_prompt, open,
  ]);

  const models = Array.from(new Set([model, ...p.available_models].filter(Boolean)));

  return (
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
              <Select
                ariaLabel={t("Provider Kind")}
                value={providerKind}
                options={[
                  { value: "openai", label: "OpenAI-Compatible (/responses or /chat/completions)" },
                  { value: "anthropic", label: "Anthropic Messages API (/v1/messages)" },
                  { value: "antigravity", label: "Antigravity Direct (Cloud Code Assist OAuth)" },
                  { value: "gateway", label: "NanoTask Model Gateway (LAN Shared)" },
                ]}
                onChange={(next) => {
                  setProviderKind(next);
                  if (next === "antigravity") {
                    if (!baseUrl || !baseUrl.includes("googleapis.com")) setBaseUrl("https://daily-cloudcode-pa.googleapis.com");
                    if (!model || model === "gpt-5.6-sol" || model.startsWith("MiniMax")) setModel("gemini-4-neon-high");
                    if (reasoning === "off") setReasoning("high");
                  } else if (next === "gateway") {
                    if (!baseUrl || baseUrl.includes("googleapis.com") || baseUrl.includes("minimax") || baseUrl.endsWith(":8765/v1")) setBaseUrl("http://127.0.0.1:8766");
                    if (reasoning === "off") setReasoning("high");
                  } else if (next === "anthropic") {
                    if (!baseUrl || baseUrl.includes("googleapis.com")) setBaseUrl("https://api.anthropic.com/v1");
                  } else if (next === "openai") {
                    if (!baseUrl || baseUrl.includes("googleapis.com")) setBaseUrl("http://127.0.0.1:8765/v1");
                  }
                }}
              />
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
                <Select
                  ariaLabel={t("Model")}
                  value={model}
                  options={models.map((m) => ({ value: m, label: m }))}
                  onChange={setModel}
                  buttonClassName="flex w-full items-center justify-between gap-2 rounded-lg border border-line-strong bg-canvas px-3 py-2 text-left font-mono text-sm text-ink transition hover:border-accent/60 focus:border-accent focus:outline-none"
                />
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
                  <Select
                    ariaLabel={t("API Surface")}
                    value={apiSurface}
                    options={[
                      { value: "responses", label: t("Responses API (/responses)") },
                      { value: "chat", label: t("Chat Completions (/chat/completions)") },
                    ]}
                    onChange={(v) => setApiSurface(v as ApiSurface)}
                  />
                </div>
              )}

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Reasoning Effort")}</label>
                <Select
                  ariaLabel={t("Reasoning Effort")}
                  value={reasoning}
                  options={[
                    { value: "off", label: t("off (wire: none)") },
                    { value: "minimal", label: t("minimal") },
                    { value: "low", label: t("low") },
                    { value: "medium", label: t("medium") },
                    { value: "high", label: t("high") },
                    { value: "xhigh", label: t("xhigh") },
                    { value: "max", label: t("max") },
                  ]}
                  onChange={(v) => setReasoning(v as ReasoningEffort)}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-ink-secondary">
                {providerKind === "antigravity" ? "OAuth Token" : providerKind === "gateway" ? "Gateway Token" : t("API Key")}{" "}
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
          <AcpConfigSection
            acp={acp}
            acpProfile={acpProfile}
            acpCommand={acpCommand}
            acpArgsStr={acpArgsStr}
            acpModel={acpModel}
            acpEffort={acpEffort}
            acpAutoCompact={acpAutoCompact}
            acpExposeMcp={acpExposeMcp}
            acpMcpScope={acpMcpScope}
            acpPermissionMode={acpPermissionMode}
            onProfileChange={setAcpProfile}
            onCommandChange={setAcpCommand}
            onArgsStrChange={setAcpArgsStr}
            onModelSelect={(mid, eff) => { setAcpModel(mid); setAcpEffort(eff); }}
            onAutoCompactChange={setAcpAutoCompact}
            onExposeMcpChange={setAcpExposeMcp}
            onMcpScopeChange={setAcpMcpScope}
            onPermissionModeChange={setAcpPermissionMode}
            onTestAcp={onTestAcp}
            onRefreshAcpQuota={onRefreshAcpQuota}
          />
        )}

        <div className="space-y-2 rounded-xl border border-line bg-canvas p-3.5">
          <div className="flex items-center justify-between gap-2">
            <label className="inline-flex cursor-pointer items-center gap-2 font-medium text-ink">
              <input
                type="checkbox"
                checked={obsEnabled}
                onChange={(e) => setObsEnabled(e.target.checked)}
              />
              {t("Enable Chinese Live Observer (旁观监工)")}
            </label>
            <span className="text-[11px] text-ink-muted">{t("Auto-summarizes actions & deviations")}</span>
          </div>
          {obsEnabled && (
            <div className="grid grid-cols-1 gap-2 pt-1 sm:grid-cols-3">
              <div className="sm:col-span-2 space-y-1">
                <span className="text-[11px] text-ink-muted">{t("Observer Model (blank = Auto Flash)")}</span>
                <input
                  value={obsModel}
                  onChange={(e) => setObsModel(e.target.value)}
                  placeholder={t("Auto (e.g. gemini-3-flash)")}
                  className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
              <div className="space-y-1">
                <span className="text-[11px] text-ink-muted">{t("Turn Interval")}</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={obsInterval}
                  onChange={(e) => setObsInterval(e.target.value)}
                  className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>
          )}
        </div>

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
              observer: {
                enabled: obsEnabled,
                model: obsModel.trim(),
                turn_interval: Math.max(1, Number(obsInterval) || 3),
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
  );
}

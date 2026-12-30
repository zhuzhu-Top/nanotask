import { CheckCircle2, RefreshCw, XCircle } from "lucide-react";
import type { AcpMcpScope, AcpPermissionMode, AcpSettingsView } from "../generated/protocol";
import { t } from "../i18n";
import { AcpModelPicker, formatAcpModelLabel } from "../shared/AcpModelPicker";
import { Select } from "../shared/Select";

interface Props {
  acp: AcpSettingsView;
  acpProfile: string;
  acpCommand: string;
  acpArgsStr: string;
  acpModel: string;
  acpEffort: string;
  acpAutoCompact: string;
  acpExposeMcp: boolean;
  acpMcpScope: AcpMcpScope;
  acpPermissionMode: AcpPermissionMode;
  onProfileChange: (val: string) => void;
  onCommandChange: (val: string) => void;
  onArgsStrChange: (val: string) => void;
  onModelSelect: (modelId: string, effort: string) => void;
  onAutoCompactChange: (val: string) => void;
  onExposeMcpChange: (val: boolean) => void;
  onMcpScopeChange: (val: AcpMcpScope) => void;
  onPermissionModeChange: (val: AcpPermissionMode) => void;
  onTestAcp: (payload: { profile?: string; command?: string; args?: string[]; auto_compact_override?: string }) => void;
  onRefreshAcpQuota: () => void;
}

export function AcpConfigSection({
  acp,
  acpProfile,
  acpCommand,
  acpArgsStr,
  acpModel,
  acpEffort,
  acpAutoCompact,
  acpExposeMcp,
  acpMcpScope,
  acpPermissionMode,
  onProfileChange,
  onCommandChange,
  onArgsStrChange,
  onModelSelect,
  onAutoCompactChange,
  onExposeMcpChange,
  onMcpScopeChange,
  onPermissionModeChange,
  onTestAcp,
  onRefreshAcpQuota,
}: Props) {
  const triggerTest = () =>
    onTestAcp({
      profile: acpProfile,
      command: acpCommand.trim(),
      args: acpArgsStr.trim() ? acpArgsStr.trim().split(/\s+/) : [],
      auto_compact_override: acpAutoCompact.trim(),
    });

  return (
    <>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label className="font-medium text-ink-secondary">{t("ACP Agent Profile")}</label>
          <Select
            ariaLabel={t("ACP Agent Profile")}
            value={acpProfile}
            options={acp.available_profiles.map((prof) => ({ value: prof.id, label: prof.display_name }))}
            onChange={onProfileChange}
          />
        </div>
        <div className="space-y-1.5">
          <label className="font-medium text-ink-secondary">{t("Permission Mode")}</label>
          <Select
            ariaLabel={t("Permission Mode")}
            value={acpPermissionMode}
            options={[
              { value: "ask", label: t("Ask before sensitive actions") },
              { value: "auto_read", label: t("Auto-approve read/search only") },
              { value: "skip_all", label: t("Auto-approve all tool calls") },
            ]}
            onChange={(v) => onPermissionModeChange(v as AcpPermissionMode)}
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <label className="font-medium text-ink-secondary">{t("Agent Executable Command")}</label>
        <div className="flex gap-2">
          <input
            value={acpCommand}
            onChange={(e) => onCommandChange(e.target.value)}
            placeholder={
              acp.available_profiles.find((prof) => prof.id === acpProfile)?.default_command ||
              t("Leave blank for profile default (e.g. agy)")
            }
            className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
          />
          <button
            type="button"
            onClick={triggerTest}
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
          onRefresh={triggerTest}
          onSelect={onModelSelect}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label className="font-medium text-ink-secondary">{t("Extra CLI Args")}</label>
          <input
            value={acpArgsStr}
            onChange={(e) => onArgsStrChange(e.target.value)}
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
                  onClick={() => onAutoCompactChange(preset)}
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
            onChange={(e) => onAutoCompactChange(e.target.value)}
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
              onChange={(e) => onExposeMcpChange(e.target.checked)}
            />
            {t("Expose NanoTask Tools via stdio MCP Bridge (SSH / SelfDev)")}
          </label>
          <Select
            ariaLabel="MCP Scope"
            value={acpMcpScope}
            disabled={!acpExposeMcp}
            options={[
              { value: "remote_and_selfdev", label: t("SSH + SelfDev") },
              { value: "all", label: t("All NanoTask Packs") },
              { value: "none", label: t("Disabled") },
            ]}
            onChange={(v) => onMcpScopeChange(v as AcpMcpScope)}
            className="w-40"
            buttonClassName="flex w-full items-center justify-between gap-1.5 rounded-md border border-line-strong bg-surface px-2 py-1 text-xs text-ink disabled:opacity-50"
          />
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
  );
}

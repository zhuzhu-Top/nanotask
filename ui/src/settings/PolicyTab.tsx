import { useEffect, useState } from "react";
import type { PolicySettingsView } from "../generated/protocol";
import { ContextWindowPresets } from "../shared/ContextWindowPresets";
import { Select } from "../shared/Select";
import { t } from "../i18n";

interface Props {
  open: boolean;
  policy: PolicySettingsView;
  isSupervised: boolean;
  onClose: () => void;
  onUpdatePolicy: (policy: PolicySettingsView) => void;
}

export function PolicyTab({ open, policy, isSupervised, onClose, onUpdatePolicy }: Props) {
  const [policyDraft, setPolicyDraft] = useState<PolicySettingsView>(policy);
  const [askToolsStr, setAskToolsStr] = useState(policy.ask_tools.join(", "));
  const [denyToolsStr, setDenyToolsStr] = useState(policy.deny_tools.join(", "));

  useEffect(() => {
    setPolicyDraft(policy);
    setAskToolsStr(policy.ask_tools.join(", "));
    setDenyToolsStr(policy.deny_tools.join(", "));
  }, [policy, open]);

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label className="font-medium text-ink-secondary">{t("Shell Execution Policy")}</label>
          <Select
            ariaLabel={t("Shell Execution Policy")}
            value={policyDraft.default_exec_policy}
            options={[
              { value: "allow", label: t("Allow automatically") },
              { value: "ask", label: t("Ask human approval (HITL)") },
              { value: "deny", label: t("Deny all shell commands") },
            ]}
            onChange={(v) =>
              setPolicyDraft({
                ...policyDraft,
                default_exec_policy: v as "allow" | "ask" | "deny",
              })
            }
          />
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
          <ContextWindowPresets
            value={policyDraft.context_window_tokens}
            onSelect={(tokens) => setPolicyDraft({ ...policyDraft, context_window_tokens: tokens })}
          />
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
          onChange={(e) => setPolicyDraft({ ...policyDraft, redact_secrets: e.target.checked })}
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
            onChange={(e) => setPolicyDraft({ ...policyDraft, self_dev_enabled: e.target.checked })}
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
                setPolicyDraft({ ...policyDraft, self_dev_require_approval: e.target.checked })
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
              ask_tools: askToolsStr.split(",").map((s) => s.trim()).filter(Boolean),
              deny_tools: denyToolsStr.split(",").map((s) => s.trim()).filter(Boolean),
            });
            onClose();
          }}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
        >
          {t("Save Policy")}
        </button>
      </div>
    </div>
  );
}

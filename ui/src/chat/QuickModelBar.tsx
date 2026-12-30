import { useEffect, useId, useRef, useState } from "react";
import type { ExecutionMode, ProviderSettingsView, ReasoningEffort, SettingsView } from "../generated/protocol";
import { t } from "../i18n";
import { AcpModelPicker } from "../shared/AcpModelPicker";
import { compactTokens, ContextWindowPresets } from "../shared/ContextWindowPresets";
import { resolveActiveBackend } from "../store/activeBackend";

const efforts: ReasoningEffort[] = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];
const chip =
  "rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink hover:bg-surface-hover aria-pressed:border-accent aria-pressed:text-accent";
const input =
  "min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 text-ink focus:border-accent focus:outline-none";

interface Props {
  settings: SettingsView;
  occupancy?: number;
  placement: "above" | "below";
  onProvider: (payload: {
    kind?: "openai" | "anthropic" | "antigravity" | "gateway";
    base_url?: string;
    model?: string;
    reasoning_effort?: ReasoningEffort;
    api_surface?: ProviderSettingsView["api_surface"];
    refresh_models?: boolean;
  }) => void;
  onAcp: (payload: { execution_mode?: ExecutionMode; acp?: Record<string, unknown> }) => void;
  onTestAcp: (payload: { profile?: string; command?: string }) => void;
  onRefreshQuota: () => void;
  onWindow: (n: number) => void;
}

export function QuickModelBar({
  settings,
  occupancy,
  placement,
  onProvider,
  onAcp,
  onTestAcp,
  onRefreshQuota,
  onWindow,
}: Props) {
  const { provider, acp } = settings;
  const windowTokens = settings.policy.context_window_tokens;
  const [open, setOpen] = useState<"model" | "window" | null>(null);
  const [query, setQuery] = useState("");
  const [custom, setCustom] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const modelButton = useRef<HTMLButtonElement>(null);
  const windowButton = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(null);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);

  const active = resolveActiveBackend(settings);
  const isAcp = active.mode === "acp";
  const activeLabel = active.label;
  const models = provider.available_models.filter((m) =>
    m.toLowerCase().includes(query.trim().toLowerCase())
  );
  const close = () => {
    (open === "model" ? modelButton : windowButton).current?.focus();
    setOpen(null);
  };
  const selectProviderModel = (model: string) => {
    const clean = model.trim();
    if (!clean) return;
    onProvider({ model: clean });
    close();
  };
  const validWindow = Number.isSafeInteger(Number(custom)) && Number(custom) >= 4000;
  const selectWindow = (n: number) => {
    onWindow(n);
    close();
  };
  const activeProfile = acp.available_profiles.find((p) => p.id === acp.profile);

  return (
    <div
      ref={root}
      className="relative flex min-w-0 items-center gap-1"
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          close();
        }
      }}
    >
      <button
        ref={modelButton}
        type="button"
        aria-label={t("Switch model: {model}", { model: activeLabel })}
        aria-expanded={open === "model"}
        aria-controls={open === "model" ? id : undefined}
        className={`${chip} max-w-44 truncate font-mono sm:max-w-64`}
        onClick={() => {
          setQuery("");
          setOpen(open === "model" ? null : "model");
        }}
      >
        {active.displayLabel}
      </button>
      <button
        ref={windowButton}
        type="button"
        aria-label={t("Context window: {size}", { size: compactTokens(windowTokens) })}
        aria-expanded={open === "window"}
        aria-controls={open === "window" ? id : undefined}
        className={`${chip} shrink-0 font-mono`}
        onClick={() => {
          setCustom(String(windowTokens));
          setOpen(open === "window" ? null : "window");
        }}
      >
        Ctx {compactTokens(windowTokens)}
        {occupancy === undefined ? "" : ` · ${occupancy.toFixed(0)}%`}
      </button>
      {open && (
        <div
          key={open}
          id={id}
          role="group"
          aria-label={open === "model" ? t("Model and reasoning") : t("Context window")}
          className={`absolute left-0 z-40 space-y-2 rounded-lg border border-line bg-surface p-3 text-xs shadow-lg ${
            isAcp && open === "model" ? "w-[26rem] max-w-[90vw]" : "w-72 max-w-[80vw]"
          } ${placement === "above" ? "bottom-full mb-1" : "top-full mt-1"}`}
        >
          {open === "model" ? (
            <>
              <div className="flex gap-1 border-b border-line pb-2">
                <button
                  type="button"
                  className={chip}
                  aria-pressed={!isAcp}
                  onClick={() => onAcp({ execution_mode: "provider" })}
                >
                  {t("LLM Provider")}
                </button>
                <button
                  type="button"
                  className={chip}
                  aria-pressed={isAcp}
                  onClick={() => onAcp({ execution_mode: "acp" })}
                >
                  {t("ACP Agent")}
                </button>
              </div>
              {isAcp ? (
                <>
                  {acp.available_profiles.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {acp.available_profiles.map((prof) => (
                        <button
                          key={prof.id}
                          type="button"
                          className={chip}
                          aria-pressed={acp.profile === prof.id}
                          onClick={() => onAcp({ acp: { profile: prof.id } })}
                        >
                          {prof.display_name}
                        </button>
                      ))}
                    </div>
                  )}
                  <AcpModelPicker
                    catalog={acp.model_catalog}
                    fallbackModels={acp.available_models}
                    quotaBuckets={acp.quota_buckets}
                    selectedModelId={acp.model}
                    selectedEffort={acp.effort}
                    compact
                    onRefresh={() => onTestAcp({ profile: acp.profile })}
                    onSelect={(modelId, effort) => {
                      onAcp({ acp: { model: modelId, effort } });
                      close();
                    }}
                  />
                  {activeProfile?.supports_quota && (
                    <div className="space-y-1 border-t border-line pt-2">
                      <div className="flex items-center justify-between">
                        <span className="font-medium text-ink-secondary">{t("Account Quota")}</span>
                        <button type="button" className={chip} onClick={onRefreshQuota}>
                          {t("Refresh Quota")}
                        </button>
                      </div>
                      {acp.quota_buckets.length > 0 ? (
                        <div className="grid grid-cols-2 gap-1 text-[11px] text-ink-muted">
                          {acp.quota_buckets.map((b) => (
                            <div
                              key={`${b.group}:${b.id}`}
                              className="flex justify-between gap-1 rounded bg-canvas px-1.5 py-0.5"
                            >
                              <span className="truncate">
                                {b.group} · {b.window || b.name}
                              </span>
                              <span className="font-mono text-ink">
                                {Math.round(b.remaining_fraction * 100)}%
                              </span>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <p className="text-ink-muted">
                          {acp.last_error || t("Click Refresh Quota to check limits.")}
                        </p>
                      )}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className="flex flex-wrap gap-1">
                    {(
                      [
                        ["openai", "OpenAI"],
                        ["anthropic", "Anthropic"],
                        ["antigravity", "Antigravity"],
                        ["gateway", "Gateway"],
                      ] as const
                    ).map(([kindId, label]) => (
                      <button
                        key={kindId}
                        type="button"
                        className={chip}
                        aria-pressed={provider.kind === kindId}
                        onClick={() =>
                          onProvider(
                            kindId === "antigravity"
                              ? {
                                  kind: "antigravity",
                                  base_url: "https://daily-cloudcode-pa.googleapis.com",
                                  model:
                                    provider.model && !provider.model.startsWith("MiniMax") && provider.model !== "gpt-5.6-sol"
                                      ? provider.model
                                      : "gemini-4-neon-high",
                                  reasoning_effort: provider.reasoning_effort === "off" ? "high" : provider.reasoning_effort,
                                  refresh_models: true,
                                }
                              : { kind: kindId, refresh_models: true }
                          )
                        }
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <div className="flex gap-1">
                    <input
                      aria-label={t("Search or enter model")}
                      autoFocus
                      className={input}
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          selectProviderModel(models.length === 1 ? models[0] : query);
                        }
                      }}
                    />
                    <button
                      type="button"
                      className={chip}
                      onClick={() => onProvider({ refresh_models: true })}
                    >
                      {t("Refresh models")}
                    </button>
                  </div>
                  {models.length ? (
                    <div className="max-h-40 space-y-1 overflow-y-auto">
                      {models.map((m) => (
                        <button
                          key={m}
                          type="button"
                          className={`${chip} block w-full truncate text-left font-mono`}
                          aria-pressed={m === provider.model}
                          onClick={() => selectProviderModel(m)}
                        >
                          {m}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-ink-muted">{t("Enter a model ID and press Enter.")}</p>
                  )}
                  <div className="space-y-1 border-t border-line pt-2">
                    <div className="font-medium text-ink-secondary">{t("Reasoning Effort")}</div>
                    <div className="flex flex-wrap gap-1">
                      {efforts.map((effort) => (
                        <button
                          key={effort}
                          type="button"
                          className={chip}
                          aria-pressed={provider.reasoning_effort === effort}
                          onClick={() => onProvider({ reasoning_effort: effort })}
                        >
                          {effort}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div
                    className="space-y-1 border-t border-line pt-2"
                    role="group"
                    aria-label={t("API Surface")}
                  >
                    <div className="font-medium text-ink-secondary">{t("API Surface")}</div>
                    <div className="flex gap-1">
                      {(["responses", "chat"] as const).map((surface) => (
                        <button
                          key={surface}
                          type="button"
                          className={chip}
                          aria-pressed={provider.api_surface === surface}
                          onClick={() => onProvider({ api_surface: surface })}
                        >
                          {surface}
                        </button>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </>
          ) : (
            <>
              <ContextWindowPresets value={windowTokens} onSelect={selectWindow} />
              <div className="flex gap-1">
                <input
                  aria-label={t("Custom context tokens")}
                  autoFocus
                  className={input}
                  type="number"
                  min={4000}
                  step={1}
                  value={custom}
                  onChange={(e) => setCustom(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && validWindow) {
                      e.preventDefault();
                      selectWindow(Number(custom));
                    }
                  }}
                />
                <button
                  type="button"
                  className={chip}
                  disabled={!validWindow}
                  onClick={() => selectWindow(Number(custom))}
                >
                  {t("Set tokens")}
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

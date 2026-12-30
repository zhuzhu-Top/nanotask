import { useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";
import type { AcpModelFamilyView, AcpQuotaBucketView } from "../generated/protocol";
import { t } from "../i18n";
export { formatAcpModelLabel } from "../store/activeBackend";

const chip =
  "rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink hover:bg-surface-hover aria-pressed:border-accent aria-pressed:bg-accent/15 aria-pressed:text-accent";

function summarizeGroupQuota(
  buckets: AcpQuotaBucketView[],
  quotaGroup: string,
): { text: string; low: boolean } | null {
  if (!quotaGroup) return null;
  const matching = buckets.filter((b) => b.group === quotaGroup);
  if (matching.length === 0) return null;
  let minPct = 100;
  const parts: string[] = [];
  for (const b of matching) {
    const pct = Math.round(b.remaining_fraction * 100);
    if (pct < minPct) minPct = pct;
    const win = b.window === "weekly" ? "Wk" : b.window || b.name;
    parts.push(`${win} ${pct}%`);
  }
  return { text: parts.join(" · "), low: minPct < 15 };
}

interface Props {
  catalog: AcpModelFamilyView[];
  fallbackModels: string[];
  quotaBuckets: AcpQuotaBucketView[];
  selectedModelId: string;
  selectedEffort: string;
  onSelect: (modelId: string, effort: string) => void;
  onRefresh?: () => void;
  compact?: boolean;
}

export function AcpModelPicker({
  catalog,
  fallbackModels,
  quotaBuckets,
  selectedModelId,
  selectedEffort,
  onSelect,
  onRefresh,
  compact = false,
}: Props) {
  const [query, setQuery] = useState("");
  const [activeGroup, setActiveGroup] = useState("All");
  const [showCustom, setShowCustom] = useState(false);
  const [customDraft, setCustomDraft] = useState(selectedModelId);

  const effectiveCatalog = useMemo<AcpModelFamilyView[]>(() => {
    if (catalog.length > 0) return catalog;
    return fallbackModels.map((id) => ({
      family_id: id,
      display_name: id,
      group: "Models",
      quota_group: "",
      default_model_id: id,
      description: "",
      variants: [{ effort: "", label: "Default", model_id: id }],
    }));
  }, [catalog, fallbackModels]);

  const groups = useMemo(() => {
    const seen = new Set<string>(["All"]);
    for (const fam of effectiveCatalog) {
      if (fam.group) seen.add(fam.group);
    }
    return Array.from(seen);
  }, [effectiveCatalog]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return effectiveCatalog.filter((fam) => {
      if (activeGroup !== "All" && fam.group !== activeGroup) return false;
      if (!q) return true;
      return (
        fam.display_name.toLowerCase().includes(q) ||
        fam.family_id.toLowerCase().includes(q) ||
        fam.variants.some((v) => v.model_id.toLowerCase().includes(q))
      );
    });
  }, [effectiveCatalog, activeGroup, query]);

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1.5">
        <input
          aria-label={t("Search or enter model")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && filtered.length > 0) {
              e.preventDefault();
              const first = filtered[0];
              const matchVar =
                first.variants.find((v) => v.model_id === first.default_model_id) ?? first.variants[0];
              if (matchVar) onSelect(matchVar.model_id, matchVar.effort);
            }
          }}
          placeholder={t("Search models (e.g. Neon, Opus, Carbon)...")}
          className="min-w-0 flex-1 rounded-md border border-line-strong bg-canvas px-2.5 py-1.5 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
        />
        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
          >
            <RefreshCw className="h-3 w-3" />
            {t("Refresh models")}
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            setCustomDraft(selectedModelId);
            setShowCustom((v) => !v);
          }}
          aria-pressed={showCustom}
          className={chip}
        >
          {t("Custom ID")}
        </button>
      </div>

      {groups.length > 2 && (
        <div className="flex flex-wrap gap-1" role="group" aria-label={t("Model groups")}>
          {groups.map((grp) => (
            <button
              key={grp}
              type="button"
              aria-pressed={activeGroup === grp}
              onClick={() => setActiveGroup(grp)}
              className={chip}
            >
              {grp === "All" ? t("All") : grp}
            </button>
          ))}
        </div>
      )}

      {showCustom && (
        <div className="flex gap-1.5 rounded-lg border border-line bg-canvas p-2">
          <input
            aria-label={t("Custom model ID")}
            value={customDraft}
            onChange={(e) => setCustomDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && customDraft.trim()) {
                e.preventDefault();
                onSelect(customDraft.trim(), selectedEffort);
              }
            }}
            placeholder="e.g. gemini-4-neon-high"
            className="min-w-0 flex-1 rounded-md border border-line bg-surface px-2 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
          />
          <button
            type="button"
            disabled={!customDraft.trim()}
            onClick={() => onSelect(customDraft.trim(), selectedEffort)}
            className="rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-accent-ink disabled:opacity-50"
          >
            {t("Apply")}
          </button>
        </div>
      )}

      {filtered.length > 0 ? (
        <div className={`space-y-1.5 overflow-y-auto pr-0.5 ${compact ? "max-h-56" : "max-h-64"}`}>
          {filtered.map((fam) => {
            const isSelectedFamily =
              fam.family_id === selectedModelId ||
              fam.variants.some((v) => v.model_id === selectedModelId);
            const quota = summarizeGroupQuota(quotaBuckets, fam.quota_group);
            return (
              <div
                key={fam.family_id}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-2 transition ${
                  isSelectedFamily
                    ? "border-accent bg-accent/10"
                    : "border-line bg-canvas hover:border-line-strong"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        const def =
                          fam.variants.find((v) => v.model_id === fam.default_model_id) ??
                          fam.variants[0];
                        if (def) onSelect(def.model_id, def.effort);
                      }}
                      className="truncate text-left text-xs font-semibold text-ink hover:text-accent"
                    >
                      {fam.display_name}
                    </button>
                    {quota && (
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] ${
                          quota.low ? "bg-warn/15 text-warn" : "bg-surface text-ink-muted"
                        }`}
                      >
                        {quota.text}
                      </span>
                    )}
                  </div>
                  {fam.description && (
                    <div className="truncate text-[11px] text-ink-muted">{fam.description}</div>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-1">
                  {fam.variants.map((v) => {
                    const active =
                      v.model_id === selectedModelId ||
                      (isSelectedFamily && v.effort && v.effort === selectedEffort);
                    return (
                      <button
                        key={v.model_id}
                        type="button"
                        aria-pressed={Boolean(active)}
                        onClick={() => onSelect(v.model_id, v.effort)}
                        className={chip}
                        title={v.model_id}
                      >
                        {v.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-lg border border-dashed border-line bg-canvas p-3 text-center text-xs text-ink-muted">
          {effectiveCatalog.length === 0
            ? t("No ACP models loaded yet — click Refresh models to discover available models.")
            : t("No models match your search.")}
        </div>
      )}
    </div>
  );
}

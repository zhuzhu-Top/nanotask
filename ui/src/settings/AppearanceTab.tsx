import { useEffect, useState } from "react";
import { RotateCcw } from "lucide-react";
import { LOCALES, setLocale, t, useLocale } from "../i18n";
import { Select } from "../shared/Select";
import {
  DEFAULT_APPEARANCE,
  DENSITY_SCALE,
  READ_WIDTH_MAP,
  THEME_PRESETS,
  type AppearanceConfig,
  type FontDensity,
  type ReadWidthPreset,
} from "../theme/presets";

const ACCENT_SWATCHES = ["#d97757", "#4f8ff7", "#3fb984", "#c084fc", "#e5a93c", "#f43f5e"];

interface Props {
  open: boolean;
  appearance: AppearanceConfig;
  onUpdateAppearance: (next: AppearanceConfig) => void;
  onClose: () => void;
}

export function AppearanceTab({ open, appearance, onUpdateAppearance, onClose }: Props) {
  const locale = useLocale();
  const [tokenJsonDraft, setTokenJsonDraft] = useState("");
  const [tokenJsonErr, setTokenJsonErr] = useState("");

  useEffect(() => {
    if (open) {
      setTokenJsonDraft(JSON.stringify(appearance.tokenOverrides, null, 2));
      setTokenJsonErr("");
    }
  }, [open, appearance.tokenOverrides]);

  const applyTokenOverrides = () => {
    try {
      const parsed = JSON.parse(tokenJsonDraft || "{}") as Record<string, string>;
      onUpdateAppearance({ ...appearance, tokenOverrides: parsed });
      setTokenJsonErr("");
    } catch (err) {
      setTokenJsonErr(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div className="space-y-2">
        <label className="font-medium text-ink-secondary">{t("Language")}</label>
        <div className="grid grid-cols-2 gap-2" role="group" aria-label={t("Language")}>
          {LOCALES.map((loc) => {
            const selected = locale === loc.id;
            return (
              <button
                key={loc.id}
                type="button"
                aria-pressed={selected}
                onClick={() => setLocale(loc.id)}
                className={`rounded-xl border px-3 py-2 text-left text-sm font-medium transition ${
                  selected
                    ? "border-accent bg-accent-soft text-ink"
                    : "border-line bg-canvas text-ink-secondary hover:bg-surface-hover hover:text-ink"
                }`}
              >
                {loc.label}
              </button>
            );
          })}
        </div>
        <p className="text-xs text-ink-muted">{t("Select interface language. Takes effect immediately.")}</p>
      </div>

      <div className="space-y-2">
        <label className="font-medium text-ink-secondary">{t("Theme Preset (Extensible Token Registry)")}</label>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {Object.values(THEME_PRESETS).map((preset) => {
            const selected = appearance.presetId === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => onUpdateAppearance({ ...appearance, presetId: preset.id, customAccent: "" })}
                className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-left transition ${
                  selected
                    ? "border-accent bg-accent-soft text-ink"
                    : "border-line bg-canvas text-ink-secondary hover:bg-surface-hover"
                }`}
              >
                <span className="font-medium">{preset.label}</span>
                <span className="flex items-center gap-1">
                  <span className="h-3.5 w-3.5 rounded-full border border-black/20" style={{ background: preset.tokens.bgCanvas }} />
                  <span className="h-3.5 w-3.5 rounded-full border border-black/20" style={{ background: preset.tokens.accent }} />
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
          <Select
            ariaLabel={t("Font Size & Density")}
            value={appearance.density}
            options={(Object.keys(DENSITY_SCALE) as FontDensity[]).map((k) => ({
              value: k,
              label: t(DENSITY_SCALE[k].label),
            }))}
            onChange={(val) => onUpdateAppearance({ ...appearance, density: val })}
          />
        </div>

        <div className="space-y-1.5">
          <label className="font-medium text-ink-secondary">{t("Reading Column Width")}</label>
          <Select
            ariaLabel={t("Reading Column Width")}
            value={appearance.readWidth}
            options={(Object.keys(READ_WIDTH_MAP) as ReadWidthPreset[]).map((k) => ({
              value: k,
              label: t(READ_WIDTH_MAP[k].label),
            }))}
            onChange={(val) => onUpdateAppearance({ ...appearance, readWidth: val })}
          />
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
          <label className="font-medium text-ink-secondary">{t("Advanced Token Overrides (JSON)")}</label>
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
  );
}

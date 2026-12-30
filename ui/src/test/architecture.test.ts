/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import { resolveActiveBackend } from "../store/activeBackend";
import { useAppStore } from "../store/useAppStore";

/**
 * Only these files are permitted to read backend-specific `settings.provider` or `settings.acp` directly:
 * - `store/activeBackend.ts`: the single canonical active-backend selector
 * - `store/useAppStore.ts`: initial DEFAULT_SETTINGS definition
 * - `panels/SettingsModal.tsx` & `panels/QuickModelBar.tsx`: dedicated backend configuration editors
 */
const ALLOWED_RAW_BACKEND_FILES = new Set([
  "store/activeBackend.ts",
  "store/useAppStore.ts",
  "panels/SettingsModal.tsx",
  "panels/QuickModelBar.tsx",
]);

const uiSources = import.meta.glob<string>(
  ["../**/*.ts", "../**/*.tsx", "!../**/*.test.*", "!../test/**", "!../generated/**"],
  { query: "?raw", import: "default", eager: true },
);

describe("UI architectural invariants", () => {
  it("forbids direct settings.provider / settings.acp reads outside canonical selector and backend editors", () => {
    expect(Object.keys(uiSources).length).toBeGreaterThan(10);
    const offenders: string[] = [];
    const forbidden = /\b(?:settings\.provider|settings\.acp|providerSettings|acpSettings)\b/;
    for (const [rawPath, src] of Object.entries(uiSources)) {
      const rel = rawPath.replace(/^\.\.\//, "");
      if (ALLOWED_RAW_BACKEND_FILES.has(rel)) continue;
      if (forbidden.test(src)) {
        offenders.push(rel);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("resolves active backend consistently for both provider and ACP modes", () => {
    useAppStore.getState().reset();
    const base = useAppStore.getState().snapshot.settings;

    const prov = resolveActiveBackend(base);
    expect(prov.mode).toBe("provider");
    expect(prov.displayLabel).toBe(base.provider.model);
    expect(prov.healthy).toBe(base.provider.healthy);
    expect(prov.subtitle).toBe("MCP 0/0 · Skills 0");

    const acp = resolveActiveBackend({
      ...base,
      execution_mode: "acp",
      acp: {
        ...base.acp,
        profile: "antigravity",
        model: "gemini-4-neon-high",
        healthy: true,
        expose_nanotask_mcp: true,
        mcp_tool_scope: "remote_and_selfdev",
        model_catalog: [
          {
            family_id: "gemini-4-neon",
            display_name: "Gemini Neon",
            group: "Gemini",
            quota_group: "Gemini Models",
            default_model_id: "gemini-4-neon-high",
            description: "",
            variants: [{ effort: "high", label: "High", model_id: "gemini-4-neon-high" }],
          },
        ],
      },
    });
    expect(acp.mode).toBe("acp");
    expect(acp.label).toBe("Gemini Neon · High");
    expect(acp.displayLabel).toBe("ACP · Gemini Neon · High");
    expect(acp.healthy).toBe(true);
    expect(acp.subtitle).toBe("Antigravity (agy) · MCP Bridge · Skills 0");
  });
});

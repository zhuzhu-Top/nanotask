/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import { resolveActiveBackend } from "../store/activeBackend";
import { useAppStore } from "../store/useAppStore";

/**
 * Only these files are permitted to read backend-specific `settings.provider` or `settings.acp` directly:
 * - `store/activeBackend.ts`: the single canonical active-backend selector
 * - `store/useAppStore.ts`: initial DEFAULT_SETTINGS definition
 * - `settings/*` & `chat/QuickModelBar.tsx`: dedicated backend configuration editors
 */
const ALLOWED_RAW_BACKEND_FILES = new Set([
  "store/activeBackend.ts",
  "store/useAppStore.ts",
  "settings/SettingsModal.tsx",
  "settings/ProviderTab.tsx",
  "settings/AcpConfigSection.tsx",
  "chat/QuickModelBar.tsx",
]);

const MAX_UI_FILE_LINES = 450;

const uiSources = import.meta.glob<string>(
  ["../**/*.ts", "../**/*.tsx", "!../**/*.test.*", "!../test/**", "!../generated/**"],
  { query: "?raw", import: "default", eager: true },
);

function importedDomain(specifier: string, fromDomain: string): string | null {
  if (!specifier.startsWith(".")) return null;
  const parts = specifier.split("/");
  if (parts[0] === ".") return fromDomain;
  if (parts[0] === ".." && parts[1]) return parts[1];
  return null;
}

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

  it("enforces single-file size ceiling (<= 450 lines) across domain modules", () => {
    const oversized: string[] = [];
    for (const [rawPath, src] of Object.entries(uiSources)) {
      const rel = rawPath.replace(/^\.\.\//, "");
      // i18n/locales.ts is a pure translation dictionary data table.
      if (rel === "i18n/locales.ts") continue;
      const lineCount = src.split("\n").length;
      if (lineCount > MAX_UI_FILE_LINES) {
        oversized.push(`${rel} (${lineCount} lines)`);
      }
    }
    expect(oversized).toEqual([]);
  });

  it("enforces clean domain dependency boundaries (no upward foundation imports or cross-feature imports)", () => {
    const violations: string[] = [];
    const foundation = new Set(["theme", "i18n", "generated"]);
    const featureDomains = new Set(["chat", "editor", "git", "settings", "terminal"]);

    for (const [rawPath, src] of Object.entries(uiSources)) {
      const rel = rawPath.replace(/^\.\.\//, "");
      const slash = rel.indexOf("/");
      if (slash === -1) continue;
      const domain = rel.slice(0, slash);

      const matches = src.matchAll(/^\s*import\s+(?:type\s+)?[\s\S]*?\s+from\s+["']([^"']+)["']/gm);
      for (const m of matches) {
        const target = importedDomain(m[1], domain);
        if (!target || target === domain) continue;

        if (foundation.has(domain) && (featureDomains.has(target) || target === "workbench" || target === "shared" || target === "store" || target === "transport")) {
          violations.push(`${rel} -> ${target}`);
        } else if (domain === "transport" && (featureDomains.has(target) || target === "workbench" || target === "shared")) {
          violations.push(`${rel} -> ${target}`);
        } else if (domain === "store" && (featureDomains.has(target) || target === "workbench" || target === "shared")) {
          violations.push(`${rel} -> ${target}`);
        } else if (domain === "shared" && (featureDomains.has(target) || target === "workbench")) {
          violations.push(`${rel} -> ${target}`);
        } else if (featureDomains.has(domain) && featureDomains.has(target)) {
          violations.push(`${rel} -> ${target}`);
        }
      }
    }
    expect(violations).toEqual([]);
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

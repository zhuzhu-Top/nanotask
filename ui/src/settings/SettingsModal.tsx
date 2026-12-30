import { useState } from "react";
import { BookOpen, Palette, Plug, Radio, Settings, Shield, X } from "lucide-react";
import type { ApiSurface, MCPServerView, PolicySettingsView, SettingsView } from "../generated/protocol";
import { t, useLocale } from "../i18n";
import type { AppearanceConfig } from "../theme/presets";
import { AppearanceTab } from "./AppearanceTab";
import { GatewayTab } from "./GatewayTab";
import { McpTab } from "./McpTab";
import { PolicyTab } from "./PolicyTab";
import { ProviderTab } from "./ProviderTab";
import { SkillsTab } from "./SkillsTab";

type SettingsTab = "provider" | "gateway" | "mcp" | "skills" | "policy" | "appearance";

interface Props {
  open: boolean;
  settings: SettingsView;
  isSupervised?: boolean;
  appearance: AppearanceConfig;
  onUpdateAppearance: (next: AppearanceConfig) => void;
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
  onUpsertMcp: (server: Partial<MCPServerView>) => void;
  onDeleteMcp: (name: string) => void;
  onTestMcp: (name: string) => void;
  onImportMcpJson: (rawJson: string) => void;
  onAddSkillPath: (path: string) => void;
  onRemoveSkillPath: (path: string) => void;
  onToggleSkill: (name: string, patch: { enabled?: boolean; preload?: boolean }) => void;
  onUpdatePolicy: (policy: PolicySettingsView) => void;
  onUpdateGateway: (payload: Record<string, unknown>) => void;
  onCreateGatewayClient: (payload: {
    user: string;
    allowed_models?: string[];
    max_concurrent?: number;
    rpm?: number;
  }) => void;
  onDeleteGatewayClient: (user: string) => void;
  onRefreshGatewayUsage: () => void;
}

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
  useLocale();
  const [tab, setTab] = useState<SettingsTab>("provider");
  if (!open) return null;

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4">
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
          {tabs.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                tab === item.id
                  ? "bg-accent text-accent-ink"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {item.icon} {item.label}
            </button>
          ))}
        </div>

        {tab === "provider" && (
          <ProviderTab
            open={open}
            settings={settings}
            onClose={onClose}
            onTestProvider={onTestProvider}
            onTestAcp={onTestAcp}
            onRefreshAcpQuota={onRefreshAcpQuota}
            onSaveProvider={onSaveProvider}
          />
        )}

        {tab === "gateway" && (
          <GatewayTab
            gateway={settings.gateway}
            onUpdateGateway={onUpdateGateway}
            onCreateClient={onCreateGatewayClient}
            onDeleteClient={onDeleteGatewayClient}
            onRefreshUsage={onRefreshGatewayUsage}
          />
        )}

        {tab === "mcp" && (
          <McpTab
            servers={settings.mcp_servers}
            onUpsertMcp={onUpsertMcp}
            onDeleteMcp={onDeleteMcp}
            onTestMcp={onTestMcp}
            onImportMcpJson={onImportMcpJson}
          />
        )}

        {tab === "skills" && (
          <SkillsTab
            skillPaths={settings.skill_paths}
            skills={settings.skills}
            onAddSkillPath={onAddSkillPath}
            onRemoveSkillPath={onRemoveSkillPath}
            onToggleSkill={onToggleSkill}
          />
        )}

        {tab === "policy" && (
          <PolicyTab
            open={open}
            policy={settings.policy}
            isSupervised={isSupervised}
            onClose={onClose}
            onUpdatePolicy={onUpdatePolicy}
          />
        )}

        {tab === "appearance" && (
          <AppearanceTab
            open={open}
            appearance={appearance}
            onUpdateAppearance={onUpdateAppearance}
            onClose={onClose}
          />
        )}
      </div>
    </div>
  );
}

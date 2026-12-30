import type { AcpModelFamilyView, ExecutionMode, SettingsView } from "../generated/protocol";

export interface ActiveBackendSummary {
  mode: ExecutionMode;
  modelId: string;
  label: string;
  displayLabel: string;
  healthy: boolean;
  subtitle: string;
}

export function formatAcpModelLabel(
  catalog: AcpModelFamilyView[],
  modelId: string,
  fallbackProfile: string,
): string {
  const clean = modelId.trim();
  if (!clean) return fallbackProfile;
  for (const fam of catalog) {
    if (fam.family_id === clean) return fam.display_name;
    const matched = fam.variants.find((v) => v.model_id === clean);
    if (matched) {
      return matched.effort ? `${fam.display_name} · ${matched.label}` : fam.display_name;
    }
  }
  return clean;
}

/**
 * Single canonical selector for the active execution backend across all UI surfaces.
 * Display components MUST read active model, label, health, and status summary from here
 * rather than accessing `settings.provider.*` or `settings.acp.*` directly.
 */
export function resolveActiveBackend(settings: SettingsView): ActiveBackendSummary {
  const enabledSkills = settings.skills.filter((s) => s.enabled).length;
  if (settings.execution_mode === "acp") {
    const acp = settings.acp;
    const modelId = acp.model || acp.profile;
    const label = formatAcpModelLabel(acp.model_catalog, acp.model, acp.profile);
    const profileMeta = acp.available_profiles.find((p) => p.id === acp.profile);
    const profileName = profileMeta?.display_name || acp.profile;
    const bridgeLabel =
      acp.expose_nanotask_mcp && acp.mcp_tool_scope !== "none" ? "MCP Bridge" : "MCP Off";
    return {
      mode: "acp",
      modelId,
      label,
      displayLabel: `ACP · ${label}`,
      healthy: acp.healthy,
      subtitle: `${profileName} · ${bridgeLabel} · Skills ${enabledSkills}`,
    };
  }
  const prov = settings.provider;
  const onlineMcp = settings.mcp_servers.filter((s) => s.health === "online").length;
  return {
    mode: "provider",
    modelId: prov.model,
    label: prov.model,
    displayLabel: prov.model,
    healthy: prov.healthy,
    subtitle: `MCP ${onlineMcp}/${settings.mcp_servers.length} · Skills ${enabledSkills}`,
  };
}

import type { SettingsView } from "../generated/protocol";
import { RestoreModal } from "../git/RestoreModal";
import { SettingsModal } from "../settings/SettingsModal";
import type { PaletteMode } from "../store/useWorkbenchStore";
import type { AppearanceConfig } from "../theme/presets";
import type { NanoTaskWSClient } from "../transport/wsClient";
import { CommandPalette, type PaletteCommand } from "./CommandPalette";
import { WorkspacePickerModal } from "./WorkspacePickerModal";

interface Props {
  paletteMode: PaletteMode;
  paletteCommands: PaletteCommand[];
  workspacePicker: { hostId: string; path: string } | null;
  restoreTarget: { runId: string; snapshotId: string; prompt: string } | null;
  settingsOpen: boolean;
  settings: SettingsView;
  activeHostId: string;
  token: string;
  isSupervised: boolean;
  appearance: AppearanceConfig;
  send: (type: Parameters<NanoTaskWSClient["send"]>[0]["type"], payload: Record<string, unknown>) => void;
  onClosePalette: () => void;
  onOpenFile: (path: string) => void;
  onCloseWorkspacePicker: () => void;
  onConfirmWorkspace: (hostId: string, path: string) => void;
  onUpdateAppearance: (next: AppearanceConfig) => void;
  onCloseSettings: () => void;
  onCloseRestore: () => void;
  onRestored: (refill: string) => void;
}

export function WorkbenchModals({
  paletteMode,
  paletteCommands,
  workspacePicker,
  restoreTarget,
  settingsOpen,
  settings,
  activeHostId,
  token,
  isSupervised,
  appearance,
  send,
  onClosePalette,
  onOpenFile,
  onCloseWorkspacePicker,
  onConfirmWorkspace,
  onUpdateAppearance,
  onCloseSettings,
  onCloseRestore,
  onRestored,
}: Props) {
  return (
    <>
      <CommandPalette
        mode={paletteMode}
        hostId={activeHostId}
        token={token}
        commands={paletteCommands}
        onClose={onClosePalette}
        onOpenFile={onOpenFile}
      />

      {workspacePicker && (
        <WorkspacePickerModal
          hostId={workspacePicker.hostId}
          initialPath={workspacePicker.path}
          token={token}
          onClose={onCloseWorkspacePicker}
          onConfirm={(path) => onConfirmWorkspace(workspacePicker.hostId, path)}
        />
      )}

      <SettingsModal
        open={settingsOpen}
        settings={settings}
        isSupervised={isSupervised}
        appearance={appearance}
        onUpdateAppearance={onUpdateAppearance}
        onClose={onCloseSettings}
        onTestProvider={(payload) => send("cmd.settings.test_provider", payload)}
        onTestAcp={(payload) => send("cmd.settings.test_acp", payload)}
        onRefreshAcpQuota={() => send("cmd.acp.refresh_quota", {})}
        onSaveProvider={(payload) => send("cmd.settings.update", payload)}
        onUpsertMcp={(srv) => send("cmd.mcp.upsert", srv as Record<string, unknown>)}
        onDeleteMcp={(name) => send("cmd.mcp.delete", { name })}
        onTestMcp={(name) => send("cmd.mcp.test", { name })}
        onImportMcpJson={(rawJson) => send("cmd.mcp.import_json", { json: rawJson })}
        onAddSkillPath={(path) => send("cmd.skills.add_path", { path })}
        onRemoveSkillPath={(path) => send("cmd.skills.remove_path", { path })}
        onToggleSkill={(name, patch) => send("cmd.skills.toggle", { name, ...patch })}
        onUpdatePolicy={(policy) => send("cmd.policy.update", policy as unknown as Record<string, unknown>)}
        onUpdateGateway={(payload) => send("cmd.gateway.update", payload)}
        onCreateGatewayClient={(payload) => send("cmd.gateway.client.create", payload)}
        onDeleteGatewayClient={(user) => send("cmd.gateway.client.delete", { user })}
        onRefreshGatewayUsage={() => send("cmd.gateway.refresh_usage", {})}
      />

      <RestoreModal
        open={restoreTarget !== null}
        hostId={activeHostId}
        token={token}
        runId={restoreTarget?.runId ?? ""}
        snapshotId={restoreTarget?.snapshotId ?? ""}
        promptPreview={restoreTarget?.prompt ?? ""}
        onClose={onCloseRestore}
        onRestored={onRestored}
      />
    </>
  );
}

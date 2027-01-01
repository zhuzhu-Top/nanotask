import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { QuickModelBar } from "../chat/QuickModelBar";
import { t } from "../i18n";
import { ErrorBoundary } from "../shared/ErrorBoundary";
import { resolveActiveBackend } from "../store/activeBackend";
import { useAppStore, type PanelKind } from "../store/useAppStore";
import { useWorkbenchStore } from "../store/useWorkbenchStore";
import { TerminalPanel } from "../terminal/TerminalPanel";
import { THEME_PRESETS, type AppearanceConfig } from "../theme/presets";
import { apiFetch } from "../transport/apiClient";
import type { NanoTaskWSClient } from "../transport/wsClient";
import { ActivityBar } from "./ActivityBar";
import { AgentDock } from "./AgentDock";
import { ChatDockPane } from "./ChatDockPane";
import type { PaletteCommand } from "./CommandPalette";
import { LeftSidebar } from "./LeftSidebar";
import { StatusBar } from "./StatusBar";
import { TitleBar } from "./TitleBar";
import { useWorkbenchResize } from "./useWorkbenchResize";
import { useWorkbenchShortcuts } from "./useWorkbenchShortcuts";
import { useWorkspaceWatcher } from "./useWorkspaceWatcher";
import { WorkbenchCenterBody } from "./WorkbenchCenterBody";
import { WorkbenchModals } from "./WorkbenchModals";

interface Props {
  clientRef: React.RefObject<NanoTaskWSClient | null>;
  appearance: AppearanceConfig;
  isSupervised: boolean;
  onUpdateAppearance: (next: AppearanceConfig | ((prev: AppearanceConfig) => AppearanceConfig)) => void;
  onToggleTheme: () => void;
}

export function WorkbenchLayout({ clientRef, appearance, isSupervised, onUpdateAppearance, onToggleTheme }: Props) {
  const snapshot = useAppStore((s) => s.snapshot);
  const snapshotEpoch = useAppStore((s) => s.snapshotEpoch);
  const runDetails = useAppStore((s) => s.runDetails);
  const selectedRunId = useAppStore((s) => s.selectedRunId);
  const activeRunId = selectedRunId || snapshot.active_run_id;
  const activePanel = useAppStore((s) => s.activePanel);
  const selectedFilePath = useAppStore((s) => s.selectedFilePath);
  const settingsOpen = useAppStore((s) => s.settingsOpen);
  const connectionState = useAppStore((s) => s.connectionState);
  const token = useAppStore((s) => s.token);
  const lastError = useAppStore((s) => s.lastError);

  const setActivePanel = useAppStore((s) => s.setActivePanel);
  const setSelectedFilePath = useAppStore((s) => s.setSelectedFilePath);
  const setComposerDraft = useAppStore((s) => s.setComposerDraft);
  const appendComposerDraft = useAppStore((s) => s.appendComposerDraft);
  const addComposerAttachment = useAppStore((s) => s.addComposerAttachment);
  const setSettingsOpen = useAppStore((s) => s.setSettingsOpen);
  const setActiveRunId = useAppStore((s) => s.setActiveRunId);

  const layoutMode = useWorkbenchStore((s) => s.layoutMode);
  const toggleLayoutMode = useWorkbenchStore((s) => s.toggleLayoutMode);
  const sidebarOpen = useWorkbenchStore((s) => s.sidebarOpen);
  const setSidebarOpen = useWorkbenchStore((s) => s.setSidebarOpen);
  const sidebarView = useWorkbenchStore((s) => s.sidebarView);
  const setSidebarView = useWorkbenchStore((s) => s.setSidebarView);
  const bottomDockOpen = useWorkbenchStore((s) => s.bottomDockOpen);
  const toggleBottomDock = useWorkbenchStore((s) => s.toggleBottomDock);
  const bottomDockMax = useWorkbenchStore((s) => s.bottomDockMax);
  const setBottomDockMax = useWorkbenchStore((s) => s.setBottomDockMax);
  const bottomDockHeight = useWorkbenchStore((s) => s.bottomDockHeight);
  const setBottomDockHeight = useWorkbenchStore((s) => s.setBottomDockHeight);
  const resetLeftWidth = useWorkbenchStore((s) => s.resetLeftWidth);
  const resetChatWidth = useWorkbenchStore((s) => s.resetChatWidth);
  const paletteMode = useWorkbenchStore((s) => s.paletteMode);
  const setPaletteMode = useWorkbenchStore((s) => s.setPaletteMode);
  const cursor = useWorkbenchStore((s) => s.cursor);
  const openFileTab = useWorkbenchStore((s) => s.openFileTab);

  const [isWideScreen, setIsWideScreen] = useState(() => (typeof window !== "undefined" ? window.innerWidth >= 1280 : false));
  const [mobileLeftDrawer, setMobileLeftDrawer] = useState(false);
  const [workspacePicker, setWorkspacePicker] = useState<{ hostId: string; path: string } | null>(null);
  const [workspaceRefreshNonce, setWorkspaceRefreshNonce] = useState(0);
  const [restoreTarget, setRestoreTarget] = useState<{ runId: string; snapshotId: string; prompt: string } | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [readOnlyMode, setReadOnlyMode] = useState(false);
  const [runningTerminalsCount, setRunningTerminalsCount] = useState(0);
  const [reloadingSelf, setReloadingSelf] = useState(false);

  const effectiveIdeSplit = layoutMode === "ide" && isWideScreen;
  const { paneWidths, draggingPane, draggingTerminal, setDraggingTerminal, startResize } = useWorkbenchResize(sidebarOpen, effectiveIdeSplit);

  useEffect(() => {
    const onResize = () => setIsWideScreen(window.innerWidth >= 1280);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const latestRunStatus = snapshot.active_run_id ? snapshot.runs[snapshot.active_run_id]?.status : "";
  const latestArtifactCount = snapshot.active_run_id ? runDetails[snapshot.active_run_id]?.artifacts.length ?? 0 : 0;
  useEffect(() => {
    if (latestRunStatus === "completed" || latestArtifactCount > 0) setWorkspaceRefreshNonce((n) => n + 1);
  }, [latestRunStatus, latestArtifactCount]);

  const activeThread = snapshot.threads[snapshot.active_thread_id];
  const missionRunId = activeThread?.run_ids.slice().reverse().find((id) => snapshot.runs[id]?.has_mission);
  const activeDetail = runDetails[activeRunId];
  const missionDetail = missionRunId ? runDetails[missionRunId] : undefined;
  const requestedRunIdsRef = useRef<Set<string>>(new Set());
  const lastSnapshotEpochRef = useRef<number>(snapshotEpoch);

  const requestRun = useCallback((id: string) => {
    const client = clientRef.current;
    if (!client) return false;
    client.requestRun(id);
    return true;
  }, [clientRef]);

  useEffect(() => {
    if (connectionState !== "connected" || !clientRef.current) { requestedRunIdsRef.current.clear(); return; }
    if (lastSnapshotEpochRef.current !== snapshotEpoch) { requestedRunIdsRef.current.clear(); lastSnapshotEpochRef.current = snapshotEpoch; }
    const ids = activeThread?.run_ids ?? (activeRunId ? [activeRunId] : []);
    for (const id of ids.slice(-15)) {
      if (!runDetails[id] && (snapshot.runs[id] || id === activeRunId) && !requestedRunIdsRef.current.has(id) && requestRun(id)) {
        requestedRunIdsRef.current.add(id);
      }
    }
    if (activePanel === "mission" && missionRunId && !missionDetail && !requestedRunIdsRef.current.has(missionRunId) && requestRun(missionRunId)) {
      requestedRunIdsRef.current.add(missionRunId);
    }
  }, [activeThread, activeRunId, activeDetail, activePanel, missionRunId, missionDetail, runDetails, snapshot.runs, snapshotEpoch, connectionState, requestRun, clientRef]);

  const send = useCallback(
    (type: Parameters<NanoTaskWSClient["send"]>[0]["type"], payload: Record<string, unknown>) => {
      clientRef.current?.send({ type, payload });
    },
    [clientRef]
  );

  const configureWorkspace = useCallback((hostId: string, workspace: string) => send("cmd.host.configure", { host_id: hostId, workspace }), [send]);
  const openFolderPicker = useCallback(async (hostId: string, currentPath: string) => {
    setWorkspacePicker({ hostId, path: currentPath });
  }, []);
  const activeRun = activeDetail ?? null;
  const threadList = Object.values(snapshot.threads);
  const reloadWindowNow = useCallback(async (mode: "soft" | "full" = "soft") => {
    setReloadingSelf(true);
    try {
      if (window.nanotaskDesktop?.reloadWindow) await window.nanotaskDesktop.reloadWindow(mode);
      else if (mode === "soft") await apiFetch("/api/selfdev/reload", { method: "POST", token, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: "UI Reload Window" }) });
    } finally { window.setTimeout(() => setReloadingSelf(false), 3000); }
  }, [token]);
  const reloadSelf = useCallback(async () => {
    if (activeRun?.status === "running") {
      setReloadingSelf(true);
      try { await apiFetch("/api/selfdev/reload", { method: "POST", token, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: "UI header hot-reload" }) }); }
      finally { window.setTimeout(() => setReloadingSelf(false), 3000); }
      return;
    }
    await reloadWindowNow("soft");
  }, [activeRun?.status, reloadWindowNow, token]);
  useWorkbenchShortcuts({ activeHostId: snapshot.active_host_id, hosts: snapshot.hosts, openFolderPicker, onReloadWindow: () => void reloadWindowNow("soft") });
  useWorkspaceWatcher(snapshot.active_host_id, token, connectionState === "connected", useCallback(() => setWorkspaceRefreshNonce((n) => n + 1), []));

  const openFileInViewer = useCallback(
    (path: string, host?: string, line?: number) => {
      const targetHost = host || snapshot.active_host_id;
      setSelectedFilePath(path);
      openFileTab({ hostId: targetHost, path, line });
      setActivePanel("files");
      setMobileLeftDrawer(false);
    },
    [snapshot.active_host_id, setSelectedFilePath, openFileTab, setActivePanel]
  );

  const threadRunIds = activeThread?.run_ids ?? (activeRunId ? [activeRunId] : []);
  const threadRuns = threadRunIds.flatMap((id) => (runDetails[id] ? [runDetails[id]] : []));
  const unloadedOlderIds = threadRunIds.filter((id) => id !== activeRunId && snapshot.runs[id] && !runDetails[id] && !requestedRunIdsRef.current.has(id));
  const activeHostObj = snapshot.hosts.find((h) => h.id === snapshot.active_host_id) ?? snapshot.hosts[0];
  const activeBackend = resolveActiveBackend(snapshot.settings);
  const isDarkTheme = (THEME_PRESETS[appearance.presetId]?.colorScheme ?? "dark") === "dark";

  const undoRestore = async () => {
    setUndoing(true);
    try {
      await apiFetch("/api/workspace/snapshots/undo", {
        method: "POST", token, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ snapshot_id: snapshot.last_undo_snapshot_id, host_id: snapshot.active_host_id }),
      });
      setWorkspaceRefreshNonce((n) => n + 1);
    } finally { setUndoing(false); }
  };

  const paletteCommands: PaletteCommand[] = useMemo(() => [
    { id: "file.quickOpen", category: "File", label: "Quick Open File...", shortcut: "Ctrl+P", run: () => setPaletteMode("files") },
    { id: "search.global", category: "Search", label: "Search in Workspace...", shortcut: "Ctrl+Shift+F", run: () => setSidebarView("search") },
    { id: "workspace.folder", category: "Workspace", label: "Switch Workspace Folder...", shortcut: "Ctrl+O", run: () => void openFolderPicker(snapshot.active_host_id, activeHostObj?.workspace ?? ".") },
    { id: "terminal.toggle", category: "View", label: "Toggle Bottom Terminal", shortcut: "Ctrl+`", run: toggleBottomDock },
    { id: "layout.toggle", category: "View", label: "Toggle IDE Split / Chat Focus", run: toggleLayoutMode },
    { id: "theme.toggle", category: "View", label: "Toggle Light / Dark Theme", run: onToggleTheme },
    { id: "window.reload", category: "Developer", label: "Reload Window", shortcut: "Ctrl+Shift+R", run: () => void reloadWindowNow("soft") },
    ...(window.nanotaskDesktop?.reloadWindow
      ? [{ id: "window.relaunch", category: "Developer", label: "Relaunch Desktop App", run: () => void reloadWindowNow("full") }]
      : []),
    { id: "session.new", category: "AI", label: "New AI Session", run: () => send("cmd.thread.create", { host_id: snapshot.active_host_id }) },
    { id: "settings.open", category: "Preferences", label: "Open Settings...", run: () => setSettingsOpen(true) },
  ], [setPaletteMode, setSidebarView, openFolderPicker, snapshot.active_host_id, activeHostObj?.workspace, toggleBottomDock, toggleLayoutMode, onToggleTheme, reloadWindowNow, send, setSettingsOpen]);

  const setContextWindow = (tokens: number) => send("cmd.policy.update", { context_window_tokens: tokens });
  const quickControls = (placement: "above" | "below") => (
    <QuickModelBar
      settings={snapshot.settings}
      occupancy={activeRun?.status === "running" ? activeRun.context.occupancy_pct : undefined}
      placement={placement}
      onProvider={(payload) => send("cmd.settings.update", payload)}
      onAcp={(payload) => send("cmd.settings.update", payload)}
      onTestAcp={(payload) => send("cmd.settings.test_acp", payload)}
      onRefreshQuota={() => send("cmd.acp.refresh_quota", {})}
      onWindow={setContextWindow}
    />
  );

  const handleReviewComment = (commentPrompt: string, sendNow: boolean) => {
    if (sendNow) {
      if (activeRun?.status === "running") send("cmd.run.steer", { run_id: activeRun.run_id, text: commentPrompt });
      else send("cmd.run.start", { prompt: commentPrompt, host_id: snapshot.active_host_id, thread_id: snapshot.active_thread_id || undefined });
      if (!effectiveIdeSplit) setActivePanel("timeline");
      return;
    }
    appendComposerDraft(commentPrompt);
    if (!effectiveIdeSplit) setActivePanel("timeline");
  };

  const workbenchPanel: PanelKind = effectiveIdeSplit && activePanel === "timeline" ? "changes" : activePanel;
  const visibleTabs: PanelKind[] = effectiveIdeSplit
    ? ["changes", "files", "mission", "context", "artifacts", "subagents"]
    : ["timeline", "changes", "files", "mission", "context", "artifacts", "subagents"];
  const runningSubagentsCount = Object.values(snapshot.runs).filter((r) => r.parent_run_id !== null && r.status === "running").length;
  const activeMission = missionDetail?.mission ?? activeRun?.mission ?? null;
  const missionBadge = activeMission && activeMission.phases.length > 0 ? `${activeMission.phases.filter((p) => p.status === "completed").length}/${activeMission.phases.length}` : "";

  const renderChatColumn = () => (
    <ChatDockPane
      runs={threadRuns}
      activeRun={activeRun}
      loadingRun={Boolean(activeRunId && snapshot.runs[activeRunId] && !activeRun && threadRuns.length === 0)}
      onLoadEarlier={unloadedOlderIds.length > 0 && connectionState === "connected" ? () => { for (const id of unloadedOlderIds) { requestedRunIdsRef.current.add(id); requestRun(id); } } : undefined}
      modelName={activeBackend.displayLabel}
      quickControls={quickControls("above")}
      activeHostId={snapshot.active_host_id}
      activeThreadId={snapshot.active_thread_id}
      selectedFilePath={selectedFilePath}
      token={token}
      readOnlyMode={readOnlyMode}
      onToggleReadOnly={() => setReadOnlyMode((v) => !v)}
      send={send}
      onOpenFile={openFileInViewer}
      onOpenMission={() => setActivePanel("mission")}
      onRequestRestore={(runId, snapshotId, prompt) => setRestoreTarget({ runId, snapshotId, prompt })}
    />
  );

  const renderSidebar = () => (
    <LeftSidebar
      sidebarView={sidebarView} connectionState={connectionState} hosts={snapshot.hosts}
      activeHostId={snapshot.active_host_id} activeWorkspace={activeHostObj?.workspace ?? "."}
      threads={threadList} activeThreadId={snapshot.active_thread_id} runs={snapshot.runs}
      selectedFilePath={selectedFilePath} token={token} refreshNonce={workspaceRefreshNonce}
      backendDisplayLabel={activeBackend.displayLabel} backendSubtitle={activeBackend.subtitle}
      backendHealthy={activeBackend.healthy}
      onChangeView={(view) => { setSidebarView(view); if (view === "git") setActivePanel("changes"); if (view === "subagents") setActivePanel("subagents"); }}
      onCloseMobile={() => setMobileLeftDrawer(false)}
      onSwitchFolder={() => void openFolderPicker(snapshot.active_host_id, activeHostObj?.workspace ?? "")}
      onSelectFile={(p, line) => openFileInViewer(p, undefined, line)}
      onAttachEntry={(entry) => addComposerAttachment({ kind: entry.is_dir ? "folder" : "file", label: entry.is_dir ? `${entry.name}/` : entry.name, path: entry.path })}
      onSelectHost={(hostId) => { send("cmd.host.switch", { host_id: hostId }); setWorkspaceRefreshNonce((n) => n + 1); }}
      onTestHost={(hostId) => send("cmd.host.test", { host_id: hostId })}
      onBrowseWorkspace={(hostId, path) => setWorkspacePicker({ hostId, path })}
      onConfigureWorkspace={configureWorkspace}
      onUpsertSSHHost={(payload) => { send("cmd.host.upsert", payload as unknown as Record<string, unknown>); setWorkspaceRefreshNonce((n) => n + 1); }}
      onDeleteHost={(hostId) => { send("cmd.host.delete", { host_id: hostId }); setWorkspaceRefreshNonce((n) => n + 1); }}
      onCreateThread={() => { send("cmd.thread.create", { host_id: snapshot.active_host_id }); setMobileLeftDrawer(false); }}
      onSelectThread={(threadId) => { send("cmd.thread.select", { thread_id: threadId }); setMobileLeftDrawer(false); }}
      onRenameThread={(threadId, title) => send("cmd.thread.rename", { thread_id: threadId, title })}
      onDeleteThread={(threadId) => send("cmd.thread.delete", { thread_id: threadId })}
      onOpenSettings={() => { setSettingsOpen(true); setMobileLeftDrawer(false); }}
      onRefreshWorkspace={() => setWorkspaceRefreshNonce((n) => n + 1)}
    />
  );

  const currentCenterPanel = effectiveIdeSplit ? workbenchPanel : activePanel;

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-canvas text-ink">
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <ActivityBar
          activeView={sidebarView} sidebarOpen={sidebarOpen} runningSubagentsCount={runningSubagentsCount}
          onSelectView={(view) => {
            if (sidebarOpen && sidebarView === view) setSidebarOpen(false);
            else { setSidebarView(view); if (view === "git") setActivePanel("changes"); if (view === "subagents") setActivePanel("subagents"); }
          }}
          onOpenSettings={() => setSettingsOpen(true)}
        />

        {sidebarOpen && (
          <>
            <aside className="hidden shrink-0 border-r border-line md:block" style={{ width: `${paneWidths.left}px`, maxWidth: "40vw" }}>{renderSidebar()}</aside>
            <div
              role="separator" aria-orientation="vertical" aria-label={t("Resize left sidebar")}
              title={t("Drag to resize sidebar (double-click to reset)")}
              onPointerDown={(e) => startResize("left", e)} onDoubleClick={resetLeftWidth}
              className={`hidden w-1.5 shrink-0 cursor-col-resize transition-colors md:block ${draggingPane === "left" ? "bg-accent" : "bg-transparent hover:bg-accent/50"}`}
            />
          </>
        )}

        {mobileLeftDrawer && (
          <div className="fixed inset-0 z-40 flex md:hidden">
            <div className="w-76 max-w-[85vw] border-r border-line shadow-2xl">{renderSidebar()}</div>
            <div onClick={() => setMobileLeftDrawer(false)} className="flex-1 bg-black/60 backdrop-blur-xs" />
          </div>
        )}

        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <TitleBar
            sidebarOpen={sidebarOpen} activeHostId={snapshot.active_host_id} hostsCount={snapshot.hosts.length}
            visibleTabs={visibleTabs} currentTab={currentCenterPanel} missionBadge={missionBadge}
            runningSubagentsCount={runningSubagentsCount} bottomTerminalOpen={bottomDockOpen}
            runningTerminalsCount={runningTerminalsCount} layoutMode={layoutMode}
            gatewayRunning={snapshot.settings.gateway.running} gatewayPort={snapshot.settings.gateway.port}
            gatewayPrimaryUrl={snapshot.settings.gateway.lan_urls[0] || ""}
            selfDevEnabled={snapshot.settings.policy.self_dev_enabled} isSupervised={isSupervised}
            reloadingSelf={reloadingSelf} isDarkTheme={isDarkTheme} quickControls={quickControls("below")}
            onOpenMobileDrawer={() => setMobileLeftDrawer(true)} onToggleSidebar={() => setSidebarOpen(!sidebarOpen)}
            onFocusDevices={() => { setSidebarOpen(true); setSidebarView("sessions"); }} onSelectPanel={setActivePanel}
            onToggleTerminal={toggleBottomDock} onToggleLayoutMode={toggleLayoutMode}
            onOpenPalette={() => setPaletteMode("commands")} onOpenSettings={() => setSettingsOpen(true)}
            onReloadSelf={() => void reloadSelf()} onToggleTheme={onToggleTheme}
          />

          {connectionState !== "connected" && connectionState !== "fixture" && (
            <div className="border-b border-warn/40 bg-warn/15 px-4 py-1.5 text-xs font-medium text-warn">
              {t("Server connection is {state} — reconnecting automatically…", { state: t(connectionState) })}
            </div>
          )}
          {lastError && <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">{lastError}</div>}

          {snapshot.last_undo_snapshot_id && (
            <div className="flex items-center justify-between gap-2 border-b border-accent/35 bg-accent-soft px-4 py-2 text-xs text-ink">
              <span className="flex items-center gap-2 truncate"><RotateCcw className="h-3.5 w-3.5 shrink-0 text-accent" /><span className="truncate">{snapshot.last_undo_label || t("Workspace restored")}</span></span>
              <button type="button" disabled={undoing} onClick={() => void undoRestore()} className="shrink-0 rounded-md bg-accent px-2.5 py-1 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50">
                {undoing ? t("Undoing...") : t("Undo Restore")}
              </button>
            </div>
          )}

          <div className="flex min-h-0 flex-1 overflow-hidden">
            <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
              <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
                <ErrorBoundary key={currentCenterPanel} label="Workbench panel">
                  <WorkbenchCenterBody
                    panel={currentCenterPanel} snapshot={snapshot} runDetails={runDetails} activeRunId={activeRunId}
                    activeRun={activeRun} threadRuns={threadRuns} missionDetail={missionDetail}
                    token={token} connectionState={connectionState}
                    effectiveIdeSplit={effectiveIdeSplit} layoutMode={layoutMode} workspaceRefreshNonce={workspaceRefreshNonce}
                    activeWorkspace={activeHostObj?.workspace ?? ""} renderChatColumn={renderChatColumn}
                    requestRun={requestRun} send={send} setActivePanel={setActivePanel} setActiveRunId={setActiveRunId}
                    addComposerAttachment={addComposerAttachment} onRefreshWorkspace={() => setWorkspaceRefreshNonce((n) => n + 1)}
                    onOpenFile={openFileInViewer} onReviewComment={handleReviewComment} onSetContextWindow={setContextWindow}
                    onRunningTerminalsChange={setRunningTerminalsCount}
                  />
                </ErrorBoundary>
              </main>

              {bottomDockOpen && currentCenterPanel !== "terminal" && (
                <>
                  <div
                    role="separator" aria-orientation="horizontal" aria-label={t("Resize bottom terminal")}
                    title={t("Drag up/down to resize terminal (double-click to reset)")}
                    onPointerDown={(e) => { e.preventDefault(); setBottomDockMax(false); setDraggingTerminal(true); }}
                    onDoubleClick={() => { setBottomDockMax(false); setBottomDockHeight(260); }}
                    className={`group flex h-2 shrink-0 cursor-row-resize items-center justify-center border-t border-line transition-colors ${draggingTerminal ? "bg-accent/25" : "bg-sidebar hover:bg-accent/15"}`}
                  >
                    <span className={`h-0.5 w-10 rounded-full transition-colors ${draggingTerminal ? "bg-accent" : "bg-line-strong group-hover:bg-accent"}`} />
                  </div>
                  <div style={{ height: bottomDockMax ? "65%" : `${bottomDockHeight}px` }} className="shrink-0 overflow-hidden">
                    <TerminalPanel
                      hostId={snapshot.active_host_id} hosts={snapshot.hosts} token={token} isDrawer maximized={bottomDockMax}
                      onToggleMaximize={() => setBottomDockMax(!bottomDockMax)} onCloseDrawer={toggleBottomDock}
                      onAttachOutput={(label, content) => addComposerAttachment({ kind: "pasted", label, content })}
                      onRunningCountChange={setRunningTerminalsCount}
                      onOpenFile={openFileInViewer}
                    />
                  </div>
                </>
              )}
            </div>

            {effectiveIdeSplit && (
              <>
                <div
                  role="separator" aria-orientation="vertical" aria-label={t("Resize AI chat panel")}
                  title={t("Drag to resize AI chat width (double-click to reset)")}
                  onPointerDown={(e) => startResize("chat", e)} onDoubleClick={resetChatWidth}
                  className={`w-1.5 shrink-0 cursor-col-resize border-l border-line transition-colors ${draggingPane === "chat" ? "bg-accent" : "bg-transparent hover:bg-accent/50"}`}
                />
                <section className="flex min-h-0 shrink-0 flex-col overflow-hidden" style={{ width: `${paneWidths.chat}px`, maxWidth: "68vw" }}>
                  <AgentDock
                    threads={threadList}
                    activeThreadId={snapshot.active_thread_id}
                    contextOccupancyPct={activeRun?.context.occupancy_pct}
                    contextCacheHitPct={activeRun?.context.cache_hit_pct}
                    onCreateThread={() => send("cmd.thread.create", { host_id: snapshot.active_host_id })}
                  >
                    <ErrorBoundary key={snapshot.active_thread_id} label="Timeline">{renderChatColumn()}</ErrorBoundary>
                  </AgentDock>
                </section>
              </>
            )}
          </div>
        </div>
      </div>

      <StatusBar
        hostId={snapshot.active_host_id} workspace={activeHostObj?.workspace ?? "."} connectionState={connectionState}
        backendLabel={activeBackend.displayLabel} backendHealthy={activeBackend.healthy}
        occupancyPct={activeRun?.context.occupancy_pct} cacheHitPct={activeRun?.context.cache_hit_pct}
        runningTerminals={runningTerminalsCount} runningSubagents={runningSubagentsCount} cursor={cursor}
        isSupervised={isSupervised} selfDevEnabled={snapshot.settings.policy.self_dev_enabled}
        reloadingSelf={reloadingSelf} onReloadSelf={() => void reloadSelf()} onOpenSettings={() => setSettingsOpen(true)}
        onToggleTerminal={toggleBottomDock} onSwitchHostSidebar={() => setSidebarView("sessions")}
      />

      <WorkbenchModals
        paletteMode={paletteMode} paletteCommands={paletteCommands} workspacePicker={workspacePicker}
        restoreTarget={restoreTarget} settingsOpen={settingsOpen} settings={snapshot.settings}
        activeHostId={snapshot.active_host_id} token={token} isSupervised={isSupervised}
        appearance={appearance} send={send} onClosePalette={() => setPaletteMode(null)}
        onOpenFile={(p) => openFileInViewer(p)} onCloseWorkspacePicker={() => setWorkspacePicker(null)}
        onConfirmWorkspace={(hid, path) => { configureWorkspace(hid, path); setWorkspacePicker(null); }}
        onUpdateAppearance={onUpdateAppearance} onCloseSettings={() => setSettingsOpen(false)}
        onCloseRestore={() => setRestoreTarget(null)}
        onRestored={(refill) => { if (refill) setComposerDraft(refill); setWorkspaceRefreshNonce((n) => n + 1); }}
      />
    </div>
  );
}

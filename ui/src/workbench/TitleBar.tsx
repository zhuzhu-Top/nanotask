import type { ReactNode } from "react";
import {
  Columns3,
  Command,
  Menu,
  MessageSquare,
  Minus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RotateCcw,
  Square,
  Sun,
  Terminal as TerminalIcon,
  X,
} from "lucide-react";
import { t } from "../i18n";
import type { PanelKind } from "../store/useAppStore";

interface Props {
  sidebarOpen: boolean;
  activeHostId: string;
  hostsCount: number;
  visibleTabs: PanelKind[];
  currentTab: PanelKind;
  missionBadge: string;
  runningSubagentsCount: number;
  bottomTerminalOpen: boolean;
  runningTerminalsCount: number;
  layoutMode: "ide" | "chat";
  gatewayRunning: boolean;
  gatewayPort: number;
  gatewayPrimaryUrl: string;
  selfDevEnabled: boolean;
  isSupervised: boolean;
  reloadingSelf: boolean;
  isDarkTheme: boolean;
  quickControls: ReactNode;
  onOpenMobileDrawer: () => void;
  onToggleSidebar: () => void;
  onFocusDevices: () => void;
  onSelectPanel: (tab: PanelKind) => void;
  onToggleTerminal: () => void;
  onToggleLayoutMode: () => void;
  onOpenPalette: () => void;
  onOpenSettings: () => void;
  onReloadSelf: () => void;
  onToggleTheme: () => void;
}

export function TitleBar({
  sidebarOpen,
  activeHostId,
  hostsCount,
  visibleTabs,
  currentTab,
  missionBadge,
  runningSubagentsCount,
  bottomTerminalOpen,
  runningTerminalsCount,
  layoutMode,
  gatewayRunning,
  gatewayPort,
  gatewayPrimaryUrl,
  selfDevEnabled,
  isSupervised,
  reloadingSelf,
  isDarkTheme,
  quickControls,
  onOpenMobileDrawer,
  onToggleSidebar,
  onFocusDevices,
  onSelectPanel,
  onToggleTerminal,
  onToggleLayoutMode,
  onOpenPalette,
  onOpenSettings,
  onReloadSelf,
  onToggleTheme,
}: Props) {
  const desktopWin = typeof window !== "undefined" ? window.nanotaskDesktop?.windowControls : undefined;

  return (
    <header
      style={desktopWin ? ({ WebkitAppRegion: "drag" } as React.CSSProperties) : undefined}
      className="flex shrink-0 flex-wrap items-center justify-between gap-1.5 border-b border-line bg-canvas px-2.5 py-1.5 xl:flex-nowrap"
    >
      <div
        style={desktopWin ? ({ WebkitAppRegion: "no-drag" } as React.CSSProperties) : undefined}
        className="flex min-w-0 items-center gap-2"
      >
        <button
          type="button"
          title={t("Open sidebar")}
          onClick={onOpenMobileDrawer}
          className="rounded-lg p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink md:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>
        <button
          type="button"
          title={sidebarOpen ? t("Collapse sidebar") : t("Expand sidebar")}
          onClick={onToggleSidebar}
          className="hidden rounded-lg p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink md:inline-flex"
        >
          {sidebarOpen ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
        </button>
        <button
          type="button"
          title={t("Browse workspace & manage devices (AI can reach all devices in any session)")}
          onClick={onFocusDevices}
          className="truncate rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {activeHostId}
          {hostsCount > 1 ? ` · ${t("{n} devices", { n: hostsCount })}` : ""}
        </button>
        <span className="hidden text-ink-muted sm:inline">·</span>
        {quickControls}
      </div>

      <div
        style={desktopWin ? ({ WebkitAppRegion: "no-drag" } as React.CSSProperties) : undefined}
        className="flex flex-wrap items-center gap-1 xl:flex-nowrap"
      >
        {visibleTabs.map((tab) => {
          const isSelected = currentTab === tab;
          return (
            <button
              key={tab}
              type="button"
              onClick={() => onSelectPanel(tab)}
              className={`inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium capitalize transition ${
                isSelected ? "bg-accent text-accent-ink" : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {t(tab)}
              {tab === "mission" && missionBadge && (
                <span
                  className={`inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1.5 font-mono text-[10px] ${
                    isSelected ? "bg-accent-ink/20 text-accent-ink" : "bg-accent-soft text-accent"
                  }`}
                >
                  {missionBadge}
                </span>
              )}
              {tab === "subagents" && runningSubagentsCount > 0 && (
                <span
                  className={`inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1 font-mono text-[10px] ${
                    isSelected ? "bg-accent-ink/20 text-accent-ink" : "bg-ok/20 text-ok"
                  }`}
                >
                  {runningSubagentsCount}
                </span>
              )}
            </button>
          );
        })}

        <button
          type="button"
          title={t("Command Palette (Ctrl+Shift+P)")}
          onClick={onOpenPalette}
          className="hidden items-center gap-1 rounded-lg border border-line px-2 py-1 text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink lg:inline-flex"
        >
          <Command className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          title={t("Toggle bottom docked Terminal (Ctrl+`)")}
          onClick={onToggleTerminal}
          className={`ml-1 inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
            bottomTerminalOpen
              ? "border-accent bg-accent-soft text-accent"
              : "border-line text-ink-secondary hover:bg-surface-hover hover:text-ink"
          }`}
        >
          <TerminalIcon className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">{t("Terminal")}</span>
          {runningTerminalsCount > 0 && (
            <span className="ml-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-ok/20 px-1 font-mono text-[10px] text-ok">
              {runningTerminalsCount}
            </span>
          )}
        </button>

        <button
          type="button"
          title={layoutMode === "ide" ? t("Switch to Chat Focus mode") : t("Switch to IDE Split mode")}
          onClick={onToggleLayoutMode}
          className="ml-1 hidden items-center gap-1 rounded-lg border border-line px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink xl:inline-flex"
        >
          {layoutMode === "ide" ? (
            <>
              <MessageSquare className="h-3.5 w-3.5" /> {t("Chat Focus")}
            </>
          ) : (
            <>
              <Columns3 className="h-3.5 w-3.5" /> {t("IDE Split")}
            </>
          )}
        </button>

        {gatewayRunning && (
          <button
            type="button"
            onClick={onOpenSettings}
            title={`内网模型共享运行中: ${gatewayPrimaryUrl || `:${gatewayPort}`}`}
            className="hidden items-center rounded-md border border-ok/40 bg-ok/10 px-2 py-1 font-mono text-[11px] font-medium text-ok hover:bg-ok/20 sm:inline-flex"
          >
            共享 :{gatewayPort}
          </button>
        )}

        {isSupervised && selfDevEnabled && (
          <button
            type="button"
            disabled={reloadingSelf}
            title={t("Hot-reload NanoTask via watchdog supervisor (auto-rolls back on boot failure)")}
            onClick={onReloadSelf}
            className="inline-flex items-center gap-1 rounded-lg border border-ok/40 bg-ok/10 px-2.5 py-1 text-xs font-medium text-ok hover:bg-ok/20 disabled:opacity-50"
          >
            <RotateCcw className={`h-3.5 w-3.5 ${reloadingSelf ? "animate-spin" : ""}`} />
            <span className="hidden sm:inline">{reloadingSelf ? t("Reloading…") : t("Reload")}</span>
          </button>
        )}

        <button
          type="button"
          title={isDarkTheme ? t("Switch to Light Theme") : t("Switch to Dark Theme")}
          onClick={onToggleTheme}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {isDarkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>

        {desktopWin && (
          <div className="ml-1 flex items-center gap-0.5 border-l border-line pl-1.5">
            <button
              type="button"
              aria-label="Minimize window"
              onClick={() => void desktopWin("minimize")}
              className="rounded p-1.5 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Maximize window"
              onClick={() => void desktopWin("maximize")}
              className="rounded p-1.5 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              <Square className="h-3 w-3" />
            </button>
            <button
              type="button"
              aria-label="Close window"
              onClick={() => void desktopWin("close")}
              className="rounded p-1.5 text-ink-muted hover:bg-bad/20 hover:text-bad"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>
    </header>
  );
}

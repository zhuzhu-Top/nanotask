import type { ReactNode } from "react";
import {
  Command,
  Minus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Sparkles,
  Square,
  Sun,
  Terminal as TerminalIcon,
  X,
} from "lucide-react";
import { t } from "../i18n";
import type { PanelKind } from "../store/useAppStore";

interface Props {
  sidebarOpen: boolean;
  chatDockOpen: boolean;
  activeHostId: string;
  hostsCount: number;
  visibleTabs: PanelKind[];
  currentTab: PanelKind;
  missionBadge: string;
  runningSubagentsCount: number;
  bottomTerminalOpen: boolean;
  runningTerminalsCount: number;
  isDarkTheme: boolean;
  quickControls: ReactNode;
  onToggleSidebar: () => void;
  onToggleChatDock: () => void;
  onFocusDevices: () => void;
  onSelectPanel: (tab: PanelKind) => void;
  onToggleTerminal: () => void;
  onOpenPalette: () => void;
  onToggleTheme: () => void;
}

export function TitleBar({
  sidebarOpen,
  chatDockOpen,
  activeHostId,
  hostsCount,
  visibleTabs,
  currentTab,
  missionBadge,
  runningSubagentsCount,
  bottomTerminalOpen,
  runningTerminalsCount,
  isDarkTheme,
  quickControls,
  onToggleSidebar,
  onToggleChatDock,
  onFocusDevices,
  onSelectPanel,
  onToggleTerminal,
  onOpenPalette,
  onToggleTheme,
}: Props) {
  const desktopWin = typeof window !== "undefined" ? window.nanotaskDesktop?.windowControls : undefined;
  const noDrag = desktopWin ? ({ WebkitAppRegion: "no-drag" } as React.CSSProperties) : undefined;

  return (
    <header
      style={desktopWin ? ({ WebkitAppRegion: "drag" } as React.CSSProperties) : undefined}
      className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-line bg-sidebar px-2 select-none"
    >
      {/* Left: Brand + Sidebar toggle + Device + Compact QuickModelBar */}
      <div style={noDrag} className="flex min-w-0 shrink items-center gap-1.5">
        <span className="hidden items-center gap-1.5 pl-1 pr-0.5 text-xs font-semibold tracking-tight text-ink xl:inline-flex">
          <Sparkles className="h-3.5 w-3.5 shrink-0 text-accent" />
          <span>NanoTask</span>
        </span>
        <button
          type="button"
          title={sidebarOpen ? t("Collapse sidebar (Ctrl+B)") : t("Expand sidebar (Ctrl+B)")}
          onClick={onToggleSidebar}
          className="rounded-md p-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {sidebarOpen ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
        </button>
        <button
          type="button"
          title={t("Browse workspace & manage devices (AI can reach all devices in any session)")}
          onClick={onFocusDevices}
          className="max-w-36 truncate rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-[11px] text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {activeHostId}
          {hostsCount > 1 ? ` · ${hostsCount}` : ""}
        </button>
        <div className="min-w-0 shrink">{quickControls}</div>
      </div>

      {/* Center: Scrollable workbench tabs (never pushes right controls off-screen) */}
      <nav
        style={noDrag}
        aria-label={t("Workbench views")}
        className="no-scrollbar flex min-w-0 flex-1 items-center justify-center gap-0.5 overflow-x-auto px-1"
      >
        {visibleTabs.map((tab) => {
          const isSelected = currentTab === tab;
          return (
            <button
              key={tab}
              type="button"
              onClick={() => onSelectPanel(tab)}
              className={`inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs font-medium capitalize transition ${
                isSelected ? "bg-accent text-accent-ink" : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {t(tab)}
              {tab === "mission" && missionBadge && (
                <span
                  className={`inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1 font-mono text-[10px] ${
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
      </nav>

      {/* Right: Pinned desktop utility buttons + Electron window controls (never clipped) */}
      <div style={noDrag} className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          title={t("Command Palette (Ctrl+Shift+P)")}
          onClick={onOpenPalette}
          className="rounded-md border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <Command className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          title={t("Toggle bottom docked Terminal (Ctrl+`)")}
          onClick={onToggleTerminal}
          className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition ${
            bottomTerminalOpen
              ? "border-accent bg-accent-soft text-accent"
              : "border-line text-ink-secondary hover:bg-surface-hover hover:text-ink"
          }`}
        >
          <TerminalIcon className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">{t("Terminal")}</span>
          {runningTerminalsCount > 0 && (
            <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-ok/20 px-1 font-mono text-[10px] text-ok">
              {runningTerminalsCount}
            </span>
          )}
        </button>

        <button
          type="button"
          title={chatDockOpen ? t("Hide AI Chat Panel (Ctrl+Alt+B)") : t("Show AI Chat Panel (Ctrl+Alt+B)")}
          onClick={onToggleChatDock}
          className={`rounded-md border p-1.5 transition ${
            chatDockOpen
              ? "border-accent/60 bg-accent-soft text-accent"
              : "border-line text-ink-secondary hover:bg-surface-hover hover:text-ink"
          }`}
        >
          {chatDockOpen ? <PanelRightClose className="h-3.5 w-3.5" /> : <PanelRightOpen className="h-3.5 w-3.5" />}
        </button>

        <button
          type="button"
          title={isDarkTheme ? t("Switch to Light Theme") : t("Switch to Dark Theme")}
          onClick={onToggleTheme}
          className="rounded-md border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {isDarkTheme ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
        </button>

        {desktopWin && (
          <div className="ml-0.5 flex items-center gap-0.5 border-l border-line pl-1">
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
              <Square className="h-3.5 w-3.5" />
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

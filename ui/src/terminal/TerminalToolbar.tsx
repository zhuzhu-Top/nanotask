import {
  Columns2,
  Eraser,
  Maximize2,
  Minimize2,
  PanelRight,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import type { HostView } from "../generated/protocol";
import { t as tr } from "../i18n";
import { Select } from "../shared/Select";
import type { TerminalEntryView } from "../shared/workspaceTypes";

interface Props {
  activeEntry: TerminalEntryView | null;
  wsConnected: boolean;
  spawnHostId: string;
  hosts: HostView[];
  creating: boolean;
  isDrawer: boolean;
  maximized: boolean;
  splitOpen: boolean;
  searchOpen: boolean;
  railOpen: boolean;
  canAttachOutput: boolean;
  onSelectDevice: (hostId: string) => void;
  onCreateNew: (hostId: string) => void;
  onToggleSplit: () => void;
  onToggleSearch: () => void;
  onToggleRail: () => void;
  onAttachOutput: () => void;
  onClearViewport: () => void;
  onRefresh: () => void;
  onKillOrDelete: (terminalId: string) => void;
  onToggleMaximize?: () => void;
  onCloseDrawer?: () => void;
}

export function TerminalToolbar({
  activeEntry,
  wsConnected,
  spawnHostId,
  hosts,
  creating,
  isDrawer,
  maximized,
  splitOpen,
  searchOpen,
  railOpen,
  canAttachOutput,
  onSelectDevice,
  onCreateNew,
  onToggleSplit,
  onToggleSearch,
  onToggleRail,
  onAttachOutput,
  onClearViewport,
  onRefresh,
  onKillOrDelete,
  onToggleMaximize,
  onCloseDrawer,
}: Props) {
  return (
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-sidebar px-3 py-1.5 text-xs">
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="flex items-center gap-1.5 border-b-2 border-accent pb-0.5 font-semibold text-ink">
          <Terminal className="h-3.5 w-3.5 text-accent" />
          {tr("Terminal")}
        </span>
        {activeEntry && (
          <span className="hidden truncate font-mono text-[11px] text-ink-secondary sm:inline">
            {activeEntry.kind === "pty" ? `${activeEntry.shell} · ${activeEntry.host_id}` : activeEntry.command}
          </span>
        )}
        {activeEntry && (
          <span
            className={`h-2 w-2 shrink-0 rounded-full ${
              activeEntry.status === "running"
                ? wsConnected ? "bg-ok" : "bg-warn"
                : activeEntry.exit_code === 0 ? "bg-ink-muted" : "bg-bad"
            }`}
            title={tr("Status: {status}", { status: tr(activeEntry.status) })}
          />
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1">
        <div className="flex items-center rounded-lg border border-line bg-surface">
          <Select
            ariaLabel={tr("Target device for new terminal")}
            value={spawnHostId}
            options={hosts.map((h) => ({
              value: h.id,
              label: h.mode === "local" ? "local (shell)" : h.id,
            }))}
            onChange={onSelectDevice}
            buttonClassName="flex max-w-36 items-center justify-between gap-1 bg-transparent py-1 pl-2 pr-1 font-mono text-[11px] text-ink focus:outline-none"
          />
          <button
            type="button"
            disabled={creating}
            onClick={() => onCreateNew(spawnHostId)}
            title={tr("Open interactive terminal on {host}", { host: spawnHostId })}
            className="inline-flex items-center gap-1 border-l border-line px-2 py-1 font-medium text-ink hover:bg-surface-hover disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5 text-accent" />
            <span className="hidden @xl/term:inline">{tr("New")}</span>
          </button>
        </div>

        <button
          type="button"
          onClick={onToggleRail}
          aria-pressed={railOpen}
          title={railOpen ? tr("Hide terminal sessions list") : tr("Show terminal sessions list")}
          className={`rounded-md p-1 ${railOpen ? "bg-accent-soft text-accent" : "text-ink-muted hover:bg-surface-hover hover:text-ink"}`}
        >
          <PanelRight className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          onClick={onToggleSplit}
          aria-pressed={splitOpen}
          title={splitOpen ? tr("Close split terminal pane") : tr("Split terminal pane")}
          className={`rounded-md p-1 ${splitOpen ? "bg-accent-soft text-accent" : "text-ink-muted hover:bg-surface-hover hover:text-ink"}`}
        >
          <Columns2 className="h-3.5 w-3.5" />
        </button>

        <button
          type="button"
          onClick={onToggleSearch}
          aria-pressed={searchOpen}
          title={tr("Find in terminal (Ctrl+F)")}
          className={`rounded-md p-1 ${searchOpen ? "bg-accent-soft text-accent" : "text-ink-muted hover:bg-surface-hover hover:text-ink"}`}
        >
          <Search className="h-3.5 w-3.5" />
        </button>

        {activeEntry && canAttachOutput && (
          <button type="button" onClick={onAttachOutput} title={tr("Attach visible terminal output to AI Chat")} className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink">
            <Paperclip className="h-3.5 w-3.5" />
          </button>
        )}
        <button type="button" onClick={onClearViewport} title={tr("Clear viewport")} className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink">
          <Eraser className="h-3.5 w-3.5" />
        </button>
        <button type="button" onClick={onRefresh} title={tr("Refresh sessions")} className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink">
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
        {activeEntry && (
          <button
            type="button"
            onClick={() => onKillOrDelete(activeEntry.terminal_id)}
            title={activeEntry.kind === "pty" ? tr("Kill & close terminal") : activeEntry.status === "running" ? tr("Stop running task") : tr("Dismiss finished task")}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        )}
        {isDrawer && onToggleMaximize && (
          <button type="button" onClick={onToggleMaximize} title={maximized ? tr("Restore panel height") : tr("Maximize terminal")} className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink">
            {maximized ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
        )}
        {isDrawer && onCloseDrawer && (
          <button type="button" onClick={onCloseDrawer} title={tr("Hide terminal (Ctrl+`)")} className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink">
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

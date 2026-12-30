import { GitBranch, RotateCcw, Server, Terminal as TerminalIcon, Wifi, WifiOff } from "lucide-react";
import { t } from "../i18n";
import type { CursorPosition } from "../store/useWorkbenchStore";

interface Props {
  hostId: string;
  workspace: string;
  connectionState: string;
  backendLabel: string;
  backendHealthy: boolean;
  occupancyPct?: number;
  cacheHitPct?: number;
  runningTerminals: number;
  runningSubagents: number;
  cursor: CursorPosition | null;
  isSupervised: boolean;
  selfDevEnabled: boolean;
  reloadingSelf: boolean;
  onReloadSelf: () => void;
  onOpenSettings: () => void;
  onToggleTerminal: () => void;
  onSwitchHostSidebar: () => void;
}

export function StatusBar({
  hostId,
  workspace,
  connectionState,
  backendLabel,
  backendHealthy,
  occupancyPct,
  cacheHitPct,
  runningTerminals,
  runningSubagents,
  cursor,
  isSupervised,
  selfDevEnabled,
  reloadingSelf,
  onReloadSelf,
  onOpenSettings,
  onToggleTerminal,
  onSwitchHostSidebar,
}: Props) {
  const connected = connectionState === "connected" || connectionState === "fixture";

  return (
    <footer className="flex h-6 shrink-0 items-center justify-between border-t border-line bg-sidebar px-2.5 font-mono text-[11px] text-ink-muted select-none">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onSwitchHostSidebar}
          title={workspace}
          className="flex items-center gap-1 rounded px-1.5 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {connected ? <Wifi className="h-3 w-3 text-ok" /> : <WifiOff className="h-3 w-3 text-warn" />}
          <Server className="h-3 w-3 text-accent" />
          <span className="max-w-36 truncate">{hostId}</span>
        </button>

        <span className="hidden items-center gap-1 truncate sm:inline-flex">
          <GitBranch className="h-3 w-3" />
          <span className="max-w-52 truncate">{workspace}</span>
        </span>

        {runningSubagents > 0 && (
          <span className="rounded bg-ok/15 px-1.5 py-0.2 text-ok">
            {runningSubagents} subagents
          </span>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-3">
        {cursor && (
          <span className="hidden text-ink-secondary sm:inline">
            Ln {cursor.line}, Col {cursor.column}
            {cursor.language ? ` · ${cursor.language}` : ""}
          </span>
        )}

        {occupancyPct !== undefined && (
          <span className="hidden text-ink-secondary md:inline">
            Ctx {occupancyPct.toFixed(0)}%
            {cacheHitPct !== undefined ? ` · Cache ${cacheHitPct.toFixed(0)}%` : ""}
          </span>
        )}

        <button
          type="button"
          onClick={onToggleTerminal}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-surface-hover hover:text-ink"
        >
          <TerminalIcon className="h-3 w-3" />
          <span>{runningTerminals} PTY</span>
        </button>

        {isSupervised && selfDevEnabled && (
          <button
            type="button"
            disabled={reloadingSelf}
            onClick={onReloadSelf}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-ok hover:bg-ok/15 disabled:opacity-50"
          >
            <RotateCcw className={`h-3 w-3 ${reloadingSelf ? "animate-spin" : ""}`} />
            <span>{reloadingSelf ? t("Reloading…") : t("Reload")}</span>
          </button>
        )}

        <button
          type="button"
          onClick={onOpenSettings}
          className="inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <span className={`h-2 w-2 rounded-full ${backendHealthy ? "bg-ok" : "bg-warn"}`} />
          <span className="max-w-44 truncate">{backendLabel}</span>
        </button>
      </div>
    </footer>
  );
}

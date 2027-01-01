import { GitBranch, Radio, RotateCcw, Server, Terminal as TerminalIcon, Wifi, WifiOff } from "lucide-react";
import { t } from "../i18n";
import type { CursorPosition } from "../store/useWorkbenchStore";

interface Props {
  hostId: string;
  workspace: string;
  connectionState: string;
  backendLabel: string;
  backendSubtitle: string;
  backendHealthy: boolean;
  gatewayRunning: boolean;
  gatewayPort: number;
  gatewayPrimaryUrl: string;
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
  backendSubtitle,
  backendHealthy,
  gatewayRunning,
  gatewayPort,
  gatewayPrimaryUrl,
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
    <footer className="flex h-6 shrink-0 items-center justify-between gap-2 overflow-hidden border-t border-line bg-sidebar px-2.5 font-mono text-[11px] text-ink-muted select-none">
      <div className="flex min-w-0 items-center gap-2.5 overflow-hidden">
        <button
          type="button"
          onClick={onSwitchHostSidebar}
          title={workspace}
          className="flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          {connected ? <Wifi className="h-3 w-3 text-ok" /> : <WifiOff className="h-3 w-3 text-warn" />}
          <Server className="h-3 w-3 text-accent" />
          <span className="max-w-32 truncate">{hostId}</span>
        </button>

        <span className="hidden min-w-0 items-center gap-1 truncate lg:inline-flex">
          <GitBranch className="h-3 w-3 shrink-0" />
          <span className="max-w-52 truncate">{workspace}</span>
        </span>

        {runningSubagents > 0 && (
          <span className="shrink-0 rounded bg-ok/15 px-1.5 text-ok">
            {runningSubagents} sub
          </span>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {cursor && (
          <span className="hidden text-ink-secondary lg:inline">
            Ln {cursor.line}, Col {cursor.column}
            {cursor.language ? ` · ${cursor.language}` : ""}
          </span>
        )}

        {occupancyPct !== undefined && (
          <span className="hidden text-ink-secondary xl:inline">
            Ctx {occupancyPct.toFixed(0)}%
            {cacheHitPct !== undefined ? ` · Cache ${cacheHitPct.toFixed(0)}%` : ""}
          </span>
        )}

        {gatewayRunning && (
          <button
            type="button"
            onClick={onOpenSettings}
            title={`内网模型共享运行中: ${gatewayPrimaryUrl || `:${gatewayPort}`}`}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-ok hover:bg-ok/15"
          >
            <Radio className="h-3 w-3" />
            <span>:{gatewayPort}</span>
          </button>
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
            title={t("Hot-reload NanoTask via watchdog supervisor (auto-rolls back on boot failure)")}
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
          title={`${backendLabel} · ${backendSubtitle}`}
          className="inline-flex max-w-80 items-center gap-1.5 rounded px-1.5 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <span className={`h-2 w-2 shrink-0 rounded-full ${backendHealthy ? "bg-ok" : "bg-warn"}`} />
          <span className="max-w-40 truncate">{backendLabel}</span>
          {backendSubtitle && (
            <span className="hidden truncate text-[10px] text-ink-muted xl:inline">· {backendSubtitle}</span>
          )}
        </button>
      </div>
    </footer>
  );
}

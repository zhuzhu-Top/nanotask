import { ChevronDown, ChevronRight, Infinity as InfinityIcon, Laptop, Server, Square, X } from "lucide-react";
import { t as tr } from "../i18n";
import type { TerminalEntryView } from "../shared/workspaceTypes";

interface Props {
  activeId: string;
  ptyEntries: TerminalEntryView[];
  runningTasks: TerminalEntryView[];
  finishedTasks: TerminalEntryView[];
  showFinished: boolean;
  onToggleFinished: () => void;
  onSelectTerminal: (entry: TerminalEntryView) => void;
  onSelectTask: (terminalId: string) => void;
  onKillOrDelete: (terminalId: string) => void;
  onClearFinished: () => void;
}

export function TerminalSessionRail({
  activeId,
  ptyEntries,
  runningTasks,
  finishedTasks,
  showFinished,
  onToggleFinished,
  onSelectTerminal,
  onSelectTask,
  onKillOrDelete,
  onClearFinished,
}: Props) {
  return (
    <div className="flex w-36 shrink-0 flex-col border-l border-line bg-sidebar @2xl/term:w-44">
      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-1.5 text-xs">
        <div>
          <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
            {tr("Shells ({n})", { n: ptyEntries.length })}
          </div>
          {ptyEntries.length === 0 ? (
            <div className="px-2 py-1 text-[11px] text-ink-muted">{tr("No open shells")}</div>
          ) : (
            <div className="space-y-0.5">
              {ptyEntries.map((item) => {
                const selected = item.terminal_id === activeId;
                const isRemote = item.host_id !== "local";
                return (
                  <div
                    key={item.terminal_id}
                    className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                      selected
                        ? "bg-surface text-ink ring-1 ring-line-strong"
                        : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => onSelectTerminal(item)}
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    >
                      {isRemote ? (
                        <Server className="h-3.5 w-3.5 shrink-0 text-ok" />
                      ) : (
                        <Laptop className="h-3.5 w-3.5 shrink-0 text-accent" />
                      )}
                      <span className="truncate font-mono text-[11px]">{item.title}</span>
                    </button>
                    <div className="ml-1 flex shrink-0 items-center gap-1">
                      <span className={`h-1.5 w-1.5 rounded-full ${item.status === "running" ? "bg-ok" : "bg-ink-muted"}`} />
                      <button
                        type="button"
                        title={tr("Close terminal")}
                        onClick={() => onKillOrDelete(item.terminal_id)}
                        className="rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div>
          <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
            {tr("Running Tasks ({n})", { n: runningTasks.length })}
          </div>
          {runningTasks.length === 0 ? (
            <div className="px-2 py-1 text-[11px] text-ink-muted">{tr("No active background jobs")}</div>
          ) : (
            <div className="space-y-0.5">
              {runningTasks.map((item) => {
                const selected = item.terminal_id === activeId;
                return (
                  <div
                    key={item.terminal_id}
                    className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                      selected
                        ? "bg-surface text-ink ring-1 ring-line-strong"
                        : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => onSelectTask(item.terminal_id)}
                      title={item.command}
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    >
                      <InfinityIcon className="h-3.5 w-3.5 shrink-0 text-ok" />
                      <span className="truncate font-mono text-[11px]">{item.title}</span>
                    </button>
                    <div className="ml-1 flex shrink-0 items-center gap-1">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ok" />
                      {item.kind === "agent_bg" && (
                        <button
                          type="button"
                          title={tr("Stop background task")}
                          onClick={() => onKillOrDelete(item.terminal_id)}
                          className="rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                        >
                          <Square className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {finishedTasks.length > 0 && (
          <div className="border-t border-line pt-1.5">
            <div className="flex items-center justify-between px-1.5 py-0.5">
              <button
                type="button"
                onClick={onToggleFinished}
                className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-ink-muted hover:text-ink"
              >
                {showFinished ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                {tr("History ({n})", { n: finishedTasks.length })}
              </button>
              <button
                type="button"
                onClick={onClearFinished}
                title={tr("Clear all finished commands")}
                className="rounded px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-surface-hover hover:text-bad"
              >
                {tr("Clear")}
              </button>
            </div>

            {showFinished && (
              <div className="mt-1 space-y-0.5">
                {finishedTasks.map((item) => {
                  const selected = item.terminal_id === activeId;
                  return (
                    <div
                      key={item.terminal_id}
                      className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                        selected
                          ? "bg-surface text-ink ring-1 ring-line-strong"
                          : "text-ink-muted hover:bg-surface-hover hover:text-ink"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => onSelectTask(item.terminal_id)}
                        title={item.command}
                        className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                      >
                        <span className={`font-mono text-[10px] ${item.exit_code === 0 ? "text-ok" : "text-bad"}`}>
                          {item.exit_code ?? "?"}
                        </span>
                        <span className="truncate font-mono text-[11px]">{item.title}</span>
                      </button>
                      <button
                        type="button"
                        title={tr("Dismiss")}
                        onClick={() => onKillOrDelete(item.terminal_id)}
                        className="ml-1 rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

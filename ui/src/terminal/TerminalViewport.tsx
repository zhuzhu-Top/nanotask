import { Clock, Folder, Sparkles, Square, Terminal, X } from "lucide-react";
import { t as tr } from "../i18n";
import type { TerminalEntryView, TerminalSuggestion } from "../shared/workspaceTypes";

interface Props {
  activeEntry: TerminalEntryView | null;
  suggestions: TerminalSuggestion[];
  containerRef: React.RefObject<HTMLDivElement | null>;
  onFocusTerminal: () => void;
  onApplySuggestion: (item: TerminalSuggestion) => void;
  onFetchCompletions: () => void;
  onKillOrDelete: (terminalId: string) => void;
}

export function TerminalViewport({
  activeEntry,
  suggestions,
  containerRef,
  onFocusTerminal,
  onApplySuggestion,
  onFetchCompletions,
  onKillOrDelete,
}: Props) {
  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-codebg">
      <div className="min-h-0 flex-1 overflow-hidden px-2 py-1">
        <div ref={containerRef} onClick={onFocusTerminal} className="h-full w-full overflow-hidden" />
      </div>
      {!activeEntry && (
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1.5 text-xs text-ink-muted">
          <Terminal className="h-5 w-5 opacity-50" />
          <span>{tr("Pick Local or any SSH device above and click + New")}</span>
        </div>
      )}
      {activeEntry && !activeEntry.read_only && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-line bg-sidebar px-2.5 py-1 text-[11px]">
          <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
            {suggestions.length > 0 ? (
              suggestions.map((item) => (
                <button
                  key={`${item.kind}-${item.label}`}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    onApplySuggestion(item);
                  }}
                  title={`${item.detail} — click or press Ctrl+Space to insert`}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-[11px] text-ink hover:border-accent hover:bg-surface-hover"
                >
                  {item.kind === "history" ? (
                    <Clock className="h-3 w-3 text-warn" />
                  ) : item.kind === "path" ? (
                    <Folder className="h-3 w-3 text-accent" />
                  ) : (
                    <Sparkles className="h-3 w-3 text-ok" />
                  )}
                  <span>{item.label}</span>
                </button>
              ))
            ) : (
              <button
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  onFetchCompletions();
                }}
                className="inline-flex items-center gap-1 text-ink-muted hover:text-ink"
              >
                <Sparkles className="h-3 w-3 text-accent" />
                <span>{tr("Tab: shell complete · Ctrl+Space: smart suggestions")}</span>
              </button>
            )}
          </div>
          <span className="hidden shrink-0 font-mono text-[10px] text-ink-muted md:inline">{activeEntry.host_id}</span>
        </div>
      )}
      {activeEntry?.read_only && (
        <div className="flex shrink-0 items-center justify-between border-t border-line bg-sidebar px-3 py-1 text-[11px] text-ink-muted">
          <span>
            {tr("Agent task output (read-only)")}
            {activeEntry.exit_code !== null && ` · ${tr("exit {code}", { code: activeEntry.exit_code })}`}
          </span>
          <div className="flex items-center gap-1.5">
            {activeEntry.status === "running" && activeEntry.kind === "agent_bg" ? (
              <button
                type="button"
                onClick={() => onKillOrDelete(activeEntry.terminal_id)}
                className="inline-flex items-center gap-1 rounded bg-bad/15 px-2 py-0.5 font-medium text-bad hover:bg-bad/25"
              >
                <Square className="h-2.5 w-2.5" /> {tr("Stop")}
              </button>
            ) : (
              <button
                type="button"
                onClick={() => onKillOrDelete(activeEntry.terminal_id)}
                className="inline-flex items-center gap-1 rounded border border-line px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                <X className="h-2.5 w-2.5" /> {tr("Dismiss")}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

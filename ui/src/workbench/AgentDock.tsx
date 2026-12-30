import { MessageSquare, Plus } from "lucide-react";
import type { ThreadView } from "../generated/protocol";
import { t } from "../i18n";

interface Props {
  threads: ThreadView[];
  activeThreadId: string;
  contextOccupancyPct?: number;
  contextCacheHitPct?: number;
  onCreateThread: () => void;
  children: React.ReactNode;
}

export function AgentDock({
  threads,
  activeThreadId,
  contextOccupancyPct,
  contextCacheHitPct,
  onCreateThread,
  children,
}: Props) {
  const activeThread = threads.find((th) => th.thread_id === activeThreadId) ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line bg-surface/60 px-3 py-1.5 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <MessageSquare className="h-3.5 w-3.5 shrink-0 text-accent" />
          <span className="truncate font-semibold text-ink">
            {activeThread?.title || t("AI Agent Chat")}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {contextOccupancyPct !== undefined && (
            <span className="font-mono text-[10px] text-ink-muted">
              {contextOccupancyPct.toFixed(0)}% ctx
              {contextCacheHitPct !== undefined ? ` · ${contextCacheHitPct.toFixed(0)}% cache` : ""}
            </span>
          )}
          <button
            type="button"
            title={t("New Session")}
            onClick={onCreateThread}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-canvas px-2 py-0.5 text-[11px] text-ink-secondary hover:bg-surface-hover hover:text-ink"
          >
            <Plus className="h-3 w-3 text-accent" />
            <span>{t("New")}</span>
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1">{children}</div>
    </div>
  );
}

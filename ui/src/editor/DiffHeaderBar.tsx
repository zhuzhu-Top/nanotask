import { CheckCheck, Columns2, FileDiff, RefreshCw, RotateCcw, Rows2 } from "lucide-react";
import type { RunView } from "../generated/protocol";
import { t } from "../i18n";
import { Select } from "../shared/Select";

interface Props {
  branch: string;
  totalAdded: number;
  totalRemoved: number;
  filesCount: number;
  reviewedCount: number;
  scopeMode: "task" | "repo";
  scopedRuns: RunView[];
  selectedRun: RunView | null;
  isTaskAccepted: boolean;
  confirmRevertAll: boolean;
  viewMode: "unified" | "split";
  loading: boolean;
  revertingTask: boolean;
  onChangeScope: (scope: "task" | "repo") => void;
  onSelectRun: (runId: string) => void;
  onKeepTask: () => void;
  onRequestRevertTask: () => void;
  onConfirmRevertTask: () => void;
  onCancelRevertTask: () => void;
  onChangeViewMode: (mode: "unified" | "split") => void;
  onRefresh: () => void;
}

export function DiffHeaderBar({
  branch,
  totalAdded,
  totalRemoved,
  filesCount,
  reviewedCount,
  scopeMode,
  scopedRuns,
  selectedRun,
  isTaskAccepted,
  confirmRevertAll,
  viewMode,
  loading,
  revertingTask,
  onChangeScope,
  onSelectRun,
  onKeepTask,
  onRequestRevertTask,
  onConfirmRevertTask,
  onCancelRevertTask,
  onChangeViewMode,
  onRefresh,
}: Props) {
  return (
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2 text-xs">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span className="flex items-center gap-1.5 text-sm font-semibold text-ink">
          <FileDiff className="h-4 w-4 text-accent" />
          {t("Changes Audit")}
        </span>

        {scopedRuns.length > 0 && (
          <div className="flex rounded-lg border border-line bg-canvas p-0.5">
            <button
              type="button"
              onClick={() => onChangeScope("task")}
              className={`rounded-md px-2 py-0.5 font-medium transition ${
                scopeMode === "task" ? "bg-accent text-accent-ink" : "text-ink-secondary hover:text-ink"
              }`}
            >
              {t("Task Changes")}
            </button>
            <button
              type="button"
              onClick={() => onChangeScope("repo")}
              className={`rounded-md px-2 py-0.5 font-medium transition ${
                scopeMode === "repo" ? "bg-accent text-accent-ink" : "text-ink-secondary hover:text-ink"
              }`}
            >
              Git HEAD
            </button>
          </div>
        )}

        {scopeMode === "task" && scopedRuns.length > 0 && selectedRun && (
          <Select
            ariaLabel={t("Select task to audit")}
            value={selectedRun.run_id}
            options={[...scopedRuns].reverse().map((r, i) => ({
              value: r.run_id,
              label: `#${scopedRuns.length - i} · ${(r.user_prompt || r.run_id).slice(0, 32)}`,
            }))}
            onChange={onSelectRun}
            className="w-48"
            buttonClassName="flex w-full items-center justify-between gap-1 rounded-md border border-line bg-canvas px-2 py-0.5 font-mono text-[11px] text-ink"
          />
        )}

        {branch && (
          <span className="rounded-md border border-line bg-codebg px-2 py-0.5 font-mono text-ink-secondary">
            {branch}
          </span>
        )}
        <span className="font-mono text-ok">+{totalAdded}</span>
        <span className="font-mono text-bad">-{totalRemoved}</span>
        {filesCount > 0 && (
          <span className="text-ink-muted">
            {reviewedCount}/{filesCount}
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {scopeMode === "task" && selectedRun && filesCount > 0 && !isTaskAccepted && (
          <>
            <button
              type="button"
              onClick={onKeepTask}
              title={t("Mark this task's changes as audited and clear from queue")}
              className="inline-flex items-center gap-1 rounded-lg border border-ok/40 bg-ok/15 px-2.5 py-1 font-semibold text-ok hover:bg-ok/25"
            >
              <CheckCheck className="h-3.5 w-3.5" /> {t("Keep All")}
            </button>

            {confirmRevertAll ? (
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={revertingTask}
                  onClick={onConfirmRevertTask}
                  className="inline-flex items-center gap-1 rounded-lg bg-bad px-2.5 py-1 font-semibold text-white hover:opacity-90 disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" /> {revertingTask ? t("Restoring...") : t("Confirm Revert Task")}
                </button>
                <button
                  type="button"
                  onClick={onCancelRevertTask}
                  className="rounded-lg border border-line px-2 py-1 text-ink-muted hover:text-ink"
                >
                  {t("Cancel")}
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={onRequestRevertTask}
                title={t("Cancel task if running and restore all files changed by this task")}
                className="inline-flex items-center gap-1 rounded-lg border border-bad/40 bg-bad/10 px-2.5 py-1 font-semibold text-bad hover:bg-bad/20"
              >
                <RotateCcw className="h-3.5 w-3.5" /> {selectedRun.status === "running" ? t("Cancel & Revert") : t("Revert Task")}
              </button>
            )}
          </>
        )}

        <div className="flex rounded-lg border border-line bg-canvas p-0.5">
          <button
            type="button"
            onClick={() => onChangeViewMode("unified")}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition ${
              viewMode === "unified" ? "bg-accent text-accent-ink" : "text-ink-secondary hover:text-ink"
            }`}
          >
            <Rows2 className="h-3.5 w-3.5" /> {t("Unified")}
          </button>
          <button
            type="button"
            onClick={() => onChangeViewMode("split")}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition ${
              viewMode === "split" ? "bg-accent text-accent-ink" : "text-ink-secondary hover:text-ink"
            }`}
          >
            <Columns2 className="h-3.5 w-3.5" /> {t("Split")}
          </button>
        </div>
        <button
          type="button"
          title={t("Refresh Git changes")}
          onClick={onRefresh}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>
    </div>
  );
}

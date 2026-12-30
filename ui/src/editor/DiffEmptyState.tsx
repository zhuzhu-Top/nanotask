import { t } from "../i18n";

interface Props {
  isTaskAccepted: boolean;
  isGitRepo: boolean;
  scopeMode: "task" | "repo";
  hostId: string;
  onInspectAccepted: () => void;
  onSwitchRepo: () => void;
}

export function DiffEmptyState({
  isTaskAccepted,
  isGitRepo,
  scopeMode,
  hostId,
  onInspectAccepted,
  onSwitchRepo,
}: Props) {
  if (isTaskAccepted) {
    return (
      <div className="flex flex-1 items-center justify-center p-8 text-center">
        <div className="space-y-3 rounded-2xl border border-dashed border-ok/40 bg-surface/40 px-8 py-6">
          <div className="text-sm font-semibold text-ok">{t("Task Changes Audited & Kept")}</div>
          <div className="text-xs text-ink-muted">
            {t("Future tasks will only audit newly modified files.")}
          </div>
          <div className="flex justify-center gap-2 pt-1 text-xs">
            <button
              type="button"
              onClick={onInspectAccepted}
              className="rounded-lg border border-line bg-canvas px-3 py-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              {t("Inspect This Task")}
            </button>
            <button
              type="button"
              onClick={onSwitchRepo}
              className="rounded-lg border border-line bg-canvas px-3 py-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              {t("View Git HEAD")}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!isGitRepo && scopeMode === "repo") {
    return (
      <div className="flex flex-1 items-center justify-center p-8 text-sm text-ink-muted">
        {t("Target workspace is not a Git repository. Switch to the Files tab to inspect files directly.")}
      </div>
    );
  }

  return (
    <div className="flex flex-1 items-center justify-center p-8 text-center">
      <div className="space-y-1.5 rounded-2xl border border-dashed border-line-strong bg-surface/40 px-8 py-6">
        <div className="text-sm font-semibold text-ink">
          {scopeMode === "task" ? t("No File Changes in This Task") : t("Working Tree Clean")}
        </div>
        <div className="text-xs text-ink-muted">
          {scopeMode === "task" ? (
            t("This task has not modified any workspace files compared to its pre-run checkpoint.")
          ) : (
            <>
              {t("No uncommitted code modifications on")} <code className="font-mono">{hostId}</code>.
            </>
          )}
        </div>
      </div>
    </div>
  );
}

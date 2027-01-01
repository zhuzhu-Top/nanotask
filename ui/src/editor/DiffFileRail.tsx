import { CheckSquare, ExternalLink, RotateCcw, Square } from "lucide-react";
import { t } from "../i18n";
import type { ChangedFile } from "../shared/workspaceTypes";

interface Props {
  files: ChangedFile[];
  activePath: string;
  reviewed: Record<string, boolean>;
  confirmRevert: string | null;
  onSelect: (path: string) => void;
  onToggleReviewed: (path: string) => void;
  onOpenFile: (path: string) => void;
  onRequestRevert: (path: string) => void;
  onConfirmRevert: (file: ChangedFile) => void;
}

export function DiffFileRail({
  files,
  activePath,
  reviewed,
  confirmRevert,
  onSelect,
  onToggleReviewed,
  onOpenFile,
  onRequestRevert,
  onConfirmRevert,
}: Props) {
  return (
    <div className="max-h-44 shrink-0 space-y-1 overflow-y-auto border-b border-line bg-sidebar p-2.5 @3xl/center:max-h-none @3xl/center:w-60 @3xl/center:border-b-0 @3xl/center:border-r">
      {files.map((f) => {
        const selected = activePath === f.path;
        const isReviewed = Boolean(reviewed[f.path]);
        const awaitingConfirm = confirmRevert === f.path;
        return (
          <div
            key={f.path}
            className={`rounded-xl border p-2 text-xs transition ${
              selected
                ? "border-accent/50 bg-accent-soft text-ink"
                : "border-transparent bg-surface/40 text-ink-secondary hover:bg-surface-hover"
            }`}
          >
            <div className="flex items-center justify-between gap-1.5">
              <button
                type="button"
                onClick={() => onSelect(f.path)}
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
              >
                <span
                  className={`font-mono font-bold ${
                    f.status === "M" ? "text-warn" : f.status === "D" ? "text-bad" : "text-ok"
                  }`}
                >
                  {f.status}
                </span>
                <span className="truncate font-mono">{f.path}</span>
              </button>
              <button
                type="button"
                title={isReviewed ? "Mark unreviewed" : "Mark reviewed"}
                onClick={() => onToggleReviewed(f.path)}
                className="text-ink-muted hover:text-ok"
              >
                {isReviewed ? <CheckSquare className="h-3.5 w-3.5 text-ok" /> : <Square className="h-3.5 w-3.5" />}
              </button>
            </div>

            <div className="mt-1.5 flex items-center justify-between text-[11px]">
              <span className="font-mono">
                <span className="text-ok">+{f.added}</span> <span className="text-bad">-{f.removed}</span>
              </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  title={t("Open in File Editor")}
                  onClick={() => onOpenFile(f.path)}
                  className="rounded p-0.5 text-ink-muted hover:bg-surface hover:text-ink"
                >
                  <ExternalLink className="h-3 w-3" />
                </button>
                {awaitingConfirm ? (
                  <button
                    type="button"
                    onClick={() => onConfirmRevert(f)}
                    className="rounded bg-bad px-1.5 py-0.5 text-[10px] font-semibold text-white"
                  >
                    {t("Confirm Revert")}
                  </button>
                ) : (
                  <button
                    type="button"
                    title={t("Revert file")}
                    onClick={() => onRequestRevert(f.path)}
                    className="rounded p-0.5 text-ink-muted hover:bg-surface hover:text-bad"
                  >
                    <RotateCcw className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

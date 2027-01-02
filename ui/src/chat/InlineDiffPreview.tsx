import { ChevronDown } from "lucide-react";
import { t } from "../i18n";
import {
  buildFallbackDiffRows,
  parseUnifiedDiffRows,
  selectCompactPreviewRows,
  type InlineDiffRow,
} from "../shared/diffPreview";
import type { DiffLine } from "./toolDisplay";

interface Props {
  unifiedDiff?: string;
  diffLines: DiffLine[];
  maxLines?: number;
  onExpandFull: () => void;
}

function renderHighlightedText(row: InlineDiffRow) {
  const { text, highlight, kind } = row;
  if (!highlight || highlight.end <= highlight.start) {
    return text || " ";
  }
  const hiClass = kind === "add" ? "rounded-sm bg-ok/30" : "rounded-sm bg-bad/30";
  return (
    <>
      {text.slice(0, highlight.start)}
      <span className={hiClass}>{text.slice(highlight.start, highlight.end)}</span>
      {text.slice(highlight.end)}
    </>
  );
}

export function InlineDiffPreview({ unifiedDiff, diffLines, maxLines = 8, onExpandFull }: Props) {
  const rows = unifiedDiff?.trim() ? parseUnifiedDiffRows(unifiedDiff) : buildFallbackDiffRows(diffLines);
  if (rows.length === 0) return null;

  const { visible, hiddenCount } = selectCompactPreviewRows(rows, maxLines);
  const hasLineNumbers = visible.some((r) => r.lineNo !== null);

  return (
    <div className="border-t border-line bg-codebg font-mono text-[12px] leading-[1.45]">
      <div className="overflow-x-auto py-1">
        <div className="inline-block min-w-full align-top">
          {visible.map((row, idx) => {
            if (row.kind === "hunk") {
              return (
                <div key={idx} className="bg-accent-soft/50 px-3 py-0.5 text-[11px] text-accent">
                  {row.text}
                </div>
              );
            }
            const rowClass =
              row.kind === "add"
                ? "border-l-2 border-ok bg-ok/12 text-ink"
                : row.kind === "remove"
                  ? "border-l-2 border-bad bg-bad/12 text-ink"
                  : "border-l-2 border-transparent text-ink-secondary";
            const signClass =
              row.kind === "add" ? "text-ok" : row.kind === "remove" ? "text-bad" : "text-ink-muted/60";
            return (
              <div key={idx} className={`flex whitespace-pre pr-3 ${rowClass}`}>
                {hasLineNumbers && (
                  <span className="w-10 shrink-0 select-none pr-2 text-right tabular-nums text-ink-muted/70">
                    {row.lineNo ?? ""}
                  </span>
                )}
                <span className={`w-4 shrink-0 select-none text-center font-semibold ${signClass}`}>
                  {row.prefix}
                </span>
                <span className="flex-1">{renderHighlightedText(row)}</span>
              </div>
            );
          })}
        </div>
      </div>
      {hiddenCount > 0 && (
        <button
          type="button"
          onClick={onExpandFull}
          className="flex w-full items-center justify-center gap-1 border-t border-line/70 bg-surface/50 px-3 py-1 font-sans text-[11px] text-ink-muted transition hover:bg-surface-hover hover:text-ink"
        >
          <ChevronDown className="h-3 w-3" />
          {t("Show {n} more diff lines", { n: hiddenCount })}
        </button>
      )}
    </div>
  );
}

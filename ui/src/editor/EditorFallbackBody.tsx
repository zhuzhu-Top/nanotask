import { t } from "../i18n";

interface Props {
  editingFallback: boolean;
  draft: string;
  rangeMin: number | null;
  rangeMax: number | null;
  onChangeDraft: (val: string) => void;
  onSelectLine: (lineNo: number, shiftKey: boolean) => void;
}

export function EditorFallbackBody({
  editingFallback,
  draft,
  rangeMin,
  rangeMax,
  onChangeDraft,
  onSelectLine,
}: Props) {
  if (editingFallback) {
    return (
      <div className="min-h-0 flex-1 p-3">
        <textarea
          aria-label={t("File contents")}
          value={draft}
          onChange={(e) => onChangeDraft(e.target.value)}
          className="nt-code h-full w-full resize-none rounded-xl border border-line-strong bg-codebg p-4 text-ink focus:border-accent focus:outline-none"
        />
      </div>
    );
  }

  const rawLines = draft.split("\n");
  return (
    <div className="nt-code min-h-0 flex-1 overflow-auto bg-codebg py-2">
      {rawLines.map((line, idx) => {
        const lineNo = idx + 1;
        const selected = rangeMin !== null && rangeMax !== null && lineNo >= rangeMin && lineNo <= rangeMax;
        return (
          <div key={lineNo} className={`flex px-2 ${selected ? "bg-accent-soft" : ""}`}>
            <button
              type="button"
              onClick={(e) => onSelectLine(lineNo, e.shiftKey)}
              className="w-12 shrink-0 select-none pr-3 text-right font-mono text-xs text-ink-muted"
            >
              {lineNo}
            </button>
            <span className="flex-1 whitespace-pre text-ink">{line || " "}</span>
          </div>
        );
      })}
    </div>
  );
}

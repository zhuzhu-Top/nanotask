import { Check, Copy, FileDiff, MessageSquareQuote, Save, Sparkles, X } from "lucide-react";
import { t } from "../i18n";

interface Props {
  filePath: string;
  language?: string;
  dirty: boolean;
  saveToast: string;
  isMarkdown: boolean;
  mode: "source" | "preview";
  loading: boolean;
  hasBinary: boolean;
  hasFile: boolean;
  truncated: boolean;
  rangeMin: number | null;
  rangeMax: number | null;
  saving: boolean;
  copied: boolean;
  isJsdom: boolean;
  editingFallback: boolean;
  onSwitchMode: (mode: "source" | "preview") => void;
  onQuoteSelection: () => void;
  onOpenInlineEdit: () => void;
  onSave: () => void;
  onOpenChanges: () => void;
  onCopyPath: () => void;
  onStartFallbackEdit: () => void;
  onCancelFallbackEdit: () => void;
}

export function EditorToolbar({
  filePath,
  language,
  dirty,
  saveToast,
  isMarkdown,
  mode,
  loading,
  hasBinary,
  hasFile,
  truncated,
  rangeMin,
  rangeMax,
  saving,
  copied,
  isJsdom,
  editingFallback,
  onSwitchMode,
  onQuoteSelection,
  onOpenInlineEdit,
  onSave,
  onOpenChanges,
  onCopyPath,
  onStartFallbackEdit,
  onCancelFallbackEdit,
}: Props) {
  const preview = isMarkdown && mode === "preview";
  return (
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2 text-xs">
      <div className="flex min-w-0 items-center gap-2">
        <span className="truncate font-mono text-xs font-medium text-ink">{filePath}</span>
        {language && (
          <span className="rounded border border-line bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
            {language}
          </span>
        )}
        {dirty && (
          <span className="rounded-full bg-warn/20 px-2 py-0.5 text-[10px] font-medium text-warn">
            {t("Unsaved")}
          </span>
        )}
        {saveToast && <span className="font-medium text-ok">{saveToast}</span>}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {isMarkdown && (
          <div role="group" aria-label={t("Markdown view")} className="inline-flex rounded-lg border border-line p-0.5">
            {(["source", "preview"] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={mode === option}
                onClick={() => onSwitchMode(option)}
                className={`rounded-md px-2 py-0.5 font-medium ${
                  mode === option ? "bg-accent-soft text-accent" : "text-ink-secondary hover:bg-surface-hover"
                }`}
              >
                {option === "source" ? t("Source") : t("Preview")}
              </button>
            ))}
          </div>
        )}

        {!loading && hasFile && !hasBinary && (
          <button
            type="button"
            onClick={onQuoteSelection}
            className="inline-flex items-center gap-1 rounded-lg bg-accent-soft px-2.5 py-1 font-medium text-accent hover:opacity-90"
          >
            <MessageSquareQuote className="h-3.5 w-3.5" />
            {rangeMin !== null
              ? t("Ask AI (@L{range})", {
                  range: `${rangeMin}${rangeMax && rangeMax !== rangeMin ? `-L${rangeMax}` : ""}`,
                })
              : t("Quote to AI")}
          </button>
        )}

        {!loading && hasFile && !hasBinary && !truncated && (
          <>
            <button
              type="button"
              onClick={onOpenInlineEdit}
              title={t("AI Inline Edit (Ctrl+K)")}
              className="inline-flex items-center gap-1 rounded-lg border border-accent/40 px-2 py-1 text-accent hover:bg-accent-soft"
            >
              <Sparkles className="h-3.5 w-3.5" /> Ctrl+K
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={onSave}
              className="inline-flex items-center gap-1 rounded-lg bg-accent px-2.5 py-1 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" /> {saving ? t("Saving...") : t("Save")}
            </button>
          </>
        )}

        {!loading && hasFile && !hasBinary && (
          <>
            <button
              type="button"
              onClick={onOpenChanges}
              className="inline-flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              <FileDiff className="h-3.5 w-3.5" /> {t("Diff")}
            </button>
            <button
              type="button"
              onClick={onCopyPath}
              className="inline-flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
            </button>
          </>
        )}

        {isJsdom && !loading && hasFile && !hasBinary && !truncated && !editingFallback && !preview && (
          <button
            type="button"
            onClick={onStartFallbackEdit}
            className="rounded-lg border border-line px-2 py-1 text-ink hover:bg-surface-hover"
          >
            {t("Edit")}
          </button>
        )}
        {isJsdom && editingFallback && (
          <button
            type="button"
            onClick={onCancelFallbackEdit}
            className="inline-flex items-center gap-1 rounded-lg border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover"
          >
            <X className="h-3.5 w-3.5" /> {t("Cancel")}
          </button>
        )}
      </div>
    </div>
  );
}

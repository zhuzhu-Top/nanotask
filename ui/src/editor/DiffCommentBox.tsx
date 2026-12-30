import { t } from "../i18n";

interface Props {
  filePath: string;
  line: number;
  draft: string;
  onChangeDraft: (val: string) => void;
  onCancel: () => void;
  onInsert: () => void;
  onSendNow: () => void;
}

export function DiffCommentBox({
  filePath,
  line,
  draft,
  onChangeDraft,
  onCancel,
  onInsert,
  onSendNow,
}: Props) {
  return (
    <div className="shrink-0 border-b border-accent/40 bg-surface p-3.5 text-xs">
      <div className="mb-1.5 font-medium text-ink">
        Review comment on <code className="font-mono text-accent">{filePath}:L{line}</code>
      </div>
      <textarea
        rows={2}
        value={draft}
        onChange={(e) => onChangeDraft(e.target.value)}
        placeholder={t("Describe what should be fixed or improved on this line...")}
        className="w-full rounded-lg border border-line-strong bg-canvas p-2.5 text-xs text-ink focus:border-accent focus:outline-none"
      />
      <div className="mt-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="rounded-lg border border-line px-3 py-1 text-ink-secondary hover:bg-surface-hover">
          {t("Cancel")}
        </button>
        <button type="button" onClick={onInsert} className="rounded-lg border border-accent/40 bg-accent-soft px-3 py-1 font-medium text-accent hover:opacity-90">
          {t("Insert to Composer")}
        </button>
        <button type="button" onClick={onSendNow} className="rounded-lg bg-accent px-3 py-1 font-semibold text-accent-ink hover:bg-accent-hover">
          {t("Send to AI Now")}
        </button>
      </div>
    </div>
  );
}

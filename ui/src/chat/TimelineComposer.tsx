import { useEffect, useRef, useState, type ReactNode } from "react";
import { Compass, FileCode, FileDiff, GitFork, Paperclip, Send, Square } from "lucide-react";
import { t } from "../i18n";
import { ComposerChips } from "../shared/ComposerChips";
import type { ComposerAttachment } from "../store/useAppStore";
import { apiFetch } from "../transport/apiClient";

export interface MentionItem {
  id: string;
  kind: "file" | "changes";
  label: string;
  path?: string;
  subtitle: string;
}

const SMART_PASTE_MIN_LINES = 15;

interface Props {
  input: string;
  attachments: ComposerAttachment[];
  isRunning: boolean;
  activeRunId?: string;
  activeHostId: string;
  selectedFilePath: string;
  token: string;
  uploading: boolean;
  readOnlyMode: boolean;
  quickControls?: ReactNode;
  onInputChange: (val: string) => void;
  onAddAttachment: (att: Omit<ComposerAttachment, "id">) => void;
  onRemoveAttachment: (id: string) => void;
  onUploadFiles: (files: FileList | File[]) => Promise<void>;
  onToggleReadOnly: () => void;
  onSubmit: () => void;
  onCancel: () => void;
  onFork?: (runId: string, atTurn?: number) => void;
  onOpenFile?: (path: string, host?: string) => void;
}

export function TimelineComposer({
  input,
  attachments,
  isRunning,
  activeRunId,
  activeHostId,
  selectedFilePath,
  token,
  uploading,
  readOnlyMode,
  quickControls,
  onInputChange,
  onAddAttachment,
  onRemoveAttachment,
  onUploadFiles,
  onToggleReadOnly,
  onSubmit,
  onCancel,
  onFork,
  onOpenFile,
}: Props) {
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionItems, setMentionItems] = useState<MentionItem[]>([]);
  const [mentionIdx, setMentionIdx] = useState(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (mentionQuery === null) {
      setMentionItems([]);
      return;
    }
    let cancelled = false;
    const q = mentionQuery.toLowerCase();
    const builtins: MentionItem[] = [];
    if (selectedFilePath && ("currentfile".includes(q) || selectedFilePath.toLowerCase().includes(q))) {
      builtins.push({
        id: "builtin_cur",
        kind: "file",
        label: `@CurrentFile (${selectedFilePath.split("/").pop()})`,
        path: selectedFilePath,
        subtitle: selectedFilePath,
      });
    }
    if ("gitchanges".includes(q) || "changes".includes(q) || "diff".includes(q) || !q) {
      builtins.push({
        id: "builtin_changes",
        kind: "changes",
        label: "@GitChanges",
        subtitle: t("Attach current workspace Git diff"),
      });
    }
    setMentionItems(builtins);
    setMentionIdx(0);

    apiFetch(
      `/api/workspace/search?host_id=${encodeURIComponent(activeHostId)}&q=${encodeURIComponent(mentionQuery)}&limit=15`,
      { token }
    )
      .then((r) => (r.ok ? r.json() : { paths: [] }))
      .then((data: { paths?: string[] }) => {
        if (cancelled) return;
        const fileItems: MentionItem[] = (data.paths ?? []).map((p) => ({
          id: `file_${p}`,
          kind: "file",
          label: p.split("/").pop() || p,
          path: p,
          subtitle: p,
        }));
        setMentionItems([...builtins, ...fileItems]);
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [mentionQuery, activeHostId, selectedFilePath, token]);

  const handlePaste = async (ev: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const imgFiles: File[] = [];
    for (const item of Array.from(ev.clipboardData.items ?? [])) {
      if (item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) imgFiles.push(f);
      }
    }
    if (imgFiles.length > 0) {
      ev.preventDefault();
      await onUploadFiles(imgFiles);
      return;
    }

    const pastedText = ev.clipboardData.getData("text/plain");
    if (pastedText) {
      const lineCount = pastedText.split("\n").length;
      if (lineCount > SMART_PASTE_MIN_LINES) {
        ev.preventDefault();
        onAddAttachment({
          kind: "pasted",
          label: `Pasted (${lineCount} lines)`,
          content: pastedText,
          line_count: lineCount,
        });
      }
    }
  };

  const selectMention = (item: MentionItem) => {
    const cleaned = input.replace(/(?:^|\s)@([^\s@]*)$/, (m) => (m.startsWith(" ") ? " " : ""));
    onInputChange(cleaned);
    setMentionQuery(null);
    if (item.kind === "changes") {
      onAddAttachment({ kind: "changes", label: "@GitChanges" });
    } else if (item.path) {
      onAddAttachment({
        kind: "file",
        label: item.path.split("/").pop() || item.path,
        path: item.path,
      });
    }
  };

  return (
    <div className="relative shrink-0 border-t border-line bg-canvas/95 px-4 py-3 sm:px-6">
      <div className="relative mx-auto w-full space-y-2" style={{ maxWidth: "var(--nt-read-width)" }}>
        {mentionQuery !== null && mentionItems.length > 0 && (
          <div className="absolute bottom-full left-0 right-0 z-20 mb-2 max-h-60 overflow-y-auto rounded-xl border border-line-strong bg-surface p-1.5 shadow-2xl">
            <div className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
              {t("Attach Context (@{query})", { query: mentionQuery })}
            </div>
            {mentionItems.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  selectMention(item);
                }}
                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                  idx === mentionIdx ? "bg-accent-soft text-ink" : "text-ink-secondary hover:bg-surface-hover"
                }`}
              >
                <span className="flex min-w-0 items-center gap-2">
                  {item.kind === "changes" ? (
                    <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />
                  ) : (
                    <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />
                  )}
                  <span className="truncate font-mono font-medium text-ink">{item.label}</span>
                </span>
                <span className="ml-3 truncate font-mono text-[11px] text-ink-muted">{item.subtitle}</span>
              </button>
            ))}
          </div>
        )}

        {attachments.length > 0 && (
          <ComposerChips chips={attachments} token={token} removable onRemove={onRemoveAttachment} onOpenFile={onOpenFile} />
        )}

        <div className="flex flex-wrap items-center justify-between gap-1 px-1 text-xs text-ink-muted">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="hidden truncate sm:inline">
              {t("Target ")}<strong className="font-mono text-ink-secondary">{activeHostId}</strong>
            </span>
            {quickControls}
            {uploading && <span className="ml-2 text-accent">{t("Uploading...")}</span>}
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              title={
                readOnlyMode
                  ? t("Read-Only / Plan mode (no file edits or shell writes)")
                  : t("Full Agent mode (read, edit, shell enabled)")
              }
              onClick={onToggleReadOnly}
              className={`rounded-md border px-2 py-0.5 font-medium transition ${
                readOnlyMode
                  ? "border-warn/50 bg-warn/15 text-warn"
                  : "border-line bg-surface text-ink-secondary hover:text-ink"
              }`}
            >
              {readOnlyMode ? t("Read-Only") : t("Agent")}
            </button>
            <button
              type="button"
              title={t("Attach files or screenshots")}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              <Paperclip className="h-3.5 w-3.5" /> {t("Attach")}
            </button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files) void onUploadFiles(e.target.files);
                e.target.value = "";
              }}
            />
            {activeRunId && !isRunning && onFork && (
              <button
                type="button"
                onClick={() => onFork(activeRunId)}
                className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                <GitFork className="h-3.5 w-3.5" /> {t("Fork Run")}
              </button>
            )}
          </div>
        </div>

        <div className="flex items-end gap-2.5">
          <textarea
            rows={2}
            value={input}
            onChange={(e) => {
              const nextVal = e.target.value;
              onInputChange(nextVal);
              const match = /(?:^|\s)@([^\s@]*)$/.exec(nextVal);
              setMentionQuery(match ? match[1] : null);
            }}
            onPaste={(e) => void handlePaste(e)}
            onKeyDown={(e) => {
              if (mentionQuery !== null && mentionItems.length > 0) {
                if (e.key === "ArrowDown") {
                  e.preventDefault();
                  setMentionIdx((i) => (i + 1) % mentionItems.length);
                  return;
                }
                if (e.key === "ArrowUp") {
                  e.preventDefault();
                  setMentionIdx((i) => (i - 1 + mentionItems.length) % mentionItems.length);
                  return;
                }
                if (e.key === "Enter" || e.key === "Tab") {
                  e.preventDefault();
                  selectMention(mentionItems[mentionIdx] ?? mentionItems[0]);
                  return;
                }
                if (e.key === "Escape") {
                  e.preventDefault();
                  setMentionQuery(null);
                  return;
                }
              }
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                setMentionQuery(null);
                onSubmit();
              }
            }}
            placeholder={
              isRunning
                ? t("Steer active run mid-flight (Enter to inject before next turn)...")
                : t("Type @ to attach files, drag files/images here, or Ctrl+V screenshot... (Enter to send)")
            }
            className="flex-1 resize-none rounded-xl border border-line-strong bg-surface px-4 py-2.5 text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          {isRunning && (
            <button
              type="button"
              onClick={onCancel}
              className="inline-flex h-11 items-center gap-1.5 rounded-xl bg-bad px-4 text-sm font-medium text-white hover:opacity-90"
            >
              <Square className="h-4 w-4" /> {t("Stop")}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setMentionQuery(null);
              onSubmit();
            }}
            className="inline-flex h-11 items-center gap-1.5 rounded-xl bg-accent px-5 text-sm font-semibold text-accent-ink transition hover:bg-accent-hover"
          >
            {isRunning ? <Compass className="h-4 w-4" /> : <Send className="h-4 w-4" />}
            {isRunning ? t("Steer") : t("Run")}
          </button>
        </div>
      </div>
    </div>
  );
}

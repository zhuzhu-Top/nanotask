import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown, Loader2, Terminal, Upload } from "lucide-react";
import type { RunView } from "../generated/protocol";
import { t } from "../i18n";
import { NT_DRAG_MIME, type TreeEntry } from "../shared/workspaceTypes";
import type { EditDiffPayload } from "../shared/diffPreview";
import { useAppStore, type ComposerAttachment } from "../store/useAppStore";
import { apiFetch } from "../transport/apiClient";
import { ObserverBanner } from "./ObserverBanner";
import { RunCard } from "./RunCard";
import { SystemPromptBar } from "./SystemPromptBar";
import { TimelineComposer } from "./TimelineComposer";

interface Props {
  runs: RunView[];
  activeRun: RunView | null;
  loadingRun?: boolean;
  onLoadEarlier?: () => void;
  modelName: string;
  quickControls?: ReactNode;
  activeHostId: string;
  selectedFilePath: string;
  token: string;
  readOnlyMode: boolean;
  onToggleReadOnly: () => void;
  onStartRun: (prompt: string, attachments: ComposerAttachment[]) => void;
  onResume?: (runId: string) => void;
  onSteer: (text: string) => void;
  onCancel: () => void;
  onFork?: (runId: string, atTurn?: number) => void;
  onHumanRespond?: (runId: string, text: string) => void;
  onOpenFile?: (path: string, host?: string) => void;
  onOpenDiff?: (path: string, host: string | undefined, payload: EditDiffPayload) => void;
  onOpenObserver?: () => void;
  onRefreshObserver?: (runId: string) => void;
  onPauseAndReview?: (runId: string) => void;
  onRequestRestore?: (runId: string, snapshotId: string, prompt: string) => void;
}

const BOTTOM_STICKY_THRESHOLD_PX = 48;

async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("file read failed"));
    reader.readAsDataURL(file);
  });
}

export function TimelinePanel({
  runs,
  activeRun,
  loadingRun,
  onLoadEarlier,
  modelName,
  quickControls,
  activeHostId,
  selectedFilePath,
  token,
  readOnlyMode,
  onToggleReadOnly,
  onStartRun,
  onResume,
  onSteer,
  onCancel,
  onFork,
  onHumanRespond,
  onOpenFile,
  onOpenDiff,
  onOpenObserver,
  onRefreshObserver,
  onPauseAndReview,
  onRequestRestore,
}: Props) {
  const input = useAppStore((s) => s.composerDraft);
  const activeThreadId = useAppStore((s) => s.snapshot.active_thread_id) || activeRun?.thread_id || runs[0]?.thread_id || "";
  const setInput = useAppStore((s) => s.setComposerDraft);
  const attachments = useAppStore((s) => s.composerAttachments);
  const addAttachment = useAppStore((s) => s.addComposerAttachment);
  const removeAttachment = useAppStore((s) => s.removeComposerAttachment);
  const clearAttachments = useAppStore((s) => s.clearComposerAttachments);

  const [showSystemPrompt, setShowSystemPrompt] = useState(false);
  const [compactTools, setCompactTools] = useState(false);
  const [expandedToolGroups, setExpandedToolGroups] = useState<Record<string, boolean>>({});
  const [showJumpButton, setShowJumpButton] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const autoFollowRef = useRef(true);
  const lastScrollTopRef = useRef(0);
  const lastScrollHeightRef = useRef(0);

  const isRunning = activeRun?.status === "running";
  const latestSystemPrompt = activeRun?.system_prompt || runs[runs.length - 1]?.system_prompt || "";
  const latestTools = activeRun?.tools.length ? activeRun.tools : runs[runs.length - 1]?.tools ?? [];
  const totalEntries = runs.reduce((acc, r) => acc + r.timeline.length, 0);
  const streamLen = activeRun?.streaming_text.length ?? 0;
  const thoughtLen = activeRun?.streaming_thought.length ?? 0;

  const scrollToBottomImmediate = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    lastScrollTopRef.current = el.scrollTop;
    lastScrollHeightRef.current = el.scrollHeight;
  }, []);

  const scheduleFollowScroll = useCallback(() => {
    if (!autoFollowRef.current) return;
    scrollToBottomImmediate();
  }, [scrollToBottomImmediate]);

  useEffect(() => {
    const contentEl = contentRef.current;
    if (!contentEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (autoFollowRef.current) scrollToBottomImmediate();
    });
    ro.observe(contentEl);
    return () => {
      ro.disconnect();
    };
  }, [scrollToBottomImmediate]);

  useLayoutEffect(() => {
    autoFollowRef.current = true;
    setShowJumpButton(false);
    scrollToBottomImmediate();
  }, [activeThreadId, scrollToBottomImmediate]);

  useLayoutEffect(() => {
    if (autoFollowRef.current) scrollToBottomImmediate();
  }, [runs.length, totalEntries, streamLen, thoughtLen, submitting, scrollToBottomImmediate]);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const prevTop = lastScrollTopRef.current;
    const prevHeight = lastScrollHeightRef.current;
    const curTop = el.scrollTop;
    const curHeight = el.scrollHeight;
    const distanceFromBottom = curHeight - curTop - el.clientHeight;
    lastScrollTopRef.current = curTop;
    lastScrollHeightRef.current = curHeight;

    if (autoFollowRef.current) {
      if (curHeight === 0 || el.clientHeight === 0) return;
      if (curHeight !== prevHeight) {
        scrollToBottomImmediate();
        return;
      }
      if (curTop < prevTop - 2 && distanceFromBottom > BOTTOM_STICKY_THRESHOLD_PX) {
        autoFollowRef.current = false;
        setShowJumpButton(true);
      }
      return;
    }
    if (distanceFromBottom <= BOTTOM_STICKY_THRESHOLD_PX) {
      autoFollowRef.current = true;
      setShowJumpButton(false);
    }
  }, [scrollToBottomImmediate]);

  const uploadExternalFiles = useCallback(
    async (fileList: FileList | File[]) => {
      const files = Array.from(fileList);
      if (files.length === 0) return;
      setUploading(true);
      try {
        for (const f of files) {
          const dataUrl = await fileToBase64(f);
          const resp = await apiFetch("/api/workspace/upload", {
            method: "POST",
            token,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              filename: f.name || "pasted.png",
              mime_type: f.type || "application/octet-stream",
              data_b64: dataUrl,
            }),
          });
          if (!resp.ok) continue;
          const up = (await resp.json()) as {
            upload_id: string;
            filename: string;
            mime_type: string;
            path: string;
            is_image: boolean;
            url: string;
            text_preview: string;
          };
          if (up.is_image) {
            addAttachment({
              kind: "image",
              label: up.filename,
              path: up.path,
              upload_id: up.upload_id,
              url: up.url,
              mime_type: up.mime_type,
            });
          } else {
            addAttachment({
              kind: "file",
              label: up.filename,
              path: up.path,
              content: up.text_preview,
              line_count: up.text_preview ? up.text_preview.split("\n").length : 0,
            });
          }
        }
      } finally {
        setUploading(false);
      }
    },
    [token, addAttachment]
  );

  const handleDrop = async (ev: React.DragEvent<HTMLDivElement>) => {
    ev.preventDefault();
    setDragActive(false);
    const internalRaw = ev.dataTransfer.getData(NT_DRAG_MIME);
    if (internalRaw) {
      try {
        const entry = JSON.parse(internalRaw) as TreeEntry;
        addAttachment({
          kind: entry.is_dir ? "folder" : "file",
          label: entry.is_dir ? `${entry.name}/` : entry.name,
          path: entry.path,
        });
        return;
      } catch {
        // fall through
      }
    }
    if (ev.dataTransfer.files && ev.dataTransfer.files.length > 0) {
      await uploadExternalFiles(ev.dataTransfer.files);
    }
  };

  const handleSubmit = () => {
    const text = input.trim();
    if (!text && attachments.length === 0) return;
    autoFollowRef.current = true;
    setShowJumpButton(false);
    if (isRunning) {
      onSteer(text);
    } else {
      setSubmitting(true);
      onStartRun(text, attachments);
      clearAttachments();
    }
    setInput("");
    scheduleFollowScroll();
  };

  useEffect(() => {
    if (isRunning) setSubmitting(false);
    if (!isRunning && !submitting) {
      setElapsedSec(0);
      return;
    }
    const startedAt = Date.now();
    setElapsedSec(0);
    const id = window.setInterval(() => setElapsedSec(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [isRunning, submitting, activeRun?.run_id, activeRun?.turn, activeRun?.tool_calls.length]);

  useEffect(() => {
    if (activeRun && activeRun.status !== "created") setSubmitting(false);
  }, [activeRun?.run_id, activeRun?.status]);

  const latestObservedRun = [...runs].reverse().find((r) => r.observer || r.side_review || r.status === "running") ?? activeRun;

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!dragActive) setDragActive(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragActive(false);
      }}
      onDrop={(e) => void handleDrop(e)}
      className="relative flex min-h-0 flex-1 flex-col overflow-hidden bg-canvas"
    >
      {dragActive && (
        <div className="pointer-events-none absolute inset-3 z-30 flex items-center justify-center rounded-2xl border-2 border-dashed border-accent bg-surface/90 backdrop-blur-xs">
          <div className="flex flex-col items-center gap-2 text-center">
            <Upload className="h-8 w-8 text-accent" />
            <div className="text-sm font-semibold text-ink">
              {t("Drop files, folders, or screenshots to attach")}
            </div>
            <div className="text-xs text-ink-muted">
              {t("Contents & images are automatically injected into the next turn")}
            </div>
          </div>
        </div>
      )}

      {latestObservedRun && (
        <div className="shrink-0 border-b border-line bg-canvas/95 px-4 py-2 sm:px-6">
          <div className="mx-auto w-full" style={{ maxWidth: "var(--nt-read-width)" }}>
            <ObserverBanner
              runId={latestObservedRun.run_id}
              runStatus={latestObservedRun.status}
              observer={latestObservedRun.observer}
              sideReview={latestObservedRun.side_review}
              onRefresh={() => onRefreshObserver?.(latestObservedRun.run_id)}
              onPauseAndReview={() => onPauseAndReview?.(latestObservedRun.run_id)}
              onOpenPanel={() => onOpenObserver?.()}
            />
          </div>
        </div>
      )}

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        onWheel={(ev) => {
          if (ev.deltaY < 0 && autoFollowRef.current) {
            autoFollowRef.current = false;
            setShowJumpButton(true);
          }
        }}
        data-testid="timeline-scroll-container"
        className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 [overflow-anchor:none]"
      >
        <div ref={contentRef} className="mx-auto w-full space-y-4" style={{ maxWidth: "var(--nt-read-width)" }}>
          <SystemPromptBar
            systemPrompt={latestSystemPrompt}
            tools={latestTools}
            showSystemPrompt={showSystemPrompt}
            compactTools={compactTools}
            onToggleSystemPrompt={() => setShowSystemPrompt((v) => !v)}
            onToggleCompactTools={() => setCompactTools((v) => !v)}
          />

          {onLoadEarlier && (
            <button type="button" onClick={onLoadEarlier} className="rounded-lg border border-line px-3 py-1.5 text-sm text-ink-secondary hover:bg-surface-hover">
              {t("Load earlier turn")}
            </button>
          )}
          {loadingRun && <p role="status" className="p-4 text-sm text-ink-muted">{t("Loading run details…")}</p>}
          {runs.length === 0 && !loadingRun && (
            <div className="mx-auto mt-14 max-w-xl rounded-2xl border border-line bg-surface p-7 text-center">
              <Terminal className="mx-auto h-8 w-8 text-accent" />
              <h2 className="mt-3 text-lg font-semibold text-ink">{t("NanoTask V2 Ready")}</h2>
              <p className="mt-2 text-sm leading-relaxed text-ink-secondary">
                {t("Target:")}{" "}
                <code className="rounded bg-codebg px-1.5 py-0.5 font-mono text-accent">{activeHostId}</code> ·{" "}
                {t("Model:")}{" "}
                <code className="rounded bg-codebg px-1.5 py-0.5 font-mono text-ok">{modelName}</code>
              </p>
              <p className="mt-2 text-xs text-ink-muted">
                {t("Drag files/folders here, type")} <code className="font-mono text-accent">@</code>{" "}
                {t("to reference files, select code +")} <code className="font-mono">Ctrl+L</code>
                {t(", or")} <code className="font-mono">Ctrl+V</code> {t("paste screenshots directly.")}
              </p>
            </div>
          )}

          {runs.map((run) => (
            <RunCard
              key={run.run_id}
              run={run}
              token={token}
              isActiveRunning={Boolean(isRunning)}
              modelName={modelName}
              elapsedSec={elapsedSec}
              compactTools={compactTools}
              expandedToolGroups={expandedToolGroups}
              onToggleToolGroup={(key) =>
                setExpandedToolGroups((prev) => ({ ...prev, [key]: !prev[key] }))
              }
              onCancel={onCancel}
              onResume={onResume}
              onFork={onFork}
              onRestart={(prompt) => {
                setSubmitting(true);
                onStartRun(prompt, []);
              }}
              onHumanRespond={onHumanRespond}
              onOpenFile={onOpenFile}
              onOpenDiff={onOpenDiff}
              onRequestRestore={onRequestRestore}
            />
          ))}

          {submitting && !isRunning && (
            <div className="flex items-center gap-2.5 rounded-2xl border border-accent/30 bg-surface/80 px-4 py-3 text-xs text-ink-secondary">
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
              <span>{t("Sending request to {model}… ({s}s)", { model: modelName, s: elapsedSec })}</span>
            </div>
          )}
        </div>
      </div>

      {showJumpButton && (
        <div className="pointer-events-none absolute bottom-36 left-0 right-0 flex justify-center">
          <button
            type="button"
            onClick={() => {
              autoFollowRef.current = true;
              setShowJumpButton(false);
              scrollToBottomImmediate();
            }}
            className="pointer-events-auto inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-surface px-4 py-2 text-xs font-medium text-ink shadow-lg transition hover:bg-accent hover:text-accent-ink"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            {isRunning ? t("Follow live output") : t("Jump to latest")}
          </button>
        </div>
      )}

      <TimelineComposer
        input={input}
        attachments={attachments}
        isRunning={Boolean(isRunning)}
        activeRunId={activeRun?.run_id}
        activeHostId={activeHostId}
        selectedFilePath={selectedFilePath}
        token={token}
        uploading={uploading}
        readOnlyMode={readOnlyMode}
        quickControls={quickControls}
        onInputChange={setInput}
        onAddAttachment={addAttachment}
        onRemoveAttachment={removeAttachment}
        onUploadFiles={uploadExternalFiles}
        onToggleReadOnly={onToggleReadOnly}
        onSubmit={handleSubmit}
        onCancel={onCancel}
        onFork={onFork}
        onOpenFile={onOpenFile}
      />
    </div>
  );
}

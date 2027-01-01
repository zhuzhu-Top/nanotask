import type * as MonacoNS from "monaco-editor";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, MessageSquarePlus, X } from "lucide-react";
import type { RunView } from "../generated/protocol";
import { t } from "../i18n";
import type { ChangedFile } from "../shared/workspaceTypes";
import { apiFetch, apiJson } from "../transport/apiClient";
import { DiffCommentBox } from "./DiffCommentBox";
import { DiffEmptyState } from "./DiffEmptyState";
import { DiffFileRail } from "./DiffFileRail";
import { DiffHeaderBar } from "./DiffHeaderBar";
import { reconstructOriginalFromDiff, revertSingleHunk, type DiffHunkSpan } from "./diffHunkHelper";
import { loadMonaco, mapLanguageToMonaco, MONACO_DIFF_OPTIONS, syncMonacoTheme } from "./monacoTheme";

const isJsdom = typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);
const ACCEPTED_RUNS_KEY = "nanotask.acceptedRuns";

function readAcceptedRuns(): Record<string, boolean> {
  try {
    const raw = window.localStorage.getItem(ACCEPTED_RUNS_KEY);
    return raw ? (JSON.parse(raw) as Record<string, boolean>) : {};
  } catch {
    return {};
  }
}

interface Props {
  hostId: string;
  token: string;
  refreshNonce: number;
  runs?: RunView[];
  activeRun?: RunView | null;
  onCancelRun?: () => void;
  onOpenFile: (path: string) => void;
  onReviewComment: (commentPrompt: string, sendImmediately: boolean) => void;
  onReverted: () => void;
}

export function DiffTabView({
  hostId,
  token,
  refreshNonce,
  runs = [],
  activeRun = null,
  onCancelRun,
  onOpenFile,
  onReviewComment,
  onReverted,
}: Props) {
  const scopedRuns = useMemo(
    () => runs.filter((r) => Boolean(r.checkpoint_snapshot_id) && r.host_id === hostId),
    [runs, hostId]
  );

  const [scopeOverride, setScopeOverride] = useState<"task" | "repo" | null>(null);
  const [selectedRunId, setSelectedRunId] = useState("");
  const [acceptedRuns, setAcceptedRuns] = useState<Record<string, boolean>>(readAcceptedRuns);
  const [showAcceptedDiff, setShowAcceptedDiff] = useState(false);

  const scopeMode: "task" | "repo" =
    scopeOverride ?? (scopedRuns.length > 0 ? "task" : "repo");

  const targetRun = useMemo(() => {
    if (scopedRuns.length === 0) return null;
    if (selectedRunId) {
      const found = scopedRuns.find((r) => r.run_id === selectedRunId);
      if (found) return found;
    }
    if (activeRun && scopedRuns.some((r) => r.run_id === activeRun.run_id)) return activeRun;
    return scopedRuns[scopedRuns.length - 1] ?? null;
  }, [scopedRuns, selectedRunId, activeRun]);

  useEffect(() => {
    setShowAcceptedDiff(false);
  }, [targetRun?.run_id]);

  const isTaskAccepted = Boolean(
    scopeMode === "task" && targetRun && acceptedRuns[targetRun.run_id] && !showAcceptedDiff
  );

  const [branch, setBranch] = useState("");
  const [isGitRepo, setIsGitRepo] = useState(true);
  const [files, setFiles] = useState<ChangedFile[]>([]);
  const [selectedPath, setSelectedPath] = useState("");
  const [viewMode, setViewMode] = useState<"unified" | "split">("split");
  const [reviewed, setReviewed] = useState<Record<string, boolean>>({});
  const [confirmRevert, setConfirmRevert] = useState<string | null>(null);
  const [confirmRevertAll, setConfirmRevertAll] = useState(false);
  const [revertingTask, setRevertingTask] = useState(false);
  const [commentTarget, setCommentTarget] = useState<{ line: number; code: string } | null>(null);
  const [commentDraft, setCommentDraft] = useState("");
  const [hunks, setHunks] = useState<DiffHunkSpan[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const diffContainerRef = useRef<HTMLDivElement | null>(null);
  const diffEditorRef = useRef<MonacoNS.editor.IStandaloneDiffEditor | null>(null);
  const originalContentRef = useRef("");
  const modifiedContentRef = useRef("");

  const loadChanges = useCallback(async () => {
    if (isTaskAccepted) {
      setFiles([]);
      setSelectedPath("");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ host_id: hostId });
      if (scopeMode === "task" && targetRun?.run_id) qs.set("run_id", targetRun.run_id);
      const resp = await apiFetch(`/api/workspace/changes?${qs}`, { token });
      const data = (await resp.json()) as {
        is_git_repo?: boolean;
        branch?: string;
        files?: ChangedFile[];
        error?: string;
      };
      if (!resp.ok) {
        setError(data.error || `HTTP ${resp.status}`);
        return;
      }
      setIsGitRepo(Boolean(data.is_git_repo));
      setBranch(data.branch ?? "");
      const list = data.files ?? [];
      setFiles(list);
      setSelectedPath((prev) => (list.some((f) => f.path === prev) ? prev : list[0]?.path ?? ""));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [hostId, token, scopeMode, targetRun?.run_id, isTaskAccepted]);

  useEffect(() => {
    void loadChanges();
  }, [loadChanges, refreshNonce]);

  const activeFile = useMemo(
    () => files.find((f) => f.path === selectedPath) ?? files[0] ?? null,
    [files, selectedPath]
  );

  useEffect(() => {
    if (isJsdom || !activeFile || !diffContainerRef.current) return;
    let disposed = false;
    let diffSub: MonacoNS.IDisposable | null = null;
    let mo: MutationObserver | null = null;

    const mountDiff = async () => {
      const monaco = await loadMonaco();
      if (disposed || !diffContainerRef.current) return;
      syncMonacoTheme(monaco);

      let modifiedText = "";
      if (activeFile.status !== "D") {
        const resp = await apiFetch(
          `/api/workspace/file?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(activeFile.path)}`,
          { token }
        );
        if (resp.ok) {
          const payload = (await resp.json()) as { content?: string };
          modifiedText = payload.content ?? "";
        }
      }
      if (disposed || !diffContainerRef.current) return;

      const originalText =
        activeFile.status === "?" || activeFile.status === "A"
          ? ""
          : reconstructOriginalFromDiff(modifiedText, activeFile.diff);
      originalContentRef.current = originalText;
      modifiedContentRef.current = modifiedText;

      let diffEditor = diffEditorRef.current;
      if (diffEditor && diffEditor.getContainerDomNode()?.parentElement !== diffContainerRef.current) {
        diffEditor.dispose();
        diffEditor = null;
        diffEditorRef.current = null;
      }
      if (!diffEditor) {
        const wideEnough = (diffContainerRef.current.clientWidth || 800) >= 680;
        diffEditor = monaco.editor.createDiffEditor(diffContainerRef.current, {
          ...MONACO_DIFF_OPTIONS,
          renderSideBySide: viewMode === "split" && wideEnough,
        });
        diffEditorRef.current = diffEditor;
      } else {
        const wideEnough = (diffContainerRef.current.clientWidth || 800) >= 680;
        diffEditor.updateOptions({ renderSideBySide: viewMode === "split" && wideEnough, renderOverviewRuler: false });
      }

      const prevModels = diffEditor.getModel();
      const lang = mapLanguageToMonaco(activeFile.language, activeFile.path);
      const origModel = monaco.editor.createModel(originalText, lang);
      const modModel = monaco.editor.createModel(modifiedText, lang);
      diffEditor.setModel({ original: origModel, modified: modModel });
      prevModels?.original?.dispose();
      prevModels?.modified?.dispose();

      const updateHunks = () => {
        const changes = diffEditor?.getLineChanges() ?? [];
        setHunks(
          changes.map((c, idx) => ({
            index: idx,
            originalStartLineNumber: c.originalStartLineNumber,
            originalEndLineNumber: c.originalEndLineNumber,
            modifiedStartLineNumber: c.modifiedStartLineNumber,
            modifiedEndLineNumber: c.modifiedEndLineNumber,
          }))
        );
      };
      diffSub = diffEditor.onDidUpdateDiff(updateHunks);
      updateHunks();

      mo = new MutationObserver(() => syncMonacoTheme(monaco));
      mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "style", "class"] });
    };

    void mountDiff();
    return () => {
      disposed = true;
      diffSub?.dispose();
      mo?.disconnect();
    };
  }, [activeFile, hostId, token, viewMode]);

  useEffect(() => () => {
    const m = diffEditorRef.current?.getModel();
    diffEditorRef.current?.dispose();
    diffEditorRef.current = null;
    m?.original?.dispose();
    m?.modified?.dispose();
  }, []);

  const keepCurrentTask = () => {
    if (!targetRun) return;
    const next = { ...acceptedRuns, [targetRun.run_id]: true };
    setAcceptedRuns(next);
    setShowAcceptedDiff(false);
    try { window.localStorage.setItem(ACCEPTED_RUNS_KEY, JSON.stringify(next)); } catch { /* ignore */ }
  };

  const revertEntireTask = async () => {
    if (!targetRun?.checkpoint_snapshot_id) return;
    setRevertingTask(true);
    setError(null);
    try {
      if (targetRun.status === "running") onCancelRun?.();
      await apiJson("/api/workspace/snapshots/restore", {
        method: "POST", token, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, run_id: targetRun.run_id, snapshot_id: targetRun.checkpoint_snapshot_id, mode: "files_only" }),
      });
      setConfirmRevertAll(false);
      await loadChanges();
      onReverted();
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setRevertingTask(false); }
  };

  const doRevertFile = async (f: ChangedFile) => {
    setError(null);
    try {
      if (scopeMode === "task" && targetRun?.checkpoint_snapshot_id) {
        await apiJson("/api/workspace/snapshots/restore-files", {
          method: "POST", token, headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: hostId, snapshot_id: targetRun.checkpoint_snapshot_id, paths: [f.path] }),
        });
      } else {
        await apiJson("/api/workspace/revert", {
          method: "POST", token, headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: hostId, path: f.path, status: f.status }),
        });
      }
      setConfirmRevert(null);
      await loadChanges();
      onReverted();
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
  };

  const rejectHunk = async (hunk: DiffHunkSpan) => {
    if (!activeFile) return;
    const modModel = diffEditorRef.current?.getModifiedEditor().getModel();
    const curModified = modModel ? modModel.getValue() : modifiedContentRef.current;
    const nextContent = revertSingleHunk(originalContentRef.current, curModified, hunk);
    const resp = await apiFetch("/api/workspace/file", {
      method: "POST",
      token,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ host_id: hostId, path: activeFile.path, content: nextContent }),
    });
    if (!resp.ok) {
      setError(`Failed to reject hunk (HTTP ${resp.status})`);
      return;
    }
    await loadChanges();
    onReverted();
  };

  const submitComment = (sendNow: boolean) => {
    if (!activeFile || !commentTarget || !commentDraft.trim()) return;
    const formatted =
      `Review comment on \`${activeFile.path}:L${commentTarget.line}\`:\n` +
      `> \`${commentTarget.code.trim()}\`\n\n${commentDraft.trim()}`;
    onReviewComment(formatted, sendNow);
    setCommentTarget(null);
    setCommentDraft("");
  };

  const totalAdded = files.reduce((s, f) => s + f.added, 0);
  const totalRemoved = files.reduce((s, f) => s + f.removed, 0);
  const reviewedCount = files.filter((f) => reviewed[f.path]).length;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <DiffHeaderBar
        branch={branch}
        totalAdded={totalAdded}
        totalRemoved={totalRemoved}
        filesCount={files.length}
        reviewedCount={reviewedCount}
        scopeMode={scopeMode}
        scopedRuns={scopedRuns}
        selectedRun={targetRun}
        isTaskAccepted={isTaskAccepted}
        confirmRevertAll={confirmRevertAll}
        viewMode={viewMode}
        loading={loading}
        revertingTask={revertingTask}
        onChangeScope={(s) => {
          setScopeOverride(s);
          setConfirmRevertAll(false);
        }}
        onSelectRun={(rid) => {
          setSelectedRunId(rid);
          setConfirmRevertAll(false);
        }}
        onKeepTask={keepCurrentTask}
        onRequestRevertTask={() => setConfirmRevertAll(true)}
        onConfirmRevertTask={() => void revertEntireTask()}
        onCancelRevertTask={() => setConfirmRevertAll(false)}
        onChangeViewMode={setViewMode}
        onRefresh={() => void loadChanges()}
      />

      {error && <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">{error}</div>}

      {isTaskAccepted || (!isGitRepo && scopeMode === "repo") || files.length === 0 ? (
        <DiffEmptyState
          isTaskAccepted={isTaskAccepted}
          isGitRepo={isGitRepo}
          scopeMode={scopeMode}
          hostId={hostId}
          onInspectAccepted={() => setShowAcceptedDiff(true)}
          onSwitchRepo={() => setScopeOverride("repo")}
        />
      ) : (
        <div className="flex min-h-0 flex-1 flex-col @3xl/center:flex-row">
          <DiffFileRail
            files={files}
            activePath={activeFile?.path ?? ""}
            reviewed={reviewed}
            confirmRevert={confirmRevert}
            onSelect={(path) => {
              setSelectedPath(path);
              setCommentTarget(null);
            }}
            onToggleReviewed={(path) => setReviewed((prev) => ({ ...prev, [path]: !prev[path] }))}
            onOpenFile={onOpenFile}
            onRequestRevert={setConfirmRevert}
            onConfirmRevert={(f) => void doRevertFile(f)}
          />

          <div className="flex min-h-0 flex-1 flex-col bg-codebg">
            {activeFile && (
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface/95 px-4 py-2 text-xs">
                <span className="font-mono font-medium text-ink">{activeFile.path}</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  {hunks.map((h) => (
                    <span key={h.index} className="inline-flex items-center gap-1 rounded-md border border-line bg-canvas px-1.5 py-0.5 font-mono text-[11px]">
                      <span className="text-ink-muted">H{h.index + 1} (L{h.modifiedStartLineNumber})</span>
                      <button
                        type="button"
                        title={t("Accept hunk")}
                        onClick={() => setReviewed((prev) => ({ ...prev, [`${activeFile.path}#${h.index}`]: true }))}
                        className="rounded p-0.5 text-ok hover:bg-ok/15"
                      >
                        <Check className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        title={t("Reject hunk (revert to checkpoint)")}
                        onClick={() => void rejectHunk(h)}
                        className="rounded p-0.5 text-bad hover:bg-bad/15"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                  <button
                    type="button"
                    onClick={() =>
                      setCommentTarget({
                        line: hunks[0]?.modifiedStartLineNumber || 1,
                        code: activeFile.diff.split("\n").slice(0, 4).join(" "),
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    <MessageSquarePlus className="h-3 w-3 text-accent" /> {t("Review")}
                  </button>
                </div>
              </div>
            )}

            {commentTarget && activeFile && (
              <DiffCommentBox
                filePath={activeFile.path}
                line={commentTarget.line}
                draft={commentDraft}
                onChangeDraft={setCommentDraft}
                onCancel={() => setCommentTarget(null)}
                onInsert={() => submitComment(false)}
                onSendNow={() => submitComment(true)}
              />
            )}

            {isJsdom ? (
              <pre className="nt-code min-h-0 flex-1 overflow-auto p-3 text-ink-secondary">{activeFile?.diff}</pre>
            ) : (
              <div ref={diffContainerRef} className="min-h-0 flex-1 overflow-hidden" />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

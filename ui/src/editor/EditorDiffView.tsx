import type * as MonacoNS from "monaco-editor";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Columns2, ExternalLink, FileDiff, Rows2 } from "lucide-react";
import { t } from "../i18n";
import { reconstructEditPair } from "../shared/diffPreview";
import type { EditorTab } from "../store/useWorkbenchStore";
import { apiFetch } from "../transport/apiClient";
import { loadMonaco, mapLanguageToMonaco, MONACO_DIFF_OPTIONS, syncMonacoTheme } from "./monacoTheme";

const isJsdom = typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

interface Props {
  tab: EditorTab;
  token: string;
  onOpenSourceFile: (line?: number) => void;
}

export function EditorDiffView({ tab, token, onOpenSourceFile }: Props) {
  const [fileContent, setFileContent] = useState("");
  const [language, setLanguage] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"inline" | "split">("inline");
  const [hunkLines, setHunkLines] = useState<number[]>([]);
  const [activeHunkIdx, setActiveHunkIdx] = useState(0);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const diffEditorRef = useRef<MonacoNS.editor.IStandaloneDiffEditor | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    apiFetch(
      `/api/workspace/file?host_id=${encodeURIComponent(tab.hostId)}&path=${encodeURIComponent(tab.path)}`,
      { token }
    )
      .then(async (resp) => {
        const data = (await resp.json()) as { content?: string; language?: string; error?: string };
        if (cancelled) return;
        if (!resp.ok) {
          setError(data.error || `HTTP ${resp.status}`);
          setFileContent("");
          return;
        }
        setFileContent(data.content ?? "");
        setLanguage(data.language ?? "");
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab.hostId, tab.path, tab.diffPayload, token]);

  const pair = useMemo(
    () => reconstructEditPair(fileContent, tab.diffPayload),
    [fileContent, tab.diffPayload]
  );

  useEffect(() => {
    if (isJsdom || loading || !containerRef.current) return;
    let disposed = false;
    let diffSub: MonacoNS.IDisposable | null = null;
    let mo: MutationObserver | null = null;

    const mount = async () => {
      const monaco = await loadMonaco();
      if (disposed || !containerRef.current) return;
      syncMonacoTheme(monaco);

      let editor = diffEditorRef.current;
      if (editor && editor.getContainerDomNode()?.parentElement !== containerRef.current) {
        editor.dispose();
        editor = null;
        diffEditorRef.current = null;
      }
      if (!editor) {
        editor = monaco.editor.createDiffEditor(containerRef.current, {
          ...MONACO_DIFF_OPTIONS,
          renderSideBySide: viewMode === "split",
          hideUnchangedRegions: { enabled: false },
        });
        diffEditorRef.current = editor;
      } else {
        editor.updateOptions({
          renderSideBySide: viewMode === "split",
          renderOverviewRuler: true,
        });
      }

      const prevModels = editor.getModel();
      const lang = mapLanguageToMonaco(language, tab.path);
      const origModel = monaco.editor.createModel(pair.original, lang);
      const modModel = monaco.editor.createModel(pair.modified, lang);
      editor.setModel({ original: origModel, modified: modModel });
      prevModels?.original?.dispose();
      prevModels?.modified?.dispose();

      let revealed = false;
      const syncHunks = () => {
        const changes = editor?.getLineChanges() ?? [];
        const starts = changes.map((c) => Math.max(1, c.modifiedStartLineNumber || c.originalStartLineNumber || 1));
        setHunkLines(starts);
        setActiveHunkIdx(0);
        if (!revealed && editor) {
          revealed = true;
          const target = starts[0] ?? pair.revealLine;
          editor.getModifiedEditor().revealLineInCenter(target);
        }
      };
      diffSub = editor.onDidUpdateDiff(syncHunks);
      syncHunks();

      mo = new MutationObserver(() => syncMonacoTheme(monaco));
      mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "style", "class"] });
    };

    void mount();
    return () => {
      disposed = true;
      diffSub?.dispose();
      mo?.disconnect();
    };
  }, [loading, pair.original, pair.modified, pair.revealLine, language, tab.path, viewMode]);

  useEffect(() => {
    return () => {
      const models = diffEditorRef.current?.getModel();
      diffEditorRef.current?.dispose();
      models?.original?.dispose();
      models?.modified?.dispose();
      diffEditorRef.current = null;
    };
  }, []);

  const jumpHunk = (delta: number) => {
    if (hunkLines.length === 0) return;
    const nextIdx = (activeHunkIdx + delta + hunkLines.length) % hunkLines.length;
    setActiveHunkIdx(nextIdx);
    diffEditorRef.current?.getModifiedEditor().revealLineInCenter(hunkLines[nextIdx]);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-canvas">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-3 py-1.5 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />
          <span title={tab.path} className="truncate font-mono text-ink">
            {tab.path}
          </span>
          {tab.hostId !== "local" && (
            <span className="shrink-0 rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ok">
              {tab.hostId}
            </span>
          )}
          <span className="shrink-0 rounded border border-line bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
            {pair.mode === "full-file" ? t("Full-file diff") : t("Edit snippet diff")}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {hunkLines.length > 0 && (
            <div className="flex items-center gap-0.5 rounded-md border border-line bg-codebg px-1 py-0.5 font-mono text-[11px] text-ink-muted">
              <button type="button" title={t("Previous change")} onClick={() => jumpHunk(-1)} className="rounded p-0.5 hover:bg-surface-hover hover:text-ink">
                <ArrowUp className="h-3 w-3" />
              </button>
              <span className="px-1">{activeHunkIdx + 1}/{hunkLines.length}</span>
              <button type="button" title={t("Next change")} onClick={() => jumpHunk(1)} className="rounded p-0.5 hover:bg-surface-hover hover:text-ink">
                <ArrowDown className="h-3 w-3" />
              </button>
            </div>
          )}

          <div className="flex items-center overflow-hidden rounded-md border border-line bg-codebg text-[11px]">
            <button
              type="button"
              onClick={() => setViewMode("inline")}
              className={`inline-flex items-center gap-1 px-2 py-0.5 ${viewMode === "inline" ? "bg-accent-soft text-accent" : "text-ink-muted hover:text-ink"}`}
            >
              <Rows2 className="h-3 w-3" /> {t("Inline")}
            </button>
            <button
              type="button"
              onClick={() => setViewMode("split")}
              className={`inline-flex items-center gap-1 px-2 py-0.5 ${viewMode === "split" ? "bg-accent-soft text-accent" : "text-ink-muted hover:text-ink"}`}
            >
              <Columns2 className="h-3 w-3" /> {t("Split")}
            </button>
          </div>

          <button
            type="button"
            onClick={() => onOpenSourceFile(hunkLines[activeHunkIdx] ?? pair.revealLine)}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-codebg px-2 py-0.5 text-[11px] font-medium text-accent hover:bg-accent-soft"
          >
            <ExternalLink className="h-3 w-3" /> {t("Open File")}
          </button>
        </div>
      </div>

      {pair.note && (
        <div className="shrink-0 border-b border-warn/35 bg-warn/10 px-4 py-1.5 text-xs text-warn">
          {t(pair.note)}
        </div>
      )}
      {error && (
        <div className="shrink-0 border-b border-bad/40 bg-bad/10 px-4 py-1.5 text-xs text-bad">
          {error}
        </div>
      )}
      {loading && (
        <div className="p-6 text-sm text-ink-muted">{t("Loading {path}...", { path: tab.path })}</div>
      )}

      {!isJsdom && (
        <div ref={containerRef} className={!loading ? "min-h-0 flex-1 overflow-hidden" : "hidden"} />
      )}
      {!loading && isJsdom && (
        <pre className="nt-code min-h-0 flex-1 overflow-auto p-4 text-xs text-ink-secondary">
          {tab.diffPayload?.unifiedDiff || pair.modified}
        </pre>
      )}
    </div>
  );
}

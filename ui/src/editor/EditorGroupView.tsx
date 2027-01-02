import type * as MonacoNS from "monaco-editor";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileCode } from "lucide-react";
import { t, useLocale } from "../i18n";
import type { EditorGroup, EditorTab } from "../store/useWorkbenchStore";
import { useWorkbenchStore } from "../store/useWorkbenchStore";
import { apiFetch, apiUrl } from "../transport/apiClient";
import { EditorDiffView } from "./EditorDiffView";
import { EditorFallbackBody } from "./EditorFallbackBody";
import { EditorImagePreview } from "./EditorImagePreview";
import { EditorTabs } from "./EditorTabs";
import { EditorToolbar } from "./EditorToolbar";
import { InlineEditWidget } from "./InlineEditWidget";
import { MarkdownSplitPreview } from "./MarkdownSplitPreview";
import { loadMonaco, mapLanguageToMonaco, MONACO_EDITOR_OPTIONS, syncMonacoTheme } from "./monacoTheme";

type ViewMode = "source" | "preview";
const MARKDOWN_MODE_KEY = "nanotask.markdownFileMode";
const isJsdom = typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

function readMarkdownMode(): ViewMode {
  try {
    return window.localStorage.getItem(MARKDOWN_MODE_KEY) === "preview" ? "preview" : "source";
  } catch {
    return "source";
  }
}

export interface FilePayload {
  path: string;
  size: number;
  truncated: boolean;
  is_binary: boolean;
  is_image?: boolean;
  mime_type?: string;
  language: string;
  content: string;
}

const modelCache = new Map<string, MonacoNS.editor.ITextModel>();
const savedContentCache = new Map<string, string>();

interface Props {
  group: EditorGroup;
  isActiveGroup: boolean;
  canSplit: boolean;
  canCloseGroup: boolean;
  token: string;
  onAttachRange: (att: { kind: "file" | "range"; label: string; path: string; start_line?: number; end_line?: number; content?: string; line_count?: number }) => void;
  onFileSaved: () => void;
  onOpenChanges: () => void;
}

export function EditorGroupView({ group, isActiveGroup, canSplit, canCloseGroup, token, onAttachRange, onFileSaved, onOpenChanges }: Props) {
  useLocale();
  const setActiveTab = useWorkbenchStore((s) => s.setActiveTab);
  const openFileTab = useWorkbenchStore((s) => s.openFileTab);
  const closeTab = useWorkbenchStore((s) => s.closeTab);
  const setTabDirty = useWorkbenchStore((s) => s.setTabDirty);
  const splitEditorGroup = useWorkbenchStore((s) => s.splitEditorGroup);
  const closeEditorGroup = useWorkbenchStore((s) => s.closeEditorGroup);
  const setActiveGroupId = useWorkbenchStore((s) => s.setActiveGroupId);
  const setCursor = useWorkbenchStore((s) => s.setCursor);
  const inlineEditOpen = useWorkbenchStore((s) => s.inlineEditOpen);
  const setInlineEditOpen = useWorkbenchStore((s) => s.setInlineEditOpen);

  const activeTab: EditorTab | null = useMemo(
    () => group.tabs.find((tb) => tb.id === group.activeTabId) ?? group.tabs[0] ?? null,
    [group.tabs, group.activeTabId]
  );

  const hostId = activeTab?.hostId ?? "local";
  const filePath = activeTab?.path ?? "";

  const [file, setFile] = useState<FilePayload | null>(null);
  const [draft, setDraft] = useState("");
  const [editingFallback, setEditingFallback] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveToast, setSaveToast] = useState("");
  const [copied, setCopied] = useState(false);
  const [mode, setMode] = useState<ViewMode>(readMarkdownMode);
  const [selStart, setSelStart] = useState<number | null>(null);
  const [selEnd, setSelEnd] = useState<number | null>(null);

  const monacoContainerRef = useRef<HTMLDivElement | null>(null);
  const editorRef = useRef<MonacoNS.editor.IStandaloneCodeEditor | null>(null);
  const saveEditRef = useRef<() => Promise<void>>(async () => {});
  const quoteSelectionRef = useRef<() => void>(() => {});

  const isMarkdown = Boolean(!loading && file && !file.is_binary && /\.(md|markdown)$/i.test(filePath));
  const preview = isMarkdown && mode === "preview";

  const switchMode = (next: ViewMode) => {
    if (next === mode) return;
    setMode(next);
    setSelStart(null);
    setSelEnd(null);
    try {
      window.localStorage.setItem(MARKDOWN_MODE_KEY, next);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    if (!activeTab || !filePath || activeTab.kind === "diff") {
      setFile(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setEditingFallback(false);
    setSelStart(null);
    setSelEnd(null);

    apiFetch(
      `/api/workspace/file?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(filePath)}`,
      { token }
    )
      .then(async (resp) => {
        const data = (await resp.json()) as FilePayload & { error?: string };
        if (cancelled) return;
        if (!resp.ok) {
          setError(data.error || `HTTP ${resp.status}`);
          setFile(null);
          return;
        }
        setFile(data);
        const key = `${hostId}::${data.path}`;
        const cachedModel = modelCache.get(key);
        if (cachedModel && !cachedModel.isDisposed()) {
          setDraft(cachedModel.getValue());
        } else {
          savedContentCache.set(key, data.content);
          setDraft(data.content);
        }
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
  }, [activeTab?.id, hostId, filePath, token]);

  const saveEdit = useCallback(async () => {
    if (!file || !activeTab) return;
    const contentToSave = editorRef.current ? editorRef.current.getValue() : draft;
    setSaving(true);
    setError(null);
    try {
      const resp = await apiFetch("/api/workspace/file", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, path: file.path, content: contentToSave }),
      });
      const data = (await resp.json()) as { ok?: boolean; error?: string };
      if (!resp.ok || !data.ok) {
        setError(data.error || `Save failed (HTTP ${resp.status})`);
        return;
      }
      const key = `${hostId}::${file.path}`;
      savedContentCache.set(key, contentToSave);
      setFile({ ...file, content: contentToSave });
      setDraft(contentToSave);
      setEditingFallback(false);
      setTabDirty(activeTab.id, false);
      setSaveToast(t("Saved"));
      window.setTimeout(() => setSaveToast(""), 1800);
      onFileSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }, [file, activeTab, draft, hostId, token, setTabDirty, onFileSaved]);

  const quoteSelection = useCallback(() => {
    if (!file) return;
    const shortName = file.path.split("/").pop() || file.path;
    if (editorRef.current && !preview) {
      const sel = editorRef.current.getSelection();
      if (sel && !sel.isEmpty()) {
        const startLine = sel.startLineNumber;
        const endLine = sel.endLineNumber;
        const model = editorRef.current.getModel();
        const snippet = model
          ? model.getValueInRange({
              startLineNumber: startLine,
              startColumn: 1,
              endLineNumber: endLine,
              endColumn: model.getLineMaxColumn(endLine),
            })
          : "";
        onAttachRange({
          kind: "range",
          label: startLine === endLine ? `${shortName}:L${startLine}` : `${shortName}:L${startLine}-L${endLine}`,
          path: file.path,
          start_line: startLine,
          end_line: endLine,
          content: snippet,
          line_count: endLine - startLine + 1,
        });
        return;
      }
    }
    if (!preview && selStart !== null && selEnd !== null) {
      const minL = Math.min(selStart, selEnd);
      const maxL = Math.max(selStart, selEnd);
      const lines = (editorRef.current ? editorRef.current.getValue() : draft).split("\n");
      onAttachRange({
        kind: "range",
        label: minL === maxL ? `${shortName}:L${minL}` : `${shortName}:L${minL}-L${maxL}`,
        path: file.path,
        start_line: minL,
        end_line: maxL,
        content: lines.slice(minL - 1, maxL).join("\n"),
        line_count: maxL - minL + 1,
      });
      return;
    }
    const lineCount = (editorRef.current ? editorRef.current.getValue() : draft).split("\n").length;
    onAttachRange({ kind: "file", label: shortName, path: file.path, line_count: lineCount });
  }, [file, preview, selStart, selEnd, draft, onAttachRange]);

  useEffect(() => { saveEditRef.current = saveEdit; }, [saveEdit]);
  useEffect(() => { quoteSelectionRef.current = quoteSelection; }, [quoteSelection]);

  useEffect(() => {
    if (isJsdom || !monacoContainerRef.current || !file || file.is_binary || preview || activeTab?.kind === "diff") return;
    let disposed = false;
    let changeSub: MonacoNS.IDisposable | null = null;
    let cursorSub: MonacoNS.IDisposable | null = null;
    let mo: MutationObserver | null = null;

    void loadMonaco().then((monaco) => {
      if (disposed || !monacoContainerRef.current) return;
      syncMonacoTheme(monaco);

      let editor = editorRef.current;
      if (editor && editor.getDomNode()?.parentElement !== monacoContainerRef.current) {
        editor.dispose();
        editor = null;
        editorRef.current = null;
      }
      if (!editor) {
        editor = monaco.editor.create(monacoContainerRef.current, {
          ...MONACO_EDITOR_OPTIONS,
          readOnly: file.truncated,
        });
        editorRef.current = editor;
        editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => void saveEditRef.current());
        editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyL, () => quoteSelectionRef.current());
        editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyK, () => setInlineEditOpen(true));
      } else {
        editor.updateOptions({ readOnly: file.truncated });
      }

      const key = `${hostId}::${file.path}`;
      let model = modelCache.get(key);
      const monacoLang = mapLanguageToMonaco(file.language, file.path);
      if (!model || model.isDisposed()) {
        const uri = monaco.Uri.parse(`nanotask://${encodeURIComponent(hostId)}/${file.path.replace(/^\/+/, "")}`);
        model = monaco.editor.getModel(uri) ?? monaco.editor.createModel(file.content, monacoLang, uri);
        modelCache.set(key, model);
        savedContentCache.set(key, file.content);
      } else if (model.getLanguageId() !== monacoLang) {
        monaco.editor.setModelLanguage(model, monacoLang);
      }

      editor.setModel(model);
      if (activeTab?.revealLine) {
        editor.revealLineInCenter(activeTab.revealLine);
        editor.setPosition({ lineNumber: activeTab.revealLine, column: activeTab.revealColumn ?? 1 });
        editor.focus();
      }

      changeSub = model.onDidChangeContent(() => {
        const val = model!.getValue();
        setDraft(val);
        if (activeTab) setTabDirty(activeTab.id, val !== (savedContentCache.get(key) ?? file.content));
      });
      cursorSub = editor.onDidChangeCursorPosition((ev) => {
        setCursor({ line: ev.position.lineNumber, column: ev.position.column, language: monacoLang });
      });
      mo = new MutationObserver(() => syncMonacoTheme(monaco));
      mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "style", "class"] });
    });

    return () => {
      disposed = true;
      changeSub?.dispose();
      cursorSub?.dispose();
      mo?.disconnect();
    };
  }, [file, preview, hostId, activeTab?.id, activeTab?.revealLine, activeTab?.revealColumn, setTabDirty, setCursor, setInlineEditOpen]);

  useEffect(() => {
    if (!isActiveGroup) return;
    const onSaveMenu = () => void saveEditRef.current();
    window.addEventListener("nanotask:saveActiveEditor", onSaveMenu);
    return () => window.removeEventListener("nanotask:saveActiveEditor", onSaveMenu);
  }, [isActiveGroup]);

  useEffect(() => () => { editorRef.current?.dispose(); editorRef.current = null; }, []);

  useEffect(() => {
    if (!file || file.is_binary || loading || (editingFallback && !preview)) return;
    if (!isJsdom && !preview) return;
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "l") {
        ev.preventDefault();
        quoteSelection();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [file, editingFallback, loading, preview, quoteSelection]);

  if (!activeTab) {
    return (
      <div className="flex h-full min-h-0 flex-1 items-center justify-center bg-canvas p-8 text-center">
        <div className="max-w-md space-y-2 rounded-2xl border border-dashed border-line-strong bg-surface/40 p-8">
          <FileCode className="mx-auto h-8 w-8 text-accent" />
          <div className="text-base font-semibold text-ink">{t("Workspace File Viewer & Editor")}</div>
          <p className="text-sm text-ink-muted">
            {t("Select any file from the left tree (Local or SSH) to edit in Monaco, press Ctrl+P to Quick Open, or Ctrl+K for inline AI edits.")}
          </p>
        </div>
      </div>
    );
  }

  const rangeMin = !preview && selStart !== null && selEnd !== null ? Math.min(selStart, selEnd) : null;
  const rangeMax = !preview && selStart !== null && selEnd !== null ? Math.max(selStart, selEnd) : null;

  const applyInlineEdit = (replacement: string) => {
    const ed = editorRef.current;
    const sel = ed?.getSelection();
    const m = ed?.getModel();
    if (ed && m) {
      ed.executeEdits("nanotask-inline-edit", [{ range: sel && !sel.isEmpty() ? sel : m.getFullModelRange(), text: replacement }]);
      setDraft(m.getValue());
    } else {
      setDraft(replacement);
    }
    setTabDirty(activeTab!.id, true);
    setInlineEditOpen(false);
  };

  const inlineSelectionText = (() => {
    const ed = editorRef.current;
    const sel = ed?.getSelection();
    const m = ed?.getModel();
    return sel && !sel.isEmpty() && m ? m.getValueInRange(sel) : "";
  })();

  return (
    <div onMouseDown={() => setActiveGroupId(group.id)} className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-canvas">
      <EditorTabs
        tabs={group.tabs} activeTabId={activeTab.id} isActiveGroup={isActiveGroup}
        canSplit={canSplit} canCloseGroup={canCloseGroup}
        onSelectTab={(id) => setActiveTab(group.id, id)} onCloseTab={(id) => closeTab(group.id, id)}
        onSplitGroup={splitEditorGroup} onCloseGroup={() => closeEditorGroup(group.id)}
      />
      {activeTab.kind === "diff" ? (
        <EditorDiffView
          tab={activeTab} token={token}
          onOpenSourceFile={(line) => openFileTab({ hostId: activeTab.hostId, path: activeTab.path, kind: "file", line })}
        />
      ) : (
        <>
          <EditorToolbar
            filePath={filePath} language={file?.language}
            dirty={Boolean(activeTab.dirty || (editingFallback && draft !== file?.content))}
            saveToast={saveToast} isMarkdown={isMarkdown} mode={mode} loading={loading}
            hasBinary={Boolean(file?.is_binary)} hasFile={Boolean(file)} truncated={Boolean(file?.truncated)}
            rangeMin={rangeMin} rangeMax={rangeMax} saving={saving} copied={copied} isJsdom={isJsdom}
            editingFallback={editingFallback} onSwitchMode={switchMode} onQuoteSelection={quoteSelection}
            onOpenInlineEdit={() => setInlineEditOpen(true)} onSave={() => void saveEdit()} onOpenChanges={onOpenChanges}
            onCopyPath={() => { if (!file) return; void navigator.clipboard?.writeText(file.path); setCopied(true); window.setTimeout(() => setCopied(false), 1200); }}
            onStartFallbackEdit={() => setEditingFallback(true)}
            onCancelFallbackEdit={() => { setDraft(file?.content ?? ""); setEditingFallback(false); }}
          />
          {error && <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">{error}</div>}
          {isActiveGroup && file && !file.is_binary && !file.truncated && !preview && (
            <InlineEditWidget
              open={inlineEditOpen} hostId={hostId} filePath={file.path}
              content={editorRef.current ? editorRef.current.getValue() : draft}
              selection={inlineSelectionText}
              startLine={editorRef.current?.getSelection()?.startLineNumber ?? rangeMin ?? 1}
              endLine={editorRef.current?.getSelection()?.endLineNumber ?? rangeMax ?? draft.split("\n").length}
              token={token} onClose={() => setInlineEditOpen(false)} onAccept={applyInlineEdit}
            />
          )}
          {loading && <div className="p-6 text-sm text-ink-muted">{t("Loading {path}...", { path: filePath })}</div>}
          {!loading && file?.is_image && (
            <EditorImagePreview
              src={apiUrl(`/api/workspace/raw?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(file.path)}${token ? `&token=${encodeURIComponent(token)}` : ""}`)}
              filePath={file.path} hostId={hostId} size={file.size} mimeType={file.mime_type}
            />
          )}
          {!loading && file?.is_binary && !file?.is_image && (
            <div className="p-6 text-sm text-ink-muted">{t("Binary file ({size} bytes) cannot be rendered as UTF-8 text.", { size: file.size.toLocaleString() })}</div>
          )}
          {!loading && file && !file.is_binary && file.truncated && (
            <div className="shrink-0 border-b border-warn/35 bg-warn/10 px-4 py-1.5 text-xs text-warn">{t("Only part of this file was loaded (read-only).")}</div>
          )}
          {preview && file && <MarkdownSplitPreview content={draft} />}
          {!isJsdom && <div ref={monacoContainerRef} className={!loading && file && !file.is_binary && !preview ? "min-h-0 flex-1 overflow-hidden" : "hidden"} />}
          {!loading && file && !file.is_binary && !preview && isJsdom && (
            <EditorFallbackBody
              editingFallback={editingFallback} draft={draft} rangeMin={rangeMin} rangeMax={rangeMax}
              onChangeDraft={setDraft}
              onSelectLine={(lineNo, shift) => { if (shift && selStart !== null) setSelEnd(lineNo); else { setSelStart(lineNo); setSelEnd(lineNo); } }}
            />
          )}
        </>
      )}
    </div>
  );
}

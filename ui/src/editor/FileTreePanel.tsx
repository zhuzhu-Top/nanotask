import { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  FileCode,
  FilePlus,
  Folder,
  FolderOpen,
  FolderPlus,
  Plus,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { t } from "../i18n";
import { NT_DRAG_MIME, type TreeEntry } from "../shared/workspaceTypes";
import { apiFetch, apiJson } from "../transport/apiClient";

export { NT_DRAG_MIME, type TreeEntry };

type PendingAction =
  | { kind: "new_file"; baseDir: string; value: string }
  | { kind: "new_folder"; baseDir: string; value: string }
  | { kind: "rename"; entry: TreeEntry; value: string }
  | { kind: "delete"; entry: TreeEntry };

interface Props {
  hostId: string;
  workspace: string;
  token: string;
  selectedPath: string;
  refreshNonce: number;
  onSwitchFolder: () => void;
  onSelectFile: (path: string) => void;
  onAttachEntry?: (entry: TreeEntry) => void;
}

function statusBadgeClass(status: string): string {
  if (status === "M") return "text-warn";
  if (status === "A" || status === "?") return "text-ok";
  if (status === "D") return "text-bad";
  return "text-ink-muted";
}

export function FileTreePanel({
  hostId,
  workspace,
  token,
  selectedPath,
  refreshNonce,
  onSwitchFolder,
  onSelectFile,
  onAttachEntry,
}: Props) {
  const [childrenByDir, setChildrenByDir] = useState<Record<string, TreeEntry[]>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ ".": true });
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [menu, setMenu] = useState<{ x: number; y: number; entry: TreeEntry | null } | null>(null);
  const [pending, setPending] = useState<PendingAction | null>(null);

  const loadDir = useCallback(
    async (dirPath: string) => {
      setLoading((prev) => ({ ...prev, [dirPath]: true }));
      setError(null);
      try {
        const resp = await apiFetch(
          `/api/workspace/tree?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(dirPath)}`,
          { token }
        );
        const data = (await resp.json()) as { entries?: TreeEntry[]; error?: string };
        if (!resp.ok) {
          setError(data.error || `HTTP ${resp.status}`);
          return;
        }
        setChildrenByDir((prev) => ({ ...prev, [dirPath]: data.entries ?? [] }));
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading((prev) => ({ ...prev, [dirPath]: false }));
      }
    },
    [hostId, token]
  );

  const refreshTree = useCallback(() => {
    setChildrenByDir({});
    setExpanded({ ".": true });
    void loadDir(".");
  }, [loadDir]);

  useEffect(() => {
    refreshTree();
  }, [hostId, workspace, refreshNonce, refreshTree]);

  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [menu]);

  const toggleDir = (dirPath: string) => {
    const nextOpen = !expanded[dirPath];
    setExpanded((prev) => ({ ...prev, [dirPath]: nextOpen }));
    if (nextOpen && !childrenByDir[dirPath]) void loadDir(dirPath);
  };

  const parentDirOf = (entry: TreeEntry | null) => {
    if (!entry) return ".";
    if (entry.is_dir) return entry.path;
    const idx = entry.path.lastIndexOf("/");
    return idx >= 0 ? entry.path.slice(0, idx) : ".";
  };

  const submitPending = async () => {
    if (!pending) return;
    setError(null);
    try {
      if (pending.kind === "new_file") {
        const name = pending.value.trim();
        if (!name) return;
        const relPath = pending.baseDir === "." ? name : `${pending.baseDir}/${name}`;
        await apiJson("/api/workspace/file", {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: hostId, path: relPath, content: "" }),
        });
        setPending(null);
        refreshTree();
        onSelectFile(relPath);
      } else if (pending.kind === "new_folder") {
        const name = pending.value.trim();
        if (!name) return;
        const relPath = pending.baseDir === "." ? name : `${pending.baseDir}/${name}`;
        await apiJson("/api/workspace/mkdir", {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: hostId, path: relPath }),
        });
        setPending(null);
        refreshTree();
      } else if (pending.kind === "rename") {
        const dst = pending.value.trim();
        if (!dst || dst === pending.entry.path) {
          setPending(null);
          return;
        }
        await apiJson("/api/workspace/rename", {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: hostId, src: pending.entry.path, dst }),
        });
        setPending(null);
        refreshTree();
      } else if (pending.kind === "delete") {
        await apiJson("/api/workspace/delete", {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            host_id: hostId,
            path: pending.entry.path,
            recursive: pending.entry.is_dir,
          }),
        });
        setPending(null);
        refreshTree();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const query = filter.trim().toLowerCase();

  const renderEntries = (dirPath: string, depth: number): React.ReactNode => {
    const entries = childrenByDir[dirPath] ?? [];
    return entries
      .filter((e) => !query || e.is_dir || e.path.toLowerCase().includes(query))
      .map((entry) => {
        const isOpen = Boolean(expanded[entry.path]);
        const isSelected = !entry.is_dir && entry.path === selectedPath;
        return (
          <div key={entry.path}>
            <div
              draggable
              onDragStart={(e) => {
                e.dataTransfer.setData(NT_DRAG_MIME, JSON.stringify(entry));
                e.dataTransfer.setData("text/plain", entry.path);
                e.dataTransfer.effectAllowed = "copy";
              }}
              onContextMenu={(e) => {
                e.preventDefault();
                setMenu({ x: e.clientX, y: e.clientY, entry });
              }}
              style={{ paddingLeft: `${8 + depth * 14}px` }}
              className={`group flex w-full items-center justify-between rounded-lg py-1 pr-1.5 text-left text-xs transition ${
                isSelected
                  ? "bg-accent-soft font-medium text-ink ring-1 ring-accent/40"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              <button
                type="button"
                onClick={() => (entry.is_dir ? toggleDir(entry.path) : onSelectFile(entry.path))}
                className="flex min-w-0 flex-1 items-center gap-1.5 py-0.5 text-left"
              >
                {entry.is_dir ? (
                  <>
                    {isOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    )}
                    {isOpen ? (
                      <FolderOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
                    ) : (
                      <Folder className="h-3.5 w-3.5 shrink-0 text-accent/80" />
                    )}
                  </>
                ) : (
                  <>
                    <span className="w-3.5 shrink-0" />
                    <FileCode className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                  </>
                )}
                <span className="truncate font-mono">{entry.name}</span>
              </button>
              <div className="ml-1 flex shrink-0 items-center gap-1">
                {onAttachEntry && (
                  <button
                    type="button"
                    title={`Attach ${entry.path} to AI chat (or drag into composer)`}
                    onClick={() => onAttachEntry(entry)}
                    className="rounded p-0.5 text-ink-muted opacity-0 transition hover:bg-surface hover:text-accent group-hover:opacity-100"
                  >
                    <Plus className="h-3.5 w-3.5" />
                  </button>
                )}
                {entry.git_status && (
                  <span className={`font-mono text-[11px] font-bold ${statusBadgeClass(entry.git_status)}`}>
                    {entry.git_status}
                  </span>
                )}
              </div>
            </div>
            {entry.is_dir && isOpen && renderEntries(entry.path, depth + 1)}
          </div>
        );
      });
  };

  return (
    <div className="relative flex h-full min-h-0 flex-col gap-2">
      <button
        type="button"
        onClick={onSwitchFolder}
        className="flex w-full items-center gap-2 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
      >
        <FolderOpen aria-hidden="true" className="h-4 w-4 text-accent" /> {t("Switch Folder")}
      </button>
      <div className="flex items-center gap-1">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-muted" />
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={t("Filter files...")}
            className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-8 pr-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
        </div>
        <button
          type="button"
          title={t("New File")}
          onClick={() => setPending({ kind: "new_file", baseDir: ".", value: "" })}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <FilePlus className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          title={t("New Folder")}
          onClick={() => setPending({ kind: "new_folder", baseDir: ".", value: "" })}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <FolderPlus className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          title={t("Refresh workspace tree")}
          onClick={() => void loadDir(".")}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading["."] ? "animate-spin" : ""}`} />
        </button>
      </div>

      {pending && (
        <div className="space-y-1.5 rounded-lg border border-accent/50 bg-surface p-2 text-xs">
          {pending.kind === "delete" ? (
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-ink">
                {t("Delete")} <code className="font-mono text-bad">{pending.entry.name}</code>?
              </span>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => void submitPending()}
                  className="rounded bg-bad px-2 py-0.5 font-semibold text-white"
                >
                  {t("Delete")}
                </button>
                <button
                  type="button"
                  onClick={() => setPending(null)}
                  className="rounded border border-line px-1.5 py-0.5 text-ink-muted"
                >
                  {t("Cancel")}
                </button>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-1">
              <input
                autoFocus
                value={pending.value}
                onChange={(e) => setPending({ ...pending, value: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void submitPending();
                  else if (e.key === "Escape") setPending(null);
                }}
                placeholder={
                  pending.kind === "new_file"
                    ? t("New file name...")
                    : pending.kind === "new_folder"
                      ? t("New folder name...")
                      : t("Rename path...")
                }
                className="min-w-0 flex-1 rounded border border-line-strong bg-canvas px-2 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void submitPending()}
                className="rounded bg-accent p-1 text-accent-ink hover:bg-accent-hover"
              >
                <Check className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setPending(null)}
                className="rounded border border-line p-1 text-ink-muted hover:text-ink"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-xs text-bad">{error}</div>
      )}

      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
        {renderEntries(".", 0)}
        {!loading["."] && (childrenByDir["."] ?? []).length === 0 && !error && (
          <div className="px-2 py-4 text-center text-xs text-ink-muted">{t("Empty directory")}</div>
        )}
      </div>

      {menu && (
        <div
          style={{ left: menu.x, top: menu.y }}
          onClick={(e) => e.stopPropagation()}
          className="fixed z-50 w-44 rounded-xl border border-line-strong bg-surface p-1 text-xs shadow-2xl"
        >
          <button
            type="button"
            onClick={() => {
              const baseDir = parentDirOf(menu.entry);
              setMenu(null);
              setPending({ kind: "new_file", baseDir, value: "" });
            }}
            className="block w-full rounded-lg px-2.5 py-1.5 text-left text-ink hover:bg-surface-hover"
          >
            {t("New File...")}
          </button>
          <button
            type="button"
            onClick={() => {
              const baseDir = parentDirOf(menu.entry);
              setMenu(null);
              setPending({ kind: "new_folder", baseDir, value: "" });
            }}
            className="block w-full rounded-lg px-2.5 py-1.5 text-left text-ink hover:bg-surface-hover"
          >
            {t("New Folder...")}
          </button>
          {menu.entry && (
            <>
              <div className="my-1 border-t border-line" />
              <button
                type="button"
                onClick={() => {
                  const entry = menu.entry!;
                  setMenu(null);
                  setPending({ kind: "rename", entry, value: entry.path });
                }}
                className="block w-full rounded-lg px-2.5 py-1.5 text-left text-ink hover:bg-surface-hover"
              >
                {t("Rename / Move...")}
              </button>
              <button
                type="button"
                onClick={() => {
                  const entry = menu.entry!;
                  setMenu(null);
                  setPending({ kind: "delete", entry });
                }}
                className="block w-full rounded-lg px-2.5 py-1.5 text-left text-bad hover:bg-bad/10"
              >
                {t("Delete")}
              </button>
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(menu.entry!.path);
                  setMenu(null);
                }}
                className="block w-full rounded-lg px-2.5 py-1.5 text-left text-ink-secondary hover:bg-surface-hover"
              >
                {t("Copy Relative Path")}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

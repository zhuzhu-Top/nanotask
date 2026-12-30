import { useCallback, useEffect, useState } from "react";
import { FolderGit2, Plus, Trash2 } from "lucide-react";
import { t } from "../i18n";
import { apiJson } from "../transport/apiClient";

export interface WorktreeItem {
  path: string;
  branch?: string;
  head?: string;
}

interface Props {
  hostId: string;
  token: string;
  refreshNonce: number;
  onSwitchWorkspace: (path: string) => void;
}

export function WorktreePanel({ hostId, token, refreshNonce, onSwitchWorkspace }: Props) {
  const [worktrees, setWorktrees] = useState<WorktreeItem[]>([]);
  const [creating, setCreating] = useState(false);
  const [branchDraft, setBranchDraft] = useState("");
  const [pathDraft, setPathDraft] = useState("");
  const [error, setError] = useState("");

  const loadWorktrees = useCallback(async () => {
    try {
      const data = await apiJson<{ worktrees: WorktreeItem[] }>(
        `/api/git/worktrees?host_id=${encodeURIComponent(hostId)}`,
        { token }
      );
      setWorktrees(data.worktrees);
    } catch {
      setWorktrees([]);
    }
  }, [hostId, token]);

  useEffect(() => {
    void loadWorktrees();
  }, [loadWorktrees, refreshNonce]);

  const addWorktree = async () => {
    if (!branchDraft.trim() || !pathDraft.trim()) return;
    setError("");
    try {
      await apiJson("/api/git/worktrees", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, branch: branchDraft.trim(), path: pathDraft.trim() }),
      });
      setBranchDraft("");
      setPathDraft("");
      setCreating(false);
      await loadWorktrees();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const removeWorktree = async (wtPath: string) => {
    setError("");
    try {
      await apiJson("/api/git/worktrees", {
        method: "DELETE",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, path: wt_path_fix(wtPath) }),
      });
      await loadWorktrees();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="space-y-1.5 border-t border-line pt-2 text-xs">
      <div className="flex items-center justify-between px-1">
        <span className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
          <FolderGit2 className="h-3.5 w-3.5 text-accent" />
          {t("Worktrees")} ({worktrees.length})
        </span>
        <button
          type="button"
          onClick={() => setCreating((v) => !v)}
          className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <Plus className="h-3 w-3" /> {t("New")}
        </button>
      </div>

      {creating && (
        <div className="space-y-1.5 rounded-lg border border-line bg-canvas p-2">
          <input
            value={branchDraft}
            onChange={(e) => setBranchDraft(e.target.value)}
            placeholder="feat/my-branch"
            className="w-full rounded border border-line bg-surface px-2 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
          />
          <input
            value={pathDraft}
            onChange={(e) => setPathDraft(e.target.value)}
            placeholder="../wt-my-branch"
            className="w-full rounded border border-line bg-surface px-2 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void addWorktree()}
            className="w-full rounded bg-accent py-1 font-semibold text-accent-ink hover:bg-accent-hover"
          >
            {t("Create Worktree")}
          </button>
        </div>
      )}

      {error && <div className="rounded bg-bad/10 px-2 py-1 text-[11px] text-bad">{error}</div>}

      <div className="space-y-1">
        {worktrees.map((wt, idx) => (
          <div
            key={wt.path}
            className="group flex items-center justify-between gap-1 rounded-lg bg-canvas/70 px-2 py-1.5"
          >
            <button
              type="button"
              onClick={() => onSwitchWorkspace(wt.path)}
              title={`Open worktree ${wt.path}`}
              className="min-w-0 flex-1 text-left hover:text-accent"
            >
              <div className="truncate font-mono font-medium text-ink">{wt.branch || wt.head || "detached"}</div>
              <div className="truncate font-mono text-[10px] text-ink-muted">{wt.path}</div>
            </button>
            {idx > 0 && (
              <button
                type="button"
                title={t("Remove worktree")}
                onClick={() => void removeWorktree(wt.path)}
                className="rounded p-1 text-ink-muted opacity-0 hover:text-bad group-hover:opacity-100"
              >
                <Trash2 className="h-3 w-3" />
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function wt_path_fix(p: string): string {
  return p;
}

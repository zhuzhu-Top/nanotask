import { useCallback, useEffect, useState } from "react";
import { Check, ChevronDown, ChevronRight, GitBranch, GitCommit, Minus, Plus, RefreshCw } from "lucide-react";
import { t } from "../i18n";
import { Select } from "../shared/Select";
import { apiJson } from "../transport/apiClient";
import { WorktreePanel } from "./WorktreePanel";

interface GitEntry {
  path: string;
  status: string;
}

interface BranchInfo {
  name: string;
  current: boolean;
}

interface CommitInfo {
  hash: string;
  short_hash: string;
  author: string;
  date: string;
  subject: string;
}

interface Props {
  hostId: string;
  token: string;
  refreshNonce: number;
  onOpenFile: (path: string) => void;
  onSwitchWorkspace: (path: string) => void;
  onGitChanged: () => void;
}

export function SourceControlPanel({
  hostId,
  token,
  refreshNonce,
  onOpenFile,
  onSwitchWorkspace,
  onGitChanged,
}: Props) {
  const [isGitRepo, setIsGitRepo] = useState(true);
  const [branch, setBranch] = useState("");
  const [staged, setStaged] = useState<GitEntry[]>([]);
  const [unstaged, setUnstaged] = useState<GitEntry[]>([]);
  const [untracked, setUntracked] = useState<GitEntry[]>([]);
  const [branches, setBranches] = useState<BranchInfo[]>([]);
  const [commits, setCommits] = useState<CommitInfo[]>([]);
  const [showLog, setShowLog] = useState(false);
  const [commitMsg, setCommitMsg] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const st = await apiJson<{
        is_git_repo: boolean;
        branch: string;
        staged: GitEntry[];
        unstaged: GitEntry[];
        untracked: GitEntry[];
      }>(`/api/git/status?host_id=${encodeURIComponent(hostId)}`, { token });
      setIsGitRepo(st.is_git_repo);
      setBranch(st.branch);
      setStaged(st.staged);
      setUnstaged(st.unstaged);
      setUntracked(st.untracked);
      if (st.is_git_repo) {
        const [br, lg] = await Promise.all([
          apiJson<{ branches: BranchInfo[] }>(`/api/git/branches?host_id=${encodeURIComponent(hostId)}`, { token }),
          apiJson<{ commits: CommitInfo[] }>(`/api/git/log?host_id=${encodeURIComponent(hostId)}&limit=20`, { token }),
        ]);
        setBranches(br.branches);
        setCommits(lg.commits);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [hostId, token]);

  useEffect(() => {
    void loadAll();
  }, [loadAll, refreshNonce]);

  const stagePaths = async (paths: string[]) => {
    setError("");
    try {
      await apiJson("/api/git/stage", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, paths }),
      });
      await loadAll();
      onGitChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const unstagePaths = async (paths: string[]) => {
    setError("");
    try {
      await apiJson("/api/git/unstage", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, paths }),
      });
      await loadAll();
      onGitChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const commit = async () => {
    const clean = commitMsg.trim();
    if (!clean) return;
    setError("");
    try {
      await apiJson("/api/git/commit", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, message: clean }),
      });
      setCommitMsg("");
      await loadAll();
      onGitChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const checkoutBranch = async (nextBranch: string) => {
    if (!nextBranch) return;
    setError("");
    try {
      await apiJson("/api/git/checkout", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host_id: hostId, branch: nextBranch }),
      });
      await loadAll();
      onGitChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  if (!isGitRepo) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong p-4 text-center text-xs text-ink-muted">
        {t("Workspace is not a Git repository.")}
      </div>
    );
  }

  const workingChanges = [...unstaged, ...untracked];

  return (
    <div className="flex h-full min-h-0 flex-col gap-2.5 overflow-y-auto pr-0.5 text-xs">
      <div className="flex items-center gap-1.5">
        <GitBranch className="h-3.5 w-3.5 shrink-0 text-accent" />
        <Select
          ariaLabel={t("Active branch")}
          value={branch}
          options={branches.map((b) => ({ value: b.name, label: b.name }))}
          onChange={(next) => void checkoutBranch(next)}
          className="min-w-0 flex-1"
          buttonClassName="flex w-full items-center justify-between gap-1.5 rounded-lg border border-line bg-canvas px-2 py-1 text-left font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          title={t("Refresh Git status")}
          onClick={() => void loadAll()}
          className="rounded-lg border border-line p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      <div className="space-y-1.5">
        <textarea
          rows={2}
          value={commitMsg}
          onChange={(e) => setCommitMsg(e.target.value)}
          placeholder={t("Commit message (Ctrl+Enter to commit)")}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              void commit();
            }
          }}
          className="w-full resize-none rounded-lg border border-line bg-canvas p-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          disabled={!commitMsg.trim() || staged.length === 0}
          onClick={() => void commit()}
          className="inline-flex w-full items-center justify-center gap-1 rounded-lg bg-accent py-1.5 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-45"
        >
          <Check className="h-3.5 w-3.5" /> {t("Commit Staged")} ({staged.length})
        </button>
      </div>

      {error && <div className="rounded-lg border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-bad">{error}</div>}

      <div className="space-y-1">
        <div className="flex items-center justify-between px-1">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
            {t("Staged Changes")} ({staged.length})
          </span>
          {staged.length > 0 && (
            <button
              type="button"
              onClick={() => void unstagePaths([])}
              className="rounded px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              {t("Unstage All")}
            </button>
          )}
        </div>
        {staged.map((f) => (
          <div key={`st:${f.path}`} className="group flex items-center justify-between rounded-lg px-2 py-1 hover:bg-surface-hover">
            <button type="button" onClick={() => onOpenFile(f.path)} className="flex min-w-0 flex-1 items-center gap-1.5 text-left">
              <span className="font-mono font-bold text-ok">{f.status}</span>
              <span className="truncate font-mono text-ink">{f.path}</span>
            </button>
            <button type="button" title={t("Unstage")} onClick={() => void unstagePaths([f.path])} className="rounded p-0.5 text-ink-muted hover:text-ink">
              <Minus className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      <div className="space-y-1">
        <div className="flex items-center justify-between px-1">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
            {t("Changes")} ({workingChanges.length})
          </span>
          {workingChanges.length > 0 && (
            <button
              type="button"
              onClick={() => void stagePaths([])}
              className="rounded px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              {t("Stage All")}
            </button>
          )}
        </div>
        {workingChanges.map((f) => (
          <div key={`wk:${f.path}`} className="group flex items-center justify-between rounded-lg px-2 py-1 hover:bg-surface-hover">
            <button type="button" onClick={() => onOpenFile(f.path)} className="flex min-w-0 flex-1 items-center gap-1.5 text-left">
              <span className={`font-mono font-bold ${f.status === "D" ? "text-bad" : f.status === "?" ? "text-ok" : "text-warn"}`}>{f.status}</span>
              <span className="truncate font-mono text-ink">{f.path}</span>
            </button>
            <button type="button" title={t("Stage")} onClick={() => void stagePaths([f.path])} className="rounded p-0.5 text-ink-muted hover:text-ok">
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      <div className="border-t border-line pt-2">
        <button
          type="button"
          onClick={() => setShowLog((v) => !v)}
          className="flex w-full items-center gap-1 px-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted hover:text-ink"
        >
          {showLog ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          <GitCommit className="h-3.5 w-3.5 text-accent" />
          {t("Commits")} ({commits.length})
        </button>
        {showLog && (
          <div className="mt-1.5 space-y-1">
            {commits.map((c) => (
              <div key={c.hash} className="rounded-lg bg-canvas/70 px-2 py-1">
                <div className="truncate font-medium text-ink">{c.subject}</div>
                <div className="font-mono text-[10px] text-ink-muted">
                  {c.short_hash} · {c.author} · {c.date}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <WorktreePanel
        hostId={hostId}
        token={token}
        refreshNonce={refreshNonce}
        onSwitchWorkspace={onSwitchWorkspace}
      />
    </div>
  );
}

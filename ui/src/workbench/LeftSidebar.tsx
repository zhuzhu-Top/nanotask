import { useState } from "react";
import { FolderTree, Layers, MessageSquarePlus, Pencil, Search, Settings, Sparkles, Trash2, X } from "lucide-react";
import { FileTreePanel } from "../editor/FileTreePanel";
import type { HostView, RunSummary, ThreadView } from "../generated/protocol";
import { SourceControlPanel } from "../git/SourceControlPanel";
import { t } from "../i18n";
import type { TreeEntry } from "../shared/workspaceTypes";
import type { SidebarView } from "../store/useWorkbenchStore";
import { GlobalSearchPanel } from "./GlobalSearchPanel";
import { HostSwitcher, type UpsertSSHHostPayload } from "./HostSwitcher";

interface Props {
  sidebarView: SidebarView;
  connectionState: string;
  hosts: HostView[];
  activeHostId: string;
  activeWorkspace: string;
  threads: ThreadView[];
  activeThreadId: string;
  runs: Record<string, RunSummary>;
  selectedFilePath: string;
  token: string;
  refreshNonce: number;
  backendDisplayLabel: string;
  backendSubtitle: string;
  backendHealthy: boolean;
  onChangeView: (view: SidebarView) => void;
  onCloseMobile: () => void;
  onSwitchFolder: () => void;
  onSelectFile: (path: string, line?: number) => void;
  onAttachEntry: (entry: TreeEntry) => void;
  onSelectHost: (hostId: string) => void;
  onTestHost: (hostId: string) => void;
  onBrowseWorkspace: (hostId: string, path: string) => void;
  onConfigureWorkspace: (hostId: string, workspace: string) => void;
  onUpsertSSHHost: (payload: UpsertSSHHostPayload) => void;
  onDeleteHost: (hostId: string) => void;
  onCreateThread: () => void;
  onSelectThread: (threadId: string) => void;
  onRenameThread: (threadId: string, title: string) => void;
  onDeleteThread: (threadId: string) => void;
  onOpenSettings: () => void;
  onRefreshWorkspace: () => void;
}

export function LeftSidebar({
  sidebarView,
  connectionState,
  hosts,
  activeHostId,
  activeWorkspace,
  threads,
  activeThreadId,
  runs,
  selectedFilePath,
  token,
  refreshNonce,
  backendDisplayLabel,
  backendSubtitle,
  backendHealthy,
  onChangeView,
  onCloseMobile,
  onSwitchFolder,
  onSelectFile,
  onAttachEntry,
  onSelectHost,
  onTestHost,
  onBrowseWorkspace,
  onConfigureWorkspace,
  onUpsertSSHHost,
  onDeleteHost,
  onCreateThread,
  onSelectThread,
  onRenameThread,
  onDeleteThread,
  onOpenSettings,
  onRefreshWorkspace,
}: Props) {
  const [sessionFilter, setSessionFilter] = useState("");
  const [renamingThreadId, setRenamingThreadId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-sidebar p-3 text-ink">
      <div className="mb-3 flex items-center justify-between px-1">
        <span className="flex items-center gap-2 text-base font-semibold tracking-tight">
          <Sparkles className="h-4 w-4 text-accent" />
          {t("NanoTask V2")}
        </span>
        <div className="flex items-center gap-1.5">
          <span
            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
              connectionState === "connected" || connectionState === "fixture"
                ? "bg-ok/15 text-ok"
                : "bg-warn/15 text-warn"
            }`}
          >
            {t(connectionState)}
          </span>
          <button
            type="button"
            onClick={onCloseMobile}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover md:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="mb-3 grid grid-cols-2 gap-1 rounded-xl border border-line bg-canvas p-1 text-xs">
        <button
          type="button"
          onClick={() => onChangeView("files")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 font-medium transition ${
            sidebarView === "files" ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
          }`}
        >
          <FolderTree className="h-3.5 w-3.5" /> {t("Files")}
        </button>
        <button
          type="button"
          onClick={() => onChangeView("sessions")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 font-medium transition ${
            sidebarView === "sessions" ? "bg-surface text-ink shadow-xs" : "text-ink-muted hover:text-ink"
          }`}
        >
          <Layers className="h-3.5 w-3.5" /> {t("Sessions")} ({threads.length})
        </button>
      </div>

      {sidebarView === "files" && (
        <div className="min-h-0 flex-1">
          <FileTreePanel
            hostId={activeHostId}
            workspace={activeWorkspace}
            token={token}
            selectedPath={selectedFilePath}
            refreshNonce={refreshNonce}
            onSwitchFolder={onSwitchFolder}
            onSelectFile={(p) => onSelectFile(p)}
            onAttachEntry={onAttachEntry}
          />
        </div>
      )}

      {sidebarView === "search" && (
        <div className="min-h-0 flex-1">
          <GlobalSearchPanel
            hostId={activeHostId}
            token={token}
            onJumpToFile={(p, line) => onSelectFile(p, line)}
            onReplaced={onRefreshWorkspace}
          />
        </div>
      )}

      {sidebarView === "git" && (
        <div className="min-h-0 flex-1">
          <SourceControlPanel
            hostId={activeHostId}
            token={token}
            refreshNonce={refreshNonce}
            onOpenFile={(p) => onSelectFile(p)}
            onSwitchWorkspace={(wtPath) => onConfigureWorkspace(activeHostId, wtPath)}
            onGitChanged={onRefreshWorkspace}
          />
        </div>
      )}

      {(sidebarView === "sessions" || sidebarView === "subagents") && (
        <div className="flex min-h-0 flex-1 flex-col">
          <HostSwitcher
            hosts={hosts}
            activeHostId={activeHostId}
            onSelectHost={onSelectHost}
            onTestHost={onTestHost}
            onConfigureWorkspace={onConfigureWorkspace}
            onBrowseWorkspace={onBrowseWorkspace}
            onUpsertSSHHost={onUpsertSSHHost}
            onDeleteHost={onDeleteHost}
          />

          <div className="mt-4 flex items-center justify-between px-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              {t("Sessions")} ({threads.length})
            </span>
            <button
              type="button"
              title={t("New Session")}
              onClick={onCreateThread}
              className="inline-flex items-center gap-1 rounded-lg bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" /> {t("New")}
            </button>
          </div>

          {threads.length > 3 && (
            <div className="relative mt-2 px-1">
              <Search className="pointer-events-none absolute left-3 top-2 h-3.5 w-3.5 text-ink-muted" />
              <input
                value={sessionFilter}
                onChange={(e) => setSessionFilter(e.target.value)}
                placeholder={t("Filter sessions...")}
                className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-7 pr-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>
          )}

          <div className="mt-1.5 flex-1 space-y-1 overflow-y-auto">
            {threads
              .filter(
                (th) =>
                  !sessionFilter.trim() ||
                  (th.title || th.thread_id).toLowerCase().includes(sessionFilter.trim().toLowerCase())
              )
              .map((th) => {
                const selected = th.thread_id === activeThreadId;
                const latestRun = th.run_ids.length > 0 ? runs[th.run_ids[th.run_ids.length - 1]] : null;
                const isRenaming = renamingThreadId === th.thread_id;
                return (
                  <div
                    key={th.thread_id}
                    className={`group flex items-center justify-between rounded-xl px-3 py-2 text-sm transition ${
                      selected ? "bg-surface text-ink ring-1 ring-line-strong" : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    }`}
                  >
                    {isRenaming ? (
                      <input
                        autoFocus
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        onBlur={() => {
                          if (renameDraft.trim()) onRenameThread(th.thread_id, renameDraft.trim());
                          setRenamingThreadId(null);
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            if (renameDraft.trim()) onRenameThread(th.thread_id, renameDraft.trim());
                            setRenamingThreadId(null);
                          } else if (e.key === "Escape") {
                            setRenamingThreadId(null);
                          }
                        }}
                        className="w-full rounded border border-accent bg-canvas px-1.5 py-0.5 text-xs text-ink focus:outline-none"
                      />
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => onSelectThread(th.thread_id)}
                          className="min-w-0 flex-1 text-left"
                        >
                          <div className="truncate font-medium">{th.title || th.thread_id}</div>
                          <div className="truncate font-mono text-[11px] text-ink-muted">
                            {t(th.run_ids.length === 1 ? "{n} turn" : "{n} turns", { n: th.run_ids.length })} ·{" "}
                            {t(latestRun ? latestRun.status : "idle")}
                          </div>
                        </button>
                        <div className="ml-1 flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                          <button
                            type="button"
                            title={t("Rename session")}
                            onClick={() => {
                              setRenamingThreadId(th.thread_id);
                              setRenameDraft(th.title || "");
                            }}
                            className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-ink"
                          >
                            <Pencil className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            title={t("Delete session")}
                            onClick={() => onDeleteThread(th.thread_id)}
                            className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-bad"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
          </div>
        </div>
      )}

      <button
        type="button"
        onClick={onOpenSettings}
        className="mt-3 flex w-full items-center justify-between rounded-xl border border-line bg-surface px-3 py-2 text-sm text-ink transition hover:bg-surface-hover"
      >
        <div className="min-w-0 flex-1 text-left">
          <div className="flex items-center gap-2 truncate">
            <Settings className="h-3.5 w-3.5 shrink-0 text-accent" />
            <span className="truncate font-mono text-xs">{backendDisplayLabel}</span>
          </div>
          <div className="mt-0.5 truncate font-mono text-[10px] text-ink-muted">{backendSubtitle}</div>
        </div>
        <span className={`ml-2 h-2.5 w-2.5 shrink-0 rounded-full ${backendHealthy ? "bg-ok" : "bg-warn"}`} />
      </button>
    </div>
  );
}

import { ArtifactPanel } from "../chat/ArtifactPanel";
import { ContextMeter } from "../chat/ContextMeter";
import { ObserverPanel } from "../chat/ObserverPanel";
import { SubagentPanel } from "../chat/SubagentPanel";
import { DiffTabView } from "../editor/DiffTabView";
import { EditorWorkspace } from "../editor/EditorWorkspace";
import type { RunSummary, RunView, WorkspaceSnapshot } from "../generated/protocol";
import { t } from "../i18n";
import type { ComposerAttachment, PanelKind } from "../store/useAppStore";
import { TerminalPanel } from "../terminal/TerminalPanel";
import type { NanoTaskWSClient } from "../transport/wsClient";

interface Props {
  panel: PanelKind;
  snapshot: WorkspaceSnapshot;
  runDetails: Record<string, RunView>;
  activeRunId: string;
  activeRun: RunView | null;
  threadRuns: RunView[];
  token: string;
  connectionState: string;
  effectiveIdeSplit: boolean;
  layoutMode: "ide" | "chat";
  workspaceRefreshNonce: number;
  activeWorkspace: string;
  renderChatColumn: () => React.ReactNode;
  requestRun: (id: string) => boolean;
  send: (type: Parameters<NanoTaskWSClient["send"]>[0]["type"], payload: Record<string, unknown>) => void;
  setActivePanel: (panel: PanelKind) => void;
  setActiveRunId: (id: string) => void;
  addComposerAttachment: (att: Omit<ComposerAttachment, "id">) => void;
  onRefreshWorkspace: () => void;
  onOpenFile: (path: string, host?: string, line?: number) => void;
  onReviewComment: (prompt: string, sendNow: boolean) => void;
  onSetContextWindow: (tokens: number) => void;
  onRunningTerminalsChange: (count: number) => void;
}

export function WorkbenchCenterBody({
  panel,
  snapshot,
  runDetails,
  activeRunId,
  activeRun,
  threadRuns,
  token,
  connectionState,
  effectiveIdeSplit,
  layoutMode,
  workspaceRefreshNonce,
  activeWorkspace,
  renderChatColumn,
  requestRun,
  send,
  setActivePanel,
  setActiveRunId,
  addComposerAttachment,
  onRefreshWorkspace,
  onOpenFile,
  onReviewComment,
  onSetContextWindow,
  onRunningTerminalsChange,
}: Props) {
  if (panel === "timeline") {
    return <>{renderChatColumn()}</>;
  }
  if (panel === "files") {
    return (
      <EditorWorkspace
        token={token}
        onAttachRange={(att) => {
          addComposerAttachment(att);
          if (!effectiveIdeSplit) setActivePanel("timeline");
        }}
        onFileSaved={onRefreshWorkspace}
        onOpenChanges={() => setActivePanel("changes")}
      />
    );
  }
  if (panel === "changes") {
    return (
      <DiffTabView
        key={`${snapshot.active_host_id}:${activeWorkspace}`}
        hostId={snapshot.active_host_id}
        token={token}
        refreshNonce={workspaceRefreshNonce}
        runs={threadRuns}
        activeRun={activeRun}
        onCancelRun={() => activeRun && send("cmd.run.cancel", { run_id: activeRun.run_id })}
        onOpenFile={(p) => onOpenFile(p)}
        onReviewComment={onReviewComment}
        onReverted={onRefreshWorkspace}
      />
    );
  }
  if (panel === "terminal") {
    return (
      <TerminalPanel
        hostId={snapshot.active_host_id}
        hosts={snapshot.hosts}
        token={token}
        onAttachOutput={(label, content) => addComposerAttachment({ kind: "pasted", label, content })}
        onRunningCountChange={onRunningTerminalsChange}
        onOpenFile={onOpenFile}
      />
    );
  }
  if (panel === "observer") {
    return (
      <ObserverPanel
        run={activeRun}
        hostId={snapshot.active_host_id}
        workspace={activeWorkspace}
        token={token}
        onRefreshObserver={(runId) => send("cmd.observer.refresh", { run_id: runId })}
        onPauseAndReview={(runId) => send("cmd.observer.pause_and_review", { run_id: runId })}
        onReviewChat={(runId, text) => send("cmd.observer.review_chat", { run_id: runId, text })}
        onResolveReview={(runId, action, opts) =>
          send("cmd.observer.resolve_review", { run_id: runId, action, ...(opts ?? {}) })
        }
        onAnnotateMemory={(payload) => send("cmd.memory.annotate", payload)}
        onAddMemory={(payload) => send("cmd.memory.add", payload)}
        onDeleteMemory={(nodeId) => send("cmd.memory.delete", { node_id: nodeId, run_id: activeRun?.run_id ?? "" })}
      />
    );
  }
  if (panel === "artifacts") {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <div className="mx-auto w-full" style={{ maxWidth: "var(--nt-read-width)" }}>
          <h2 className="mb-3 text-base font-semibold text-ink">
            {t("Artifacts ({n})", { n: activeRun?.artifacts.length ?? 0 })}
          </h2>
          <ArtifactPanel runId={activeRun?.run_id ?? ""} token={token} artifacts={activeRun?.artifacts ?? []} />
        </div>
      </div>
    );
  }
  if (panel === "context") {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <div className="mx-auto max-w-2xl">
          {activeRun ? (
            <ContextMeter
              context={activeRun.context}
              onWindowChange={onSetContextWindow}
              systemPrompt={activeRun.system_prompt}
              tools={activeRun.tools}
              onPinFact={(fact) => send("cmd.context.pin", { run_id: activeRun.run_id, fact })}
            />
          ) : (
            <div className="text-sm text-ink-muted">{t("Start or select a run to inspect its Context & Prompt Cache meter.")}</div>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="min-h-0 flex-1 overflow-hidden">
      <SubagentPanel
        runs={snapshot.runs as Record<string, RunSummary>}
        runDetails={runDetails}
        onRequestRun={requestRun}
        connected={connectionState === "connected"}
        activeRunId={activeRunId}
        onSelectRun={(rid) => {
          const threadId = snapshot.runs[rid]?.thread_id;
          if (threadId && threadId !== snapshot.active_thread_id && connectionState === "connected") {
            send("cmd.thread.select", { thread_id: threadId, run_id: rid });
          }
          setActiveRunId(rid);
          if (layoutMode === "chat") setActivePanel("timeline");
        }}
        onCancelRun={(rid) => send("cmd.run.cancel", { run_id: rid })}
        onOpenFile={onOpenFile}
      />
    </div>
  );
}

import type { ReactNode } from "react";
import { ApprovalBanner } from "../chat/ApprovalBanner";
import { TimelinePanel } from "../chat/TimelinePanel";
import type { RunView } from "../generated/protocol";
import type { EditDiffPayload } from "../shared/diffPreview";
import type { ComposerAttachment } from "../store/useAppStore";
import type { NanoTaskWSClient } from "../transport/wsClient";

interface Props {
  runs: RunView[];
  activeRun: RunView | null;
  loadingRun: boolean;
  onLoadEarlier?: () => void;
  modelName: string;
  quickControls: ReactNode;
  activeHostId: string;
  activeThreadId: string;
  selectedFilePath: string;
  token: string;
  readOnlyMode: boolean;
  onToggleReadOnly: () => void;
  send: (type: Parameters<NanoTaskWSClient["send"]>[0]["type"], payload: Record<string, unknown>) => void;
  onOpenFile: (path: string, host?: string) => void;
  onOpenDiff?: (path: string, host: string | undefined, payload: EditDiffPayload) => void;
  onOpenObserver: () => void;
  onRequestRestore: (runId: string, snapshotId: string, prompt: string) => void;
}

export function ChatDockPane({
  runs,
  activeRun,
  loadingRun,
  onLoadEarlier,
  modelName,
  quickControls,
  activeHostId,
  activeThreadId,
  selectedFilePath,
  token,
  readOnlyMode,
  onToggleReadOnly,
  send,
  onOpenFile,
  onOpenDiff,
  onOpenObserver,
  onRequestRestore,
}: Props) {
  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {activeRun && (activeRun.pending_approval || activeRun.human_request_reason) && (
        <div className="px-4 pt-3">
          <ApprovalBanner
            approval={activeRun.pending_approval}
            humanReason={activeRun.human_request_reason}
            onApprove={(callId) =>
              send("cmd.approval.decide", { run_id: activeRun.run_id, call_id: callId, approve: true })
            }
            onReject={(reason) =>
              send("cmd.approval.decide", { run_id: activeRun.run_id, approve: false, reason })
            }
            onHumanRespond={(text) =>
              send("cmd.human.respond", { run_id: activeRun.run_id, text })
            }
          />
        </div>
      )}
      <TimelinePanel
        runs={runs}
        activeRun={activeRun}
        loadingRun={loadingRun}
        onLoadEarlier={onLoadEarlier}
        modelName={modelName}
        quickControls={quickControls}
        activeHostId={activeHostId}
        selectedFilePath={selectedFilePath}
        token={token}
        readOnlyMode={readOnlyMode}
        onToggleReadOnly={onToggleReadOnly}
        onStartRun={(prompt: string, atts: ComposerAttachment[]) =>
          send("cmd.run.start", {
            prompt,
            host_id: activeHostId,
            thread_id: activeThreadId || undefined,
            read_only: readOnlyMode,
            attachments: atts,
          })
        }
        onResume={(runId) => send("cmd.run.resume", { run_id: runId })}
        onSteer={(text) => activeRun && send("cmd.run.steer", { run_id: activeRun.run_id, text })}
        onCancel={() => activeRun && send("cmd.run.cancel", { run_id: activeRun.run_id })}
        onFork={(runId, atTurn) => send("cmd.run.fork", { run_id: runId, at_turn: atTurn })}
        onHumanRespond={(runId, text) => send("cmd.human.respond", { run_id: runId, text })}
        onOpenFile={onOpenFile}
        onOpenDiff={onOpenDiff}
        onOpenObserver={onOpenObserver}
        onRefreshObserver={(runId) => send("cmd.observer.refresh", { run_id: runId })}
        onPauseAndReview={(runId) => send("cmd.observer.pause_and_review", { run_id: runId })}
        onRequestRestore={onRequestRestore}
      />
    </div>
  );
}

import { Bot, Brain, ChevronDown, ChevronRight, GitFork, Loader2, RotateCcw, Square, User } from "lucide-react";
import type { RunView } from "../generated/protocol";
import { t } from "../i18n";
import { ComposerChips } from "../shared/ComposerChips";
import { indexRunDiffArtifacts, type EditDiffPayload } from "../shared/diffPreview";
import { MarkdownView } from "../shared/MarkdownView";
import { LiveToolCard, ToolCallCard } from "./ToolCallCard";
import { describeTool } from "./toolDisplay";

const toolCallIndexes = new WeakMap<RunView["tool_calls"], Map<string, RunView["tool_calls"][number]>>();

function indexCalls(calls: RunView["tool_calls"]) {
  let index = toolCallIndexes.get(calls);
  if (!index) {
    index = new Map(calls.map((call) => [call.call_id, call]));
    toolCallIndexes.set(calls, index);
  }
  return index;
}

interface Props {
  run: RunView;
  token?: string;
  isActiveRunning: boolean;
  modelName: string;
  elapsedSec: number;
  compactTools: boolean;
  expandedToolGroups: Record<string, boolean>;
  onToggleToolGroup: (key: string) => void;
  onCancel: () => void;
  onResume?: (runId: string) => void;
  onFork?: (runId: string, atTurn?: number) => void;
  onRestart: (prompt: string) => void;
  onHumanRespond?: (runId: string, text: string) => void;
  onOpenFile?: (path: string, host?: string) => void;
  onOpenDiff?: (path: string, host: string | undefined, payload: EditDiffPayload) => void;
  onRequestRestore?: (runId: string, snapshotId: string, prompt: string) => void;
}

export function RunCard({
  run,
  token = "",
  isActiveRunning,
  modelName,
  elapsedSec,
  compactTools,
  expandedToolGroups,
  onToggleToolGroup,
  onCancel,
  onResume,
  onFork,
  onRestart,
  onHumanRespond,
  onOpenFile,
  onOpenDiff,
  onRequestRestore,
}: Props) {
  const callsById = indexCalls(run.tool_calls);
  const diffBySeq = indexRunDiffArtifacts(run.timeline, run.artifacts);
  const aborted = ["interrupted", "failed", "cancelled"].includes(run.status);
  const liveCalls = run.status === "running" ? run.tool_calls.filter((tc) => tc.status === "running") : [];
  const liveDisplays = liveCalls.map((tc) => ({ tc, display: describeTool(tc.name, tc.arguments) }));
  const currentActivity = liveDisplays[0]?.display.activity;
  const executionLabel = currentActivity
    ? `${t("Executing · {activity}…", { activity: currentActivity })}${
        liveDisplays.length > 1 ? t(" (+{n} more)", { n: liveDisplays.length - 1 }) : ""
      }`
    : "";

  const blocks: Array<
    | { kind: "single"; entry: (typeof run.timeline)[number] }
    | { kind: "tool_group"; key: string; entries: typeof run.timeline }
  > = [];
  for (const entry of run.timeline) {
    if (compactTools && entry.role === "tool" && !entry.is_error) {
      const last = blocks[blocks.length - 1];
      if (last && last.kind === "tool_group") {
        last.entries.push(entry);
      } else {
        blocks.push({ kind: "tool_group", key: `${run.run_id}-grp-${entry.seq}`, entries: [entry] });
      }
    } else {
      blocks.push({ kind: "single", entry });
    }
  }

  return (
    <div className="space-y-4">
      {blocks.map((blk) => {
        if (blk.kind === "tool_group") {
          const isOpen = Boolean(expandedToolGroups[blk.key]);
          const names = Array.from(new Set(blk.entries.map((e) => e.tool_name))).slice(0, 4).join(", ");
          return (
            <div key={blk.key} className="space-y-2">
              <button
                type="button"
                onClick={() => onToggleToolGroup(blk.key)}
                className="flex w-full items-center justify-between rounded-xl border border-line bg-surface/60 px-3.5 py-2 text-xs text-ink-secondary transition hover:bg-surface-hover hover:text-ink"
              >
                <span className="flex items-center gap-2 truncate">
                  {isOpen ? <ChevronDown className="h-3.5 w-3.5 shrink-0" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0" />}
                  <span className="font-medium text-ink">
                    {t(blk.entries.length === 1 ? "{n} tool step" : "{n} tool steps", { n: blk.entries.length })}
                  </span>
                  <span className="truncate font-mono text-[11px] text-ink-muted">({names})</span>
                </span>
                <span className="font-mono text-[11px] text-ink-muted">{isOpen ? t("Hide") : t("Expand")}</span>
              </button>
              {isOpen &&
                blk.entries.map((entry) => (
                  <ToolCallCard
                    key={`${run.run_id}-${entry.seq}`}
                    toolName={entry.tool_name}
                    argumentsObj={entry.arguments}
                    output={callsById.get(entry.call_id)?.output ?? ""}
                    preview={entry.text}
                    durationMs={entry.duration_ms}
                    isError={entry.is_error}
                    turn={entry.turn}
                    seq={entry.seq}
                    hostId={run.host_id}
                    token={token}
                    unifiedDiff={diffBySeq.get(entry.seq)}
                    onOpenFile={onOpenFile && ((path, host) => onOpenFile(path, host || run.host_id))}
                    onOpenDiff={onOpenDiff && ((path, host, payload) => onOpenDiff(path, host || run.host_id, payload))}
                  />
                ))}
            </div>
          );
        }

        const entry = blk.entry;
        if (entry.role === "tool") {
          return (
            <ToolCallCard
              key={`${run.run_id}-${entry.seq}`}
              toolName={entry.tool_name}
              argumentsObj={entry.arguments}
              output={callsById.get(entry.call_id)?.output ?? ""}
              preview={entry.text}
              durationMs={entry.duration_ms}
              isError={entry.is_error}
              turn={entry.turn}
              seq={entry.seq}
              hostId={run.host_id}
              token={token}
              unifiedDiff={diffBySeq.get(entry.seq)}
              onOpenFile={onOpenFile && ((path, host) => onOpenFile(path, host || run.host_id))}
              onOpenDiff={onOpenDiff && ((path, host, payload) => onOpenDiff(path, host || run.host_id, payload))}
            />
          );
        }

        const isUser = entry.role === "user";
        return (
          <div
            key={`${run.run_id}-${entry.seq}`}
            className={`rounded-2xl border px-5 py-4 ${
              isUser ? "border-accent/30 bg-usercard text-ink" : "border-line bg-surface text-ink"
            }`}
          >
            <div className="mb-2 flex items-center justify-between text-xs text-ink-muted">
              <span className="flex items-center gap-2 font-medium text-ink-secondary">
                {isUser ? <User className="h-4 w-4 text-accent" /> : <Bot className="h-4 w-4 text-ok" />}
                {entry.kind === "steer.received" ? t("Live Steer") : isUser ? t("You") : t("Assistant")}
              </span>
              <span className="flex items-center gap-2 font-mono text-[11px]">
                {isUser &&
                  entry.kind !== "steer.received" &&
                  run.checkpoint_snapshot_id &&
                  !isActiveRunning &&
                  onRequestRestore && (
                    <button
                      type="button"
                      title={t("Restore workspace & chat to checkpoint before this prompt")}
                      onClick={() => onRequestRestore(run.run_id, run.checkpoint_snapshot_id, entry.text)}
                      className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 font-sans text-xs font-medium text-ink-secondary transition hover:border-accent hover:text-accent"
                    >
                      <RotateCcw className="h-3 w-3" /> {t("Restore")}
                    </button>
                  )}
                <span>{t("turn {n}", { n: entry.turn })} · #{entry.seq}</span>
              </span>
            </div>

            {isUser && entry.attachments && entry.attachments.length > 0 && (
              <div className="mb-2.5">
                <ComposerChips chips={entry.attachments} token={token} onOpenFile={onOpenFile} />
              </div>
            )}

            {entry.reasoning_summary && (
              <details open className="mb-3 rounded-xl border border-line bg-codebg px-3.5 py-2.5 text-xs text-ink-secondary">
                <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-ink">
                  <Brain className="h-4 w-4 text-accent" />
                  {t("Reasoning Summary")}
                  <span className="font-mono text-[11px] font-normal text-ink-muted">
                    ({entry.reasoning_summary.length})
                  </span>
                </summary>
                <pre className="nt-code mt-2 max-h-64 overflow-y-auto whitespace-pre-wrap break-words text-ink-secondary">
                  {entry.reasoning_summary}
                </pre>
              </details>
            )}

            {isUser ? (
              entry.text ? <pre className="nt-prose whitespace-pre-wrap break-words font-sans">{entry.text}</pre> : null
            ) : (
              <MarkdownView content={entry.text} />
            )}
          </div>
        );
      })}

      {liveDisplays.map(({ tc, display }) => (
        <LiveToolCard key={tc.call_id} display={display} startedAt={tc.started_at} />
      ))}

      {run.streaming_thought && (
        <div data-testid="live-streaming-thought" className="rounded-2xl border border-accent/30 bg-codebg px-4 py-3 text-xs text-ink-secondary">
          <div className="mb-1.5 flex items-center gap-2 font-medium text-accent">
            <Brain className="h-3.5 w-3.5 animate-pulse" />
            <span>{t("Reasoning Summary")} {elapsedSec > 0 ? `(${elapsedSec}s)` : ""}</span>
          </div>
          <pre className="nt-code max-h-60 overflow-y-auto whitespace-pre-wrap break-words text-ink-secondary">
            {run.streaming_thought}
          </pre>
        </div>
      )}

      {run.streaming_text && (
        <div className="rounded-2xl border border-accent/35 bg-surface px-5 py-4 text-ink">
          <div className="mb-2 flex items-center justify-between text-xs text-accent">
            <span className="flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              {t("Streaming response…")} {elapsedSec > 0 ? `(${elapsedSec}s)` : ""}
            </span>
          </div>
          <MarkdownView content={run.streaming_text} />
        </div>
      )}

      {run.status === "running" && (!run.streaming_text || currentActivity) && (
        <div data-testid="live-thinking-indicator" className="flex items-center justify-between gap-3 rounded-2xl border border-accent/35 bg-surface/80 px-4 py-3 text-xs text-ink-secondary">
          <div className="flex min-w-0 items-center gap-2.5">
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
            <div className="min-w-0">
              <div title={executionLabel} className="truncate font-medium text-ink">
                {executionLabel || t("Thinking ({model} · turn {turn})…", { model: run.model || modelName, turn: Math.max(1, run.turn) })}
              </div>
              <div className="font-mono text-[11px] text-ink-muted">
                {currentActivity
                  ? t(liveDisplays.length === 1 ? "{n} tool running" : "{n} tools running", { n: liveDisplays.length })
                  : t("Waiting for model response · {s}s elapsed", { s: elapsedSec })}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-bad/15 px-2.5 py-1 text-xs font-medium text-bad hover:bg-bad/25"
          >
            <Square className="h-3 w-3" /> {t("Stop")}
          </button>
        </div>
      )}

      {(run.error || aborted) && (
        <div className="space-y-3 rounded-xl border border-bad/45 bg-bad/10 px-4 py-3 text-sm text-bad">
          <div className="break-words">
            <div className="font-semibold">{t("Run {status}", { status: aborted ? run.status : "failed" })}</div>
            <div className="mt-0.5 whitespace-pre-wrap font-mono text-xs">{run.error}</div>
          </div>
          {aborted && !isActiveRunning && (
            <div className="flex flex-wrap items-center gap-2">
              {run.can_resume && onResume && (
                <button type="button" onClick={() => onResume(run.run_id)} className="rounded-lg bg-accent px-2.5 py-1 text-xs font-medium text-accent-ink hover:bg-accent-hover">
                  {t("Resume Checkpoint")}
                </button>
              )}
              {onFork && run.turn > 1 && (
                <button type="button" onClick={() => onFork(run.run_id, run.turn - 1)} className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover">
                  <GitFork className="h-3 w-3" /> {t("Fork at Turn {n}", { n: run.turn - 1 })}
                </button>
              )}
              {run.user_prompt && (
                <button type="button" onClick={() => onRestart(run.user_prompt)} className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover">
                  <RotateCcw className="h-3 w-3" /> {t("Restart")}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {run.status === "need_human" && run.human_request_reason && !isActiveRunning && (
        <div className="space-y-2 rounded-xl border border-accent/45 bg-accent-soft px-4 py-3 text-sm text-ink">
          <div className="font-semibold text-accent">{t("Human Intervention Requested")}</div>
          <div className="text-xs text-ink-secondary">{run.human_request_reason}</div>
          {onHumanRespond && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => onHumanRespond(run.run_id, "Continue from current state.")}
                className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Resume")}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

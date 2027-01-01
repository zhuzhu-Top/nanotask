import { useState } from "react";
import {
  AlertTriangle, CheckCircle2, Eye, FileCode2, Loader2, MessageSquare,
  PauseCircle, Play, RefreshCw, RotateCcw, Send, ShieldAlert, Sparkles,
} from "lucide-react";
import type { RunView } from "../generated/protocol";
import { t } from "../i18n";
import { MarkdownView } from "../shared/MarkdownView";
import { MemoryGraphView } from "./MemoryGraphView";

interface Props {
  run: RunView | null;
  hostId: string;
  workspace: string;
  token: string;
  onRefreshObserver: (runId: string) => void;
  onPauseAndReview: (runId: string) => void;
  onReviewChat: (runId: string, text: string) => void;
  onResolveReview: (
    runId: string,
    action: "resume_keep" | "resume_steer" | "rewind_replan",
    opts?: { instruction?: string; at_turn?: number },
  ) => void;
  onAnnotateMemory: (payload: Record<string, unknown>) => void;
  onAddMemory: (payload: Record<string, unknown>) => void;
  onDeleteMemory: (nodeId: string) => void;
}

const RISK_META = {
  ok: { badge: "border-ok/35 bg-ok/10 text-ok", label: "状态正常", Icon: CheckCircle2 },
  warn: { badge: "border-warn/45 bg-warn/15 text-warn", label: "注意方案偏差", Icon: AlertTriangle },
  alert: { badge: "border-bad/45 bg-bad/15 text-bad", label: "高风险告警", Icon: ShieldAlert },
} as const;

export function ObserverPanel({
  run,
  hostId,
  workspace,
  token,
  onRefreshObserver,
  onPauseAndReview,
  onReviewChat,
  onResolveReview,
  onAnnotateMemory,
  onAddMemory,
  onDeleteMemory,
}: Props) {
  const [chatInput, setChatInput] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");
  const [rewindTurn, setRewindTurn] = useState<string>("");

  if (!run) {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        <div className="mx-auto max-w-2xl rounded-2xl border border-dashed border-line-strong bg-surface/50 p-8 text-center">
          <Eye className="mx-auto h-8 w-8 text-accent" />
          <h2 className="mt-3 text-base font-semibold text-ink">{t("Observer & Side Review")}</h2>
          <p className="mt-1 text-sm text-ink-muted">
            启动或选择一个运行任务后，旁观监工会自动用中文总结执行 Agent 的真实意图、方案外偏差，并支持零污染暂停旁路审查。
          </p>
        </div>
      </div>
    );
  }

  const obs = run.observer;
  const rev = run.side_review;
  const risk = RISK_META[obs?.risk_level ?? "ok"];
  const RiskIcon = risk.Icon;
  const isRunning = run.status === "running";
  const isPausedOrStopped = ["need_human", "cancelled", "interrupted", "failed"].includes(run.status);
  const canResumeCurrent = run.status === "need_human" || run.can_resume;
  const defaultRewindTurn = Math.max(0, run.turn - 1);
  const effectiveRewindTurn = rewindTurn.trim() !== "" ? Math.max(0, Math.min(run.turn, Number(rewindTurn) || 0)) : defaultRewindTurn;

  const submitChat = () => {
    const clean = chatInput.trim();
    if (!clean || rev?.status === "thinking") return;
    onReviewChat(run.run_id, clean);
    setChatInput("");
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-5">
      <div className="mx-auto w-full space-y-4" style={{ maxWidth: "var(--nt-read-width)" }}>
        <div className="rounded-2xl border border-line bg-surface p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Eye className="h-5 w-5 text-accent" />
              <h2 className="text-base font-semibold text-ink">独立旁观监工简报</h2>
              <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${risk.badge}`}>
                <RiskIcon className="h-3.5 w-3.5" /> {risk.label}
              </span>
              {obs?.model && (
                <span className="rounded border border-line bg-codebg px-2 py-0.5 font-mono text-[11px] text-ink-muted">
                  {obs.model} · t{obs.turn}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => onRefreshObserver(run.run_id)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${obs?.status === "analyzing" ? "animate-spin text-accent" : ""}`} />
                立即刷新
              </button>
              {isRunning && (
                <button
                  type="button"
                  onClick={() => onPauseAndReview(run.run_id)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-warn/20 px-3 py-1.5 text-xs font-semibold text-warn hover:bg-warn/30"
                >
                  <PauseCircle className="h-3.5 w-3.5" /> 暂停并讨论
                </button>
              )}
            </div>
          </div>

          <div className="mt-4 space-y-3 text-sm">
            <div>
              <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-ink-muted">当前在做什么</div>
              <div className="rounded-xl border border-line bg-canvas px-3.5 py-2.5 leading-relaxed text-ink">
                {obs?.current_action || (obs?.status === "analyzing" ? "正在分析最新事件流并生成中文简报…" : "暂无简报，点击「立即刷新」或等待下一步事件。")}
              </div>
            </div>

            {obs?.risk_note && (
              <div className="rounded-xl border border-warn/45 bg-warn/10 px-3.5 py-2.5 text-xs text-warn">
                <strong>风险 / 介入建议：</strong>{obs.risk_note}
              </div>
            )}

            {obs?.last_error && (
              <div className="rounded-xl border border-bad/45 bg-bad/10 px-3.5 py-2 font-mono text-xs text-bad">
                旁观调用失败：{obs.last_error}
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-line bg-canvas p-3.5">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-warn">
                  <AlertTriangle className="h-3.5 w-3.5" /> 关键中间决策与方案外偏差 ({obs?.decisions_and_deviations.length ?? 0})
                </div>
                {obs && obs.decisions_and_deviations.length > 0 ? (
                  <ul className="space-y-1.5 text-xs leading-relaxed text-ink-secondary">
                    {obs.decisions_and_deviations.map((d, i) => (
                      <li key={i} className="flex items-start gap-1.5">
                        <span className="mt-0.5 text-warn">•</span>
                        <span>{d}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-ink-muted">暂未检测到明显偏离原方案的临时妥协。</p>
                )}
              </div>

              <div className="rounded-xl border border-line bg-canvas p-3.5">
                <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-accent">
                  <FileCode2 className="h-3.5 w-3.5" /> 涉及文件与意图 ({obs?.file_intents.length ?? 0})
                </div>
                {obs && obs.file_intents.length > 0 ? (
                  <ul className="space-y-1.5 font-mono text-[11px] leading-relaxed text-ink-secondary">
                    {obs.file_intents.map((f, i) => (
                      <li key={i} className="break-words">{f}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-ink-muted">暂无文件修改意图记录。</p>
                )}
              </div>
            </div>
          </div>
        </div>

        <MemoryGraphView
          runId={run.run_id}
          hostId={run.host_id || hostId}
          workspace={run.workspace || workspace}
          token={token}
          graphVersion={obs?.graph_version ?? 0}
          onAnnotateNode={onAnnotateMemory}
          onAddNode={onAddMemory}
          onDeleteNode={onDeleteMemory}
        />

        <div className="rounded-2xl border border-line bg-surface p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <MessageSquare className="h-4 w-4 text-accent" />
              <h3 className="text-sm font-semibold text-ink">零污染旁路审查会话</h3>
              <span className="rounded-full border border-line bg-codebg px-2 py-0.5 text-[11px] text-ink-muted">
                不进入主 Agent 上下文 · KV Cache 零损耗
              </span>
            </div>
            {rev?.model && (
              <span className="font-mono text-[11px] text-ink-muted">{rev.model}</span>
            )}
          </div>

          {isRunning && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-accent/35 bg-accent-soft px-3.5 py-2.5 text-xs text-ink">
              <span>主任务正在运行中（Turn {run.turn}）。点击「暂停并讨论」即可在安全边界挂起主任务，开启独立旁路对话。</span>
              <button
                type="button"
                onClick={() => onPauseAndReview(run.run_id)}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover"
              >
                <PauseCircle className="h-3.5 w-3.5" /> 暂停并讨论
              </button>
            </div>
          )}

          {rev?.messages && rev.messages.length > 0 && (
            <div className="max-h-80 space-y-2.5 overflow-y-auto rounded-xl border border-line bg-canvas p-3.5">
              {rev.messages.map((m, idx) => (
                <div
                  key={idx}
                  className={`rounded-xl border px-3.5 py-2.5 text-xs ${
                    m.role === "user"
                      ? "ml-6 border-accent/30 bg-usercard text-ink"
                      : "mr-6 border-line bg-surface text-ink"
                  }`}
                >
                  <div className="mb-1 text-[10px] font-semibold uppercase text-ink-muted">
                    {m.role === "user" ? "你（审查提问）" : "旁路审查 AI"}
                  </div>
                  {m.role === "user" ? (
                    <pre className="whitespace-pre-wrap break-words font-sans">{m.text}</pre>
                  ) : (
                    <MarkdownView content={m.text} />
                  )}
                </div>
              ))}
              {rev.status === "thinking" && (
                <div className="flex items-center gap-2 text-xs text-accent">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> 旁路审查 AI 正在思考…
                </div>
              )}
            </div>
          )}

          {rev?.error && (
            <div className="rounded-lg bg-bad/10 px-3 py-2 font-mono text-xs text-bad">{rev.error}</div>
          )}

          <div className="flex gap-2">
            <input
              value={chatInput}
              disabled={isRunning || rev?.status === "thinking"}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submitChat(); } }}
              placeholder={isRunning ? "请先点击「暂停并讨论」后再发起旁路提问…" : "针对刚才的偏差或方案细节向旁路 AI 提问（不污染主任务上下文）…"}
              className="flex-1 rounded-xl border border-line-strong bg-canvas px-3 py-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none disabled:opacity-50"
            />
            <button
              type="button"
              disabled={isRunning || !chatInput.trim() || rev?.status === "thinking"}
              onClick={submitChat}
              className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" /> 旁路提问
            </button>
          </div>

          {isPausedOrStopped && (
            <div className="space-y-2.5 border-t border-line pt-3">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                <input
                  value={customInstruction}
                  onChange={(e) => setCustomInstruction(e.target.value)}
                  placeholder="可选：手写修正指令（留空则自动把旁路讨论提炼成 1 句精炼指令）"
                  className="sm:col-span-3 rounded-lg border border-line bg-canvas px-3 py-1.5 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
                <input
                  value={rewindTurn}
                  onChange={(e) => setRewindTurn(e.target.value)}
                  placeholder={`回退轮次 (默认 t${defaultRewindTurn})`}
                  className="rounded-lg border border-line bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {canResumeCurrent && (
                  <button
                    type="button"
                    onClick={() => onResolveReview(run.run_id, "resume_keep")}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-ok/20 px-3 py-1.5 text-xs font-semibold text-ok hover:bg-ok/30"
                  >
                    <Play className="h-3.5 w-3.5" /> 认可做法，原位继续（0 污染）
                  </button>
                )}
                {canResumeCurrent && (
                  <button
                    type="button"
                    disabled={!customInstruction.trim() && !(rev?.messages.length)}
                    onClick={() =>
                      onResolveReview(run.run_id, "resume_steer", {
                        instruction: customInstruction.trim() || undefined,
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-40"
                  >
                    <Sparkles className="h-3.5 w-3.5" /> 注入精炼决策继续
                  </button>
                )}
                {run.turn > 0 && (
                  <button
                    type="button"
                    disabled={!customInstruction.trim() && !(rev?.messages.length)}
                    onClick={() =>
                      onResolveReview(run.run_id, "rewind_replan", {
                        instruction: customInstruction.trim() || undefined,
                        at_turn: effectiveRewindTurn,
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-warn/45 bg-warn/15 px-3 py-1.5 text-xs font-semibold text-warn hover:bg-warn/25 disabled:opacity-40"
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> 否决并回退至 t{effectiveRewindTurn} 重来
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

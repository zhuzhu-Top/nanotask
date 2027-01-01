import { useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Eye, MessageSquareWarning, PauseCircle, RefreshCw, ShieldAlert } from "lucide-react";
import type { ObserverReportView, SideReviewView } from "../generated/protocol";
import { t } from "../i18n";

interface Props {
  runId: string;
  runStatus: string;
  observer: ObserverReportView | null;
  sideReview: SideReviewView | null;
  onRefresh: () => void;
  onPauseAndReview: () => void;
  onOpenPanel: () => void;
}

const RISK_STYLE = {
  ok: { badge: "border-ok/35 bg-ok/10 text-ok", label: "正常", Icon: CheckCircle2 },
  warn: { badge: "border-warn/45 bg-warn/15 text-warn", label: "方案偏差", Icon: AlertTriangle },
  alert: { badge: "border-bad/45 bg-bad/15 text-bad", label: "风险告警", Icon: ShieldAlert },
} as const;

export function ObserverBanner({
  runStatus,
  observer,
  sideReview,
  onRefresh,
  onPauseAndReview,
  onOpenPanel,
}: Props) {
  const [expanded, setExpanded] = useState(true);
  const isRunning = runStatus === "running";
  const hasContent = Boolean(
    observer?.current_action ||
      observer?.decisions_and_deviations.length ||
      observer?.last_error ||
      sideReview?.status === "active"
  );
  if (!isRunning && !hasContent) return null;

  const risk = RISK_STYLE[observer?.risk_level ?? "ok"];
  const RiskIcon = risk.Icon;
  const deviations = observer?.decisions_and_deviations ?? [];

  return (
    <div
      data-testid="observer-banner"
      className={`overflow-hidden rounded-xl border text-xs transition ${
        observer?.risk_level === "alert"
          ? "border-bad/45 bg-bad/5"
          : observer?.risk_level === "warn"
          ? "border-warn/45 bg-warn/5"
          : "border-line bg-surface"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          {expanded ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />}
          <Eye className={`h-3.5 w-3.5 shrink-0 ${observer?.status === "analyzing" ? "animate-pulse text-accent" : "text-accent"}`} />
          <span className="font-semibold text-ink">{t("Observer")}</span>
          <span className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${risk.badge}`}>
            <RiskIcon className="h-2.5 w-2.5" /> {risk.label}
          </span>
          {observer?.model && (
            <span className="hidden truncate rounded border border-line bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted sm:inline">
              {observer.model}
            </span>
          )}
          {observer && observer.node_count > 0 && (
            <span className="rounded-full bg-accent-soft px-1.5 py-0.5 font-mono text-[10px] text-accent">
              图谱 {observer.node_count}
            </span>
          )}
          {observer && observer.pitfall_count > 0 && (
            <span className="rounded-full bg-ok/15 px-1.5 py-0.5 font-mono text-[10px] text-ok">
              避坑 {observer.pitfall_count}
            </span>
          )}
          {deviations.length > 0 && (
            <span className="rounded-full bg-warn/15 px-1.5 py-0.5 font-mono text-[10px] text-warn">
              {deviations.length} 项决策/偏差
            </span>
          )}
        </button>

        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            title={t("Refresh observer report")}
            onClick={onRefresh}
            className="rounded-md border border-line p-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
          >
            <RefreshCw className={`h-3 w-3 ${observer?.status === "analyzing" ? "animate-spin text-accent" : ""}`} />
          </button>
          {isRunning ? (
            <button
              type="button"
              onClick={() => {
                onPauseAndReview();
                onOpenPanel();
              }}
              className="inline-flex items-center gap-1 rounded-md border border-warn/45 bg-warn/15 px-2 py-1 font-medium text-warn hover:bg-warn/25"
            >
              <PauseCircle className="h-3.5 w-3.5" /> 暂停并讨论
            </button>
          ) : (
            <button
              type="button"
              onClick={onOpenPanel}
              className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent-soft px-2 py-1 font-medium text-accent hover:opacity-90"
            >
              <MessageSquareWarning className="h-3.5 w-3.5" /> 旁路审查
            </button>
          )}
        </div>
      </div>

      {expanded && (
        <div className="space-y-1.5 border-t border-line/70 px-3.5 py-2.5 text-xs">
          {observer?.current_action ? (
            <div className="leading-relaxed text-ink">{observer.current_action}</div>
          ) : (
            <div className="text-ink-muted">
              {observer?.status === "analyzing" ? "旁观模型正在提炼中文实时简报…" : "等待执行事件累积后自动生成旁观中文简报…"}
            </div>
          )}

          {observer?.risk_note && (
            <div className="rounded-lg border border-warn/35 bg-warn/10 px-2.5 py-1.5 text-[11px] text-warn">
              {observer.risk_note}
            </div>
          )}

          {deviations.length > 0 && (
            <ul className="space-y-1 pt-0.5 text-[11px] text-ink-secondary">
              {deviations.slice(-3).map((item, idx) => (
                <li key={idx} className="flex items-start gap-1.5">
                  <span className="mt-0.5 text-warn">•</span>
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          )}

          {observer?.last_error && (
            <div className="rounded-md bg-bad/10 px-2 py-1 font-mono text-[11px] text-bad">
              旁观报错: {observer.last_error}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

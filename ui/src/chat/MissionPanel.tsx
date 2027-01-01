import {
  Ban,
  CheckCircle2,
  Circle,
  Compass,
  HelpCircle,
  Lightbulb,
  Loader2,
  RefreshCw,
} from "lucide-react";
import type { MissionView } from "../generated/protocol";
import { t } from "../i18n";

interface PanelProps {
  mission: MissionView | null;
  runId: string;
  turn: number;
  status: string;
}

export function MissionPanel({ mission, runId, turn, status }: PanelProps) {
  if (!mission) {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        <div
          className="mx-auto rounded-2xl border border-dashed border-line-strong bg-surface/50 p-10 text-center"
          style={{ maxWidth: "var(--nt-read-width)" }}
        >
          <Compass className="mx-auto h-9 w-9 text-accent opacity-80" />
          <h2 className="mt-3 text-base font-semibold text-ink">{t("No Active Mission Board Yet")}</h2>
          <p className="mx-auto mt-1.5 max-w-lg text-xs leading-relaxed text-ink-muted">
            On multi-step or long-horizon exploration tasks, NanoTask dynamically maintains phases,
            verified discoveries (with evidence), ruled-out dead ends, and replans here via{" "}
            <code className="font-mono text-accent">mission_update</code>.
          </p>
        </div>
      </div>
    );
  }

  const totalPhases = mission.phases.length;
  const donePhases = mission.phases.filter((p) => p.status === "completed").length;
  const pct = totalPhases > 0 ? Math.round((donePhases / totalPhases) * 100) : 0;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-5">
      <div className="mx-auto w-full space-y-5" style={{ maxWidth: "var(--nt-read-width)" }}>
        <div className="rounded-2xl border border-line bg-surface p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Compass className="h-5 w-5 text-accent" />
              <h2 className="text-base font-semibold text-ink">{t("Mission Control & Dynamic Plan")}</h2>
            </div>
            <div className="flex items-center gap-2 font-mono text-xs text-ink-muted">
              {runId && <span>{runId}</span>}
              {turn > 0 && <span>· Turn {turn}</span>}
              {status && (
                <span className="rounded-md border border-line bg-codebg px-2 py-0.5 text-ink-secondary">
                  {status}
                </span>
              )}
            </div>
          </div>

          {mission.goal && <p className="mt-2.5 break-words text-sm leading-relaxed text-ink [overflow-wrap:anywhere]">{mission.goal}</p>}

          {totalPhases > 0 && (
            <div className="mt-4 space-y-1.5">
              <div className="flex justify-between text-xs text-ink-muted">
                <span>Phase Progress ({donePhases}/{totalPhases} completed)</span>
                <span className="font-mono">{pct}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-codebg">
                <div className="h-full bg-ok transition-all" style={{ width: `${pct}%` }} />
              </div>
            </div>
          )}
        </div>

        {mission.phases.length > 0 && (
          <div className="rounded-2xl border border-line bg-surface p-5">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Dynamic Phases ({mission.phases.length})
            </h3>
            <div className="space-y-2.5">
              {mission.phases.map((p, idx) => {
                const isDone = p.status === "completed";
                const isActive = p.status === "in_progress";
                const isSkipped = p.status === "skipped";
                return (
                  <div
                    key={p.id}
                    className={`rounded-xl border p-3.5 ${
                      isActive ? "border-accent/50 bg-accent-soft/40" : "border-line bg-canvas/70"
                    }`}
                  >
                    <div className="flex items-start gap-2.5">
                      {isDone ? (
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-ok" />
                      ) : isActive ? (
                        <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-accent" />
                      ) : (
                        <Circle className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className={`min-w-0 break-words text-sm font-semibold [overflow-wrap:anywhere] ${isSkipped ? "text-ink-muted line-through" : "text-ink"}`}>
                            Phase {idx + 1}: {p.title}
                          </span>
                          <span
                            className={`shrink-0 rounded px-2 py-0.5 font-mono text-[10px] uppercase ${
                              isDone
                                ? "bg-ok/15 text-ok"
                                : isActive
                                  ? "bg-accent/20 text-accent"
                                  : "bg-codebg text-ink-muted"
                            }`}
                          >
                            {p.status}
                          </span>
                        </div>
                        {p.objective && (
                          <div className="break-words text-xs text-ink-secondary [overflow-wrap:anywhere]">
                            <span className="font-medium text-ink-muted">{t("Objective: ")}</span>
                            {p.objective}
                          </div>
                        )}
                        {p.outcome && (
                          <div className="break-words text-xs text-ok [overflow-wrap:anywhere]">
                            <span className="font-medium">{t("Outcome: ")}</span>
                            {p.outcome}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-4 @3xl/center:grid-cols-2">
          <div className="min-w-0 rounded-2xl border border-line bg-surface p-4">
            <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-ok">
              <Lightbulb className="h-4 w-4 shrink-0" />
              {t("Verified Discoveries & Hypotheses")} ({mission.discoveries.length})
            </div>
            {mission.discoveries.length === 0 ? (
              <div className="text-xs text-ink-muted">{t("No discoveries recorded yet.")}</div>
            ) : (
              <div className="space-y-2 text-xs">
                {mission.discoveries.map((d) => (
                  <div key={d.id} className="min-w-0 overflow-hidden rounded-xl border border-line bg-codebg p-2.5 text-ink">
                    <div className="flex min-w-0 items-start justify-between gap-2">
                      <span className="min-w-0 flex-1 break-words [overflow-wrap:anywhere]">{d.fact}</span>
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] ${
                          d.status === "verified" ? "bg-ok/15 text-ok" : "bg-warn/15 text-warn"
                        }`}
                      >
                        {d.status}
                      </span>
                    </div>
                    {d.evidence && (
                      <div className="mt-1 break-words font-mono text-[11px] text-ink-muted [overflow-wrap:anywhere]">
                        Evidence: {d.evidence}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="min-w-0 space-y-4">
            <div className="min-w-0 rounded-2xl border border-line bg-surface p-4">
              <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-bad">
                <Ban className="h-4 w-4 shrink-0" />
                Ruled-Out Dead Ends ({mission.dead_ends.length})
              </div>
              {mission.dead_ends.length === 0 ? (
                <div className="text-xs text-ink-muted">{t("No dead ends recorded.")}</div>
              ) : (
                <ul className="space-y-1.5 text-xs text-ink-secondary">
                  {mission.dead_ends.map((de, i) => (
                    <li key={i} className="break-words rounded-lg border border-bad/25 bg-bad/5 px-3 py-2 text-bad [overflow-wrap:anywhere]">
                      × {de}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {(mission.open_questions.length > 0 || mission.replan_log.length > 0) && (
              <div className="min-w-0 rounded-2xl border border-line bg-surface p-4">
                {mission.open_questions.length > 0 && (
                  <div className="mb-3">
                    <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-warn">
                      <HelpCircle className="h-3.5 w-3.5 shrink-0" />
                      {t("Open Questions")} ({mission.open_questions.length})
                    </div>
                    <ul className="space-y-1 text-xs text-ink-secondary">
                      {mission.open_questions.map((q, i) => (
                        <li key={i} className="break-words [overflow-wrap:anywhere]">? {q}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {mission.replan_log.length > 0 && (
                  <div>
                    <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-accent">
                      <RefreshCw className="h-3.5 w-3.5 shrink-0" />
                      Dynamic Replan Log ({mission.replan_log.length})
                    </div>
                    <ul className="space-y-1 text-xs text-ink-secondary">
                      {mission.replan_log.map((r, i) => (
                        <li key={i} className="break-words [overflow-wrap:anywhere]">↻ {r}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

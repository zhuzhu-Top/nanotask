import { ChevronDown, ChevronRight, ShieldCheck } from "lucide-react";
import { t } from "../i18n";

interface Props {
  systemPrompt: string;
  tools: string[];
  showSystemPrompt: boolean;
  compactTools: boolean;
  onToggleSystemPrompt: () => void;
  onToggleCompactTools: () => void;
}

export function SystemPromptBar({
  systemPrompt,
  tools,
  showSystemPrompt,
  compactTools,
  onToggleSystemPrompt,
  onToggleCompactTools,
}: Props) {
  if (!systemPrompt) return null;
  return (
    <div className="overflow-hidden rounded-xl border border-line bg-surface/60 text-sm">
      <div className="flex w-full items-center justify-between px-4 py-2 text-left text-xs text-ink-secondary">
        <button
          type="button"
          onClick={onToggleSystemPrompt}
          className="flex items-center gap-2 transition hover:text-ink"
        >
          {showSystemPrompt ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          <ShieldCheck className="h-4 w-4 text-accent" />
          {t("System Prompt & Active Tools ({n})", { n: tools.length })}
        </button>
        <button
          type="button"
          onClick={onToggleCompactTools}
          title={t("Switch between full tool cards and compact phase-focused view")}
          className={`rounded-md border px-2 py-0.5 font-mono text-[11px] transition ${
            compactTools ? "border-accent bg-accent-soft text-accent" : "border-line bg-canvas text-ink-muted hover:text-ink"
          }`}
        >
          {compactTools ? t("View: Phase Focus") : t("View: Detailed")}
        </button>
      </div>
      {showSystemPrompt && (
        <div className="space-y-3 border-t border-line px-4 py-3">
          <pre className="nt-code whitespace-pre-wrap break-words rounded-lg border border-line bg-codebg p-3 text-ink-secondary">
            {systemPrompt}
          </pre>
          {tools.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {tools.map((item) => (
                <span key={item} className="rounded-md border border-line bg-codebg px-2 py-0.5 font-mono text-xs text-accent">
                  {item}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

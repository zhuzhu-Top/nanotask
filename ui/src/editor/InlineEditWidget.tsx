import { useState } from "react";
import { Check, Loader2, Sparkles, X } from "lucide-react";
import { t } from "../i18n";
import { apiFetch } from "../transport/apiClient";

interface Props {
  open: boolean;
  hostId: string;
  filePath: string;
  content: string;
  selection: string;
  startLine: number;
  endLine: number;
  token: string;
  onAccept: (replacement: string) => void;
  onClose: () => void;
}

export function InlineEditWidget({
  open,
  hostId,
  filePath,
  content,
  selection,
  startLine,
  endLine,
  token,
  onAccept,
  onClose,
}: Props) {
  const [instruction, setInstruction] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [resultText, setResultText] = useState("");
  const [error, setError] = useState("");

  if (!open) return null;

  const generate = async () => {
    const clean = instruction.trim();
    if (!clean) return;
    setStreaming(true);
    setResultText("");
    setError("");
    try {
      const resp = await apiFetch("/api/ai/inline-edit", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          host_id: hostId,
          path: filePath,
          instruction: clean,
          content,
          selection,
          start_line: startLine,
          end_line: endLine,
        }),
      });
      if (!resp.ok || !resp.body) {
        const msg = await resp.text();
        throw new Error(msg || `HTTP ${resp.status}`);
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let acc = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split("\n\n");
        buf = parts.pop() ?? "";
        for (const part of parts) {
          for (const line of part.split("\n")) {
            if (!line.startsWith("data:")) continue;
            const payload = JSON.parse(line.slice(5).trim()) as {
              delta?: string;
              done?: boolean;
              text?: string;
              error?: string;
            };
            if (payload.error) throw new Error(payload.error);
            if (payload.delta) {
              acc += payload.delta;
              setResultText(acc);
            }
            if (payload.done && typeof payload.text === "string") {
              acc = payload.text;
              setResultText(acc);
            }
          }
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setStreaming(false);
    }
  };

  return (
    <div className="mx-3 mt-2 rounded-xl border border-accent/50 bg-surface p-3 text-xs shadow-xl">
      <div className="flex items-center gap-2">
        <Sparkles className="h-4 w-4 shrink-0 text-accent" />
        <span className="font-mono text-[11px] text-ink-muted">
          {selection ? `L${startLine}-L${endLine}` : t("Full file")}
        </span>
        <input
          autoFocus
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              onClose();
            } else if (e.key === "Enter" && !streaming) {
              e.preventDefault();
              if (resultText && !instruction.trim()) onAccept(resultText);
              else void generate();
            }
          }}
          placeholder={t("Describe the edit (Ctrl+K inline AI edit)...")}
          className="flex-1 rounded-lg border border-line-strong bg-canvas px-2.5 py-1.5 text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          disabled={streaming || !instruction.trim()}
          onClick={() => void generate()}
          className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
        >
          {streaming && <Loader2 className="h-3 w-3 animate-spin" />}
          {streaming ? t("Generating...") : t("Edit")}
        </button>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {error && <div className="mt-2 rounded bg-bad/10 px-2.5 py-1.5 text-bad">{error}</div>}

      {resultText && (
        <div className="mt-2 space-y-2">
          <pre className="nt-code max-h-48 overflow-auto rounded-lg border border-line bg-codebg p-2.5 text-ink">
            {resultText}
          </pre>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setResultText("");
                onClose();
              }}
              className="rounded-lg border border-line px-3 py-1 text-ink-secondary hover:bg-surface-hover"
            >
              {t("Reject")}
            </button>
            <button
              type="button"
              disabled={streaming}
              onClick={() => {
                onAccept(resultText);
                setResultText("");
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-ok px-3 py-1 font-semibold text-white hover:opacity-90 disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" /> {t("Accept")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

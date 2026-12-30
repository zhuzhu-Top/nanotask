import { useCallback, useEffect, useRef, useState } from "react";
import type { TerminalEntryView, TerminalSuggestion } from "../shared/workspaceTypes";
import { apiFetch } from "../transport/apiClient";
import { loadHostHistory } from "./xtermTheme";

export function useTerminalCompletions(token: string, activeEntry: TerminalEntryView | null) {
  const [suggestions, setSuggestions] = useState<TerminalSuggestion[]>([]);
  const activeEntryRef = useRef<TerminalEntryView | null>(activeEntry);
  const lineBufRef = useRef("");
  const completeTimerRef = useRef<number | null>(null);
  const suggestionsRef = useRef<TerminalSuggestion[]>([]);

  useEffect(() => {
    activeEntryRef.current = activeEntry;
  }, [activeEntry]);

  useEffect(() => {
    suggestionsRef.current = suggestions;
  }, [suggestions]);

  const fetchCompletions = useCallback(
    async (line: string) => {
      const entry = activeEntryRef.current;
      if (!entry || entry.read_only) {
        setSuggestions([]);
        return;
      }
      const trimmed = line.trimStart();
      const historyMatches: TerminalSuggestion[] = [];
      if (trimmed) {
        const low = trimmed.toLowerCase();
        for (const cmd of loadHostHistory(entry.host_id)) {
          if (cmd.toLowerCase().startsWith(low) && cmd.toLowerCase() !== low) {
            historyMatches.push({
              label: cmd,
              insert_text: cmd.slice(trimmed.length),
              kind: "history",
              detail: "history",
            });
            if (historyMatches.length >= 3) break;
          }
        }
      }
      try {
        const resp = await apiFetch(
          `/api/terminals/${encodeURIComponent(entry.terminal_id)}/complete`,
          {
            method: "POST",
            token,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ line }),
          }
        );
        if (!resp.ok) {
          setSuggestions(historyMatches);
          return;
        }
        const data = (await resp.json()) as { suggestions?: TerminalSuggestion[] };
        const merged = [...historyMatches];
        const seen = new Set(merged.map((m) => m.label));
        for (const item of data.suggestions ?? []) {
          if (!seen.has(item.label)) {
            seen.add(item.label);
            merged.push(item);
          }
        }
        setSuggestions(merged.slice(0, 7));
      } catch {
        setSuggestions(historyMatches);
      }
    },
    [token]
  );

  const scheduleCompletions = useCallback(
    (line: string) => {
      if (completeTimerRef.current !== null) window.clearTimeout(completeTimerRef.current);
      if (!line.trim()) {
        setSuggestions([]);
        return;
      }
      completeTimerRef.current = window.setTimeout(() => void fetchCompletions(line), 110);
    },
    [fetchCompletions]
  );

  const clearCompletions = useCallback(() => {
    if (completeTimerRef.current !== null) {
      window.clearTimeout(completeTimerRef.current);
      completeTimerRef.current = null;
    }
    lineBufRef.current = "";
    setSuggestions([]);
  }, []);

  return {
    suggestions,
    suggestionsRef,
    lineBufRef,
    activeEntryRef,
    fetchCompletions,
    scheduleCompletions,
    clearCompletions,
  };
}

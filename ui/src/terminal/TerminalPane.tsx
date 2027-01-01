import { FitAddon } from "@xterm/addon-fit";
import { SearchAddon } from "@xterm/addon-search";
import { Terminal as XTerm } from "@xterm/xterm";
import { ChevronDown, ChevronUp, Search, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { t as tr } from "../i18n";
import type { TerminalEntryView, TerminalSuggestion } from "../shared/workspaceTypes";
import { wsUrl } from "../transport/apiClient";
import { TerminalViewport } from "./TerminalViewport";
import { useTerminalCompletions } from "./useTerminalCompletions";
import { buildXtermTheme, saveHostHistory } from "./xtermTheme";

const FILE_LINE_RE = /([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,10}):(\d+)(?::(\d+))?/g;

async function writeTerminalClipboard(text: string): Promise<void> {
  if (!text) return;
  if (window.nanotaskDesktop?.clipboardWrite) {
    await window.nanotaskDesktop.clipboardWrite(text);
    return;
  }
  await navigator.clipboard.writeText(text);
}

async function readTerminalClipboard(): Promise<string> {
  if (window.nanotaskDesktop?.clipboardRead) {
    return await window.nanotaskDesktop.clipboardRead();
  }
  return await navigator.clipboard.readText();
}

export interface TerminalPaneHandle {
  clear: () => void;
  readVisibleText: () => string;
  getDimensions: () => { cols: number; rows: number };
}

interface Props {
  terminalId: string;
  entry: TerminalEntryView | null;
  token: string;
  focused: boolean;
  searchOpen: boolean;
  onFocusPane: () => void;
  onCloseSearch: () => void;
  onConnectionChange?: (connected: boolean) => void;
  onSessionExited: () => void;
  onKillOrDelete: (terminalId: string) => void;
  onOpenFile?: (path: string, host?: string, line?: number) => void;
  registerHandle?: (handle: TerminalPaneHandle | null) => void;
}

export function TerminalPane({
  terminalId,
  entry,
  token,
  focused,
  searchOpen,
  onFocusPane,
  onCloseSearch,
  onConnectionChange,
  onSessionExited,
  onKillOrDelete,
  onOpenFile,
  registerHandle,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const xtermRef = useRef<XTerm | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const searchRef = useRef<SearchAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const readOnlyRef = useRef(Boolean(entry?.read_only));
  const replayingRef = useRef(false);
  const onOpenFileRef = useRef(onOpenFile);
  onOpenFileRef.current = onOpenFile;
  const onConnectionChangeRef = useRef(onConnectionChange);
  onConnectionChangeRef.current = onConnectionChange;
  const onSessionExitedRef = useRef(onSessionExited);
  onSessionExitedRef.current = onSessionExited;
  const focusedRef = useRef(focused);
  focusedRef.current = focused;

  const [searchQuery, setSearchQuery] = useState("");

  useEffect(() => {
    readOnlyRef.current = Boolean(entry?.read_only);
  }, [entry]);

  const {
    suggestions,
    suggestionsRef,
    lineBufRef,
    activeEntryRef,
    fetchCompletions,
    scheduleCompletions,
    clearCompletions,
  } = useTerminalCompletions(token, entry);

  useEffect(() => {
    registerHandle?.({
      clear: () => xtermRef.current?.clear(),
      readVisibleText: () => {
        const term = xtermRef.current;
        if (!term) return "";
        const buf = term.buffer.active;
        const start = Math.max(0, buf.length - 120);
        const lines: string[] = [];
        for (let i = start; i < buf.length; i++) {
          const line = buf.getLine(i);
          if (line) lines.push(line.translateToString(true));
        }
        return lines.join("\n").trim();
      },
      getDimensions: () => {
        try {
          fitRef.current?.fit();
        } catch {
          // ignore
        }
        return {
          cols: xtermRef.current?.cols ?? 80,
          rows: xtermRef.current?.rows ?? 16,
        };
      },
    });
    return () => registerHandle?.(null);
  }, [registerHandle]);

  const applySuggestion = useCallback(
    (item: TerminalSuggestion) => {
      const ws = wsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN || readOnlyRef.current) return;
      ws.send(JSON.stringify({ type: "input", data: item.insert_text }));
      lineBufRef.current += item.insert_text;
      xtermRef.current?.focus();
      scheduleCompletions(lineBufRef.current);
    },
    [lineBufRef, scheduleCompletions]
  );

  useEffect(() => {
    const el = containerRef.current;
    if (!el || (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent))) return;

    const term = new XTerm({
      cursorBlink: true,
      fontSize: 13,
      lineHeight: 1.3,
      fontFamily: "var(--nt-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace)",
      scrollback: 5000,
      convertEol: false,
      theme: buildXtermTheme(),
    });
    const fitAddon = new FitAddon();
    const searchAddon = new SearchAddon();
    term.loadAddon(fitAddon);
    term.loadAddon(searchAddon);
    term.open(el);
    xtermRef.current = term;
    fitRef.current = fitAddon;
    searchRef.current = searchAddon;

    const linkDisp = term.registerLinkProvider({
      provideLinks(lineNumber, callback) {
        const line = term.buffer.active.getLine(lineNumber - 1);
        if (!line) return callback(undefined);
        const text = line.translateToString(false);
        const links: Array<{
          range: { start: { x: number; y: number }; end: { x: number; y: number } };
          text: string;
          activate: () => void;
        }> = [];
        FILE_LINE_RE.lastIndex = 0;
        let m: RegExpExecArray | null;
        while ((m = FILE_LINE_RE.exec(text)) !== null) {
          const rawPath = m[1];
          const lineNo = Number(m[2]);
          const startX = m.index + 1;
          const endX = m.index + m[0].length;
          links.push({
            range: { start: { x: startX, y: lineNumber }, end: { x: endX, y: lineNumber } },
            text: m[0],
            activate: () => {
              onOpenFileRef.current?.(rawPath, activeEntryRef.current?.host_id, lineNo);
            },
          });
        }
        callback(links.length > 0 ? links : undefined);
      },
    });

    const doFit = () => {
      try {
        fitAddon.fit();
        const ws = wsRef.current;
        if (ws && ws.readyState === WebSocket.OPEN && !readOnlyRef.current) {
          ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
        }
      } catch {
        // ignore layout race
      }
    };
    window.requestAnimationFrame(doFit);

    const dataDisp = term.onData((data) => {
      const ws = wsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN || readOnlyRef.current || replayingRef.current) return;
      if (/^\x1b\[(\?[0-9;]*c|>[0-9;]*c|[0-9]+;[0-9]+R|[IO])$/.test(data)) return;
      term.scrollToBottom();
      ws.send(JSON.stringify({ type: "input", data }));
      if (data === "\r" || data === "\n") {
        const cur = activeEntryRef.current;
        if (cur && lineBufRef.current.trim()) saveHostHistory(cur.host_id, lineBufRef.current);
        clearCompletions();
      } else if (data === "\x03" || data === "\x15" || data.startsWith("\x1b")) {
        clearCompletions();
      } else if (data === "\x7f" || data === "\b") {
        lineBufRef.current = lineBufRef.current.slice(0, -1);
        scheduleCompletions(lineBufRef.current);
      } else if (data === "\t") {
        scheduleCompletions(lineBufRef.current);
      } else if (data.length > 0 && data.charCodeAt(0) >= 32) {
        lineBufRef.current += data;
        scheduleCompletions(lineBufRef.current);
      }
    });

    term.attachCustomKeyEventHandler((ev: KeyboardEvent) => {
      if (ev.type === "keydown" && ev.key === "Tab") {
        ev.preventDefault();
        return true;
      }
      if (ev.type === "keydown" && ev.ctrlKey && ev.code === "Space") {
        ev.preventDefault();
        const cur = suggestionsRef.current;
        if (cur.length > 0) applySuggestion(cur[0]);
        else void fetchCompletions(lineBufRef.current);
        return false;
      }
      const mod = ev.ctrlKey || ev.metaKey;
      const key = ev.key.toLowerCase();
      if (ev.type === "keydown" && mod && key === "c") {
        if (term.hasSelection()) {
          ev.preventDefault();
          ev.stopPropagation();
          void writeTerminalClipboard(term.getSelection());
          term.clearSelection();
          return false;
        }
        return !ev.shiftKey;
      }
      if (ev.type === "keydown" && mod && key === "v") {
        ev.preventDefault();
        ev.stopPropagation();
        if (!readOnlyRef.current) {
          void readTerminalClipboard().then((txt) => {
            if (txt) term.paste(txt);
          });
        }
        return false;
      }
      return true;
    });

    const onCopyEvent = (ev: ClipboardEvent) => {
      if (!term.hasSelection()) return;
      ev.preventDefault();
      ev.clipboardData?.setData("text/plain", term.getSelection());
    };
    const onContextMenu = (ev: MouseEvent) => {
      ev.preventDefault();
      if (term.hasSelection()) {
        void writeTerminalClipboard(term.getSelection());
        term.clearSelection();
      } else if (!readOnlyRef.current) {
        void readTerminalClipboard().then((txt) => {
          if (txt) term.paste(txt);
        });
      }
    };
    el.addEventListener("copy", onCopyEvent);
    el.addEventListener("contextmenu", onContextMenu);

    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => window.requestAnimationFrame(doFit)) : null;
    ro?.observe(el);
    const mo = typeof MutationObserver !== "undefined" ? new MutationObserver(() => { term.options.theme = buildXtermTheme(); }) : null;
    mo?.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "style", "class"] });

    return () => {
      el.removeEventListener("copy", onCopyEvent);
      el.removeEventListener("contextmenu", onContextMenu);
      clearCompletions();
      linkDisp.dispose();
      dataDisp.dispose();
      ro?.disconnect();
      mo?.disconnect();
      term.dispose();
      xtermRef.current = null;
      fitRef.current = null;
      searchRef.current = null;
    };
  }, [activeEntryRef, applySuggestion, clearCompletions, fetchCompletions, lineBufRef, scheduleCompletions, suggestionsRef]);

  useEffect(() => {
    clearCompletions();
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    onConnectionChangeRef.current?.(false);
    const term = xtermRef.current;
    if (term) {
      term.reset();
      term.options.theme = buildXtermTheme();
    }
    if (!terminalId || (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent))) return;

    const ws = new WebSocket(wsUrl(`/ws/terminal/${encodeURIComponent(terminalId)}`, token));
    wsRef.current = ws;

    ws.onopen = () => {
      onConnectionChangeRef.current?.(true);
      try {
        fitRef.current?.fit();
        if (xtermRef.current && !readOnlyRef.current) {
          ws.send(JSON.stringify({ type: "resize", cols: xtermRef.current.cols, rows: xtermRef.current.rows }));
        }
        if (focusedRef.current) xtermRef.current?.focus();
      } catch {
        // ignore
      }
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as { type?: string; data?: string; message?: string };
        if (msg.type === "replay" && typeof msg.data === "string") {
          replayingRef.current = true;
          xtermRef.current?.write(msg.data, () => {
            replayingRef.current = false;
            xtermRef.current?.scrollToBottom();
          });
        } else if (msg.type === "output" && typeof msg.data === "string") {
          xtermRef.current?.write(msg.data, () => {
            xtermRef.current?.scrollToBottom();
          });
        } else if (msg.type === "exit") {
          onSessionExitedRef.current();
        } else if (msg.type === "error" && msg.message) {
          xtermRef.current?.writeln(`\x1b[31m${msg.message}\x1b[0m`);
        }
      } catch {
        // ignore
      }
    };

    ws.onclose = () => onConnectionChangeRef.current?.(false);
    return () => {
      ws.close();
      if (wsRef.current === ws) wsRef.current = null;
    };
  }, [terminalId, token, clearCompletions]);

  useEffect(() => {
    const id = window.requestAnimationFrame(() => {
      try {
        fitRef.current?.fit();
        const ws = wsRef.current;
        if (ws && ws.readyState === WebSocket.OPEN && !readOnlyRef.current && xtermRef.current) {
          ws.send(JSON.stringify({ type: "resize", cols: xtermRef.current.cols, rows: xtermRef.current.rows }));
        }
      } catch {
        // ignore
      }
    });
    return () => window.cancelAnimationFrame(id);
  }, [entry?.terminal_id, entry?.read_only, searchOpen]);

  return (
    <div
      onMouseDown={onFocusPane}
      className={`relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden ${focused ? "ring-1 ring-inset ring-accent/35" : ""}`}
    >
      {searchOpen && focused && (
        <div className="flex shrink-0 items-center gap-1.5 border-b border-line bg-surface px-2.5 py-1 text-xs">
          <Search className="h-3.5 w-3.5 text-accent" />
          <input
            autoFocus
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              if (e.target.value) searchRef.current?.findNext(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                if (e.shiftKey) searchRef.current?.findPrevious(searchQuery);
                else searchRef.current?.findNext(searchQuery);
              } else if (e.key === "Escape") {
                onCloseSearch();
              }
            }}
            placeholder={tr("Find in terminal...")}
            className="min-w-0 flex-1 bg-transparent text-ink placeholder-ink-muted focus:outline-none"
          />
          <button type="button" onClick={() => searchRef.current?.findPrevious(searchQuery)} className="rounded p-0.5 text-ink-muted hover:text-ink">
            <ChevronUp className="h-3.5 w-3.5" />
          </button>
          <button type="button" onClick={() => searchRef.current?.findNext(searchQuery)} className="rounded p-0.5 text-ink-muted hover:text-ink">
            <ChevronDown className="h-3.5 w-3.5" />
          </button>
          <button type="button" onClick={onCloseSearch} className="rounded p-0.5 text-ink-muted hover:text-ink">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <TerminalViewport
        activeEntry={entry}
        suggestions={suggestions}
        containerRef={containerRef}
        onFocusTerminal={() => {
          onFocusPane();
          xtermRef.current?.focus();
        }}
        onApplySuggestion={applySuggestion}
        onFetchCompletions={() => void fetchCompletions(lineBufRef.current)}
        onKillOrDelete={onKillOrDelete}
      />
    </div>
  );
}

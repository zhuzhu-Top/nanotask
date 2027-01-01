import "@xterm/xterm/css/xterm.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { HostView } from "../generated/protocol";
import type { TerminalEntryView, TerminalSuggestion } from "../shared/workspaceTypes";
import { apiFetch } from "../transport/apiClient";
import { TerminalPane, type TerminalPaneHandle } from "./TerminalPane";
import { TerminalSessionRail } from "./TerminalSessionRail";
import { TerminalToolbar } from "./TerminalToolbar";

export type { TerminalEntryView, TerminalSuggestion };

interface Props {
  hostId: string;
  hosts: HostView[];
  token: string;
  isDrawer?: boolean;
  maximized?: boolean;
  onToggleMaximize?: () => void;
  onCloseDrawer?: () => void;
  onAttachOutput?: (label: string, content: string) => void;
  onRunningCountChange?: (runningCount: number) => void;
  onOpenFile?: (path: string, host?: string, line?: number) => void;
}

export function TerminalPanel({
  hostId,
  hosts,
  token,
  isDrawer = false,
  maximized = false,
  onToggleMaximize,
  onCloseDrawer,
  onAttachOutput,
  onRunningCountChange,
  onOpenFile,
}: Props) {
  const [terminals, setTerminals] = useState<TerminalEntryView[]>([]);
  const [primaryId, setPrimaryId] = useState("");
  const [splitId, setSplitId] = useState("");
  const [focusedPane, setFocusedPane] = useState<"primary" | "split">("primary");
  const [spawnHostId, setSpawnHostId] = useState<string>(hostId || "local");
  const [showFinished, setShowFinished] = useState(false);
  const [creating, setCreating] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [wsConnected, setWsConnected] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [railOpen, setRailOpen] = useState(true);

  const autoSpawnedRef = useRef(false);
  const prevHostIdRef = useRef(hostId);
  const primaryHandleRef = useRef<TerminalPaneHandle | null>(null);
  const splitHandleRef = useRef<TerminalPaneHandle | null>(null);

  useEffect(() => {
    if (prevHostIdRef.current !== hostId) {
      prevHostIdRef.current = hostId;
      if (hostId && hosts.some((h) => h.id === hostId)) setSpawnHostId(hostId);
    } else if (!hosts.some((h) => h.id === spawnHostId)) {
      setSpawnHostId("local");
    }
  }, [hostId, hosts, spawnHostId]);

  const activeId = focusedPane === "split" && splitId ? splitId : primaryId;
  const activeEntry = useMemo(
    () => terminals.find((t) => t.terminal_id === activeId) ?? null,
    [terminals, activeId]
  );
  const primaryEntry = useMemo(
    () => terminals.find((t) => t.terminal_id === primaryId) ?? null,
    [terminals, primaryId]
  );
  const splitEntry = useMemo(
    () => terminals.find((t) => t.terminal_id === splitId) ?? null,
    [terminals, splitId]
  );

  const assignSelectedId = useCallback(
    (nextId: string) => {
      if (focusedPane === "split" && splitId) setSplitId(nextId);
      else setPrimaryId(nextId);
    },
    [focusedPane, splitId]
  );

  const refreshTerminals = useCallback(async () => {
    try {
      const resp = await apiFetch("/api/terminals", { token });
      if (!resp.ok) return;
      const data = (await resp.json()) as { terminals?: TerminalEntryView[] };
      const list = data.terminals ?? [];
      setTerminals(list);
      onRunningCountChange?.(list.filter((t) => t.status === "running").length);
      setPrimaryId((prev) => {
        if (prev && list.some((t) => t.terminal_id === prev)) return prev;
        const firstActive = list.find((t) => t.kind === "pty" || t.status === "running");
        return firstActive?.terminal_id ?? list[0]?.terminal_id ?? "";
      });
      setSplitId((prev) => (prev && list.some((t) => t.terminal_id === prev) ? prev : ""));
    } catch {
      // ignore offline fixture / test fetch error
    }
  }, [token, onRunningCountChange]);

  const createNewTerminal = useCallback(
    async (targetHostId?: string, intoSplit = false): Promise<string> => {
      const chosenHost = targetHostId || spawnHostId || hostId || "local";
      setCreating(true);
      setErrorMsg("");
      try {
        const dims = (intoSplit ? splitHandleRef.current : primaryHandleRef.current)?.getDimensions() ?? { cols: 100, rows: 16 };
        const resp = await apiFetch("/api/terminals", {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_id: chosenHost, cols: dims.cols, rows: dims.rows }),
        });
        const data = (await resp.json()) as { ok?: boolean; terminal?: TerminalEntryView; error?: string };
        if (!resp.ok || !data.terminal) {
          setErrorMsg(data.error || `Failed to start terminal on ${chosenHost} (${resp.status})`);
          return "";
        }
        setTerminals((prev) => [...prev, data.terminal!]);
        if (intoSplit) {
          setSplitId(data.terminal.terminal_id);
          setFocusedPane("split");
        } else {
          assignSelectedId(data.terminal.terminal_id);
        }
        return data.terminal.terminal_id;
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : String(err));
        return "";
      } finally {
        setCreating(false);
      }
    },
    [token, hostId, spawnHostId, assignSelectedId]
  );

  const handleSelectDevice = useCallback(
    async (nextHostId: string) => {
      setSpawnHostId(nextHostId);
      const existing = terminals.find((t) => t.kind === "pty" && t.host_id === nextHostId && t.status === "running");
      if (existing) {
        assignSelectedId(existing.terminal_id);
        return;
      }
      await createNewTerminal(nextHostId);
    },
    [terminals, createNewTerminal, assignSelectedId]
  );

  const toggleSplit = useCallback(async () => {
    if (splitId) {
      setSplitId("");
      setFocusedPane("primary");
      return;
    }
    const otherPty = terminals.find((t) => t.kind === "pty" && t.terminal_id !== primaryId && t.status === "running");
    if (otherPty) {
      setSplitId(otherPty.terminal_id);
      setFocusedPane("split");
      return;
    }
    await createNewTerminal(spawnHostId, true);
  }, [splitId, terminals, primaryId, createNewTerminal, spawnHostId]);

  const killOrDelete = useCallback(
    async (terminalId: string) => {
      try {
        await apiFetch(`/api/terminals/${encodeURIComponent(terminalId)}`, { method: "DELETE", token });
      } catch {
        // ignore
      }
      if (terminalId === splitId) {
        setSplitId("");
        setFocusedPane("primary");
      }
      await refreshTerminals();
    },
    [token, splitId, refreshTerminals]
  );

  const clearFinished = useCallback(async () => {
    try {
      await apiFetch("/api/terminals/clear-finished", { method: "POST", token });
    } catch {
      // ignore
    }
    await refreshTerminals();
  }, [token, refreshTerminals]);

  useEffect(() => {
    void refreshTerminals();
    const timer = window.setInterval(() => void refreshTerminals(), 2000);
    return () => window.clearInterval(timer);
  }, [refreshTerminals]);

  useEffect(() => {
    if (autoSpawnedRef.current || creating) return;
    if (terminals.some((t) => t.kind === "pty")) {
      autoSpawnedRef.current = true;
      return;
    }
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) return;
    const timer = window.setTimeout(() => {
      if (!autoSpawnedRef.current) {
        autoSpawnedRef.current = true;
        void createNewTerminal("local");
      }
    }, 400);
    return () => window.clearTimeout(timer);
  }, [terminals, creating, createNewTerminal]);

  const attachCurrentTerminalToChat = () => {
    if (!onAttachOutput || !activeEntry) return;
    const handle = focusedPane === "split" && splitId ? splitHandleRef.current : primaryHandleRef.current;
    const text = handle?.readVisibleText() ?? "";
    if (text) onAttachOutput(`Terminal: ${activeEntry.title}`, text);
  };

  const ptyEntries = terminals.filter((t) => t.kind === "pty");
  const runningTasks = terminals.filter((t) => t.kind !== "pty" && t.status === "running");
  const finishedTasks = terminals.filter((t) => t.kind !== "pty" && t.status !== "running");

  return (
    <div className="@container/term flex h-full min-h-0 flex-col bg-codebg text-ink">
      <TerminalToolbar
        activeEntry={activeEntry}
        wsConnected={wsConnected}
        spawnHostId={spawnHostId}
        hosts={hosts}
        creating={creating}
        isDrawer={isDrawer}
        maximized={maximized}
        splitOpen={Boolean(splitId)}
        searchOpen={searchOpen}
        railOpen={railOpen}
        canAttachOutput={Boolean(onAttachOutput)}
        onSelectDevice={(id) => void handleSelectDevice(id)}
        onCreateNew={(id) => void createNewTerminal(id)}
        onToggleSplit={() => void toggleSplit()}
        onToggleSearch={() => setSearchOpen((v) => !v)}
        onToggleRail={() => setRailOpen((v) => !v)}
        onAttachOutput={attachCurrentTerminalToChat}
        onClearViewport={() =>
          (focusedPane === "split" && splitId ? splitHandleRef.current : primaryHandleRef.current)?.clear()
        }
        onRefresh={() => void refreshTerminals()}
        onKillOrDelete={(id) => void killOrDelete(id)}
        onToggleMaximize={onToggleMaximize}
        onCloseDrawer={onCloseDrawer}
      />

      {errorMsg && <div className="shrink-0 border-b border-bad/40 bg-bad/10 px-3 py-1 text-xs text-bad">{errorMsg}</div>}

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="flex min-w-0 flex-1 divide-x divide-line overflow-hidden">
          <TerminalPane
            terminalId={primaryId}
            entry={primaryEntry}
            token={token}
            focused={focusedPane === "primary" || !splitId}
            searchOpen={searchOpen}
            onFocusPane={() => setFocusedPane("primary")}
            onCloseSearch={() => setSearchOpen(false)}
            onConnectionChange={(c) => {
              if (focusedPane === "primary" || !splitId) setWsConnected(c);
            }}
            onSessionExited={() => void refreshTerminals()}
            onKillOrDelete={(id) => void killOrDelete(id)}
            onOpenFile={onOpenFile}
            registerHandle={(h) => {
              primaryHandleRef.current = h;
            }}
          />

          {splitId && (
            <TerminalPane
              terminalId={splitId}
              entry={splitEntry}
              token={token}
              focused={focusedPane === "split"}
              searchOpen={searchOpen}
              onFocusPane={() => setFocusedPane("split")}
              onCloseSearch={() => setSearchOpen(false)}
              onConnectionChange={(c) => {
                if (focusedPane === "split") setWsConnected(c);
              }}
              onSessionExited={() => void refreshTerminals()}
              onKillOrDelete={(id) => void killOrDelete(id)}
              onOpenFile={onOpenFile}
              registerHandle={(h) => {
                splitHandleRef.current = h;
              }}
            />
          )}
        </div>

        {railOpen && (
          <TerminalSessionRail
            activeId={activeId}
            ptyEntries={ptyEntries}
            runningTasks={runningTasks}
            finishedTasks={finishedTasks}
            showFinished={showFinished}
            onToggleFinished={() => setShowFinished((v) => !v)}
            onSelectTerminal={(entry) => {
              assignSelectedId(entry.terminal_id);
              if (entry.kind === "pty") setSpawnHostId(entry.host_id);
            }}
            onSelectTask={assignSelectedId}
            onKillOrDelete={(id) => void killOrDelete(id)}
            onClearFinished={() => void clearFinished()}
          />
        )}
      </div>
    </div>
  );
}

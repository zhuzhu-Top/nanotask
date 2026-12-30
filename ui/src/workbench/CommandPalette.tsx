import { useEffect, useMemo, useState } from "react";
import { Command, FileCode, Search, X } from "lucide-react";
import { t } from "../i18n";
import type { PaletteMode } from "../store/useWorkbenchStore";
import { apiFetch } from "../transport/apiClient";

export interface PaletteCommand {
  id: string;
  label: string;
  shortcut?: string;
  category?: string;
  run: () => void;
}

interface Props {
  mode: PaletteMode;
  hostId: string;
  token: string;
  commands: PaletteCommand[];
  onClose: () => void;
  onOpenFile: (path: string) => void;
}

export function CommandPalette({
  mode,
  hostId,
  token,
  commands,
  onClose,
  onOpenFile,
}: Props) {
  const [query, setQuery] = useState("");
  const [filePaths, setFilePaths] = useState<string[]>([]);
  const [selectedIndex, setSelectedIndex] = useState(0);

  const effectiveIsCommands = mode === "commands" || query.startsWith(">");
  const cleanQuery = query.startsWith(">") ? query.slice(1).trim() : query.trim();

  useEffect(() => {
    if (!mode) return;
    setQuery(mode === "commands" ? ">" : "");
    setSelectedIndex(0);
  }, [mode]);

  useEffect(() => {
    if (!mode || effectiveIsCommands) return;
    let cancelled = false;
    apiFetch(
      `/api/workspace/search?host_id=${encodeURIComponent(hostId)}&q=${encodeURIComponent(cleanQuery)}&limit=40`,
      { token }
    )
      .then((r) => (r.ok ? r.json() : { paths: [] }))
      .then((data: { paths?: string[] }) => {
        if (!cancelled) {
          setFilePaths(data.paths ?? []);
          setSelectedIndex(0);
        }
      })
      .catch(() => {
        if (!cancelled) setFilePaths([]);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, effectiveIsCommands, cleanQuery, hostId, token]);

  const filteredCommands = useMemo(() => {
    const q = cleanQuery.toLowerCase();
    return commands.filter(
      (cmd) =>
        !q ||
        cmd.label.toLowerCase().includes(q) ||
        (cmd.category ?? "").toLowerCase().includes(q)
    );
  }, [commands, cleanQuery]);

  if (!mode) return null;

  const items = effectiveIsCommands
    ? filteredCommands.map((c) => ({ key: c.id, kind: "cmd" as const, cmd: c }))
    : filePaths.map((p) => ({ key: p, kind: "file" as const, path: p }));

  const executeItem = (idx: number) => {
    const picked = items[idx];
    if (!picked) return;
    onClose();
    if (picked.kind === "cmd") picked.cmd.run();
    else onOpenFile(picked.path);
  };

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 pt-16 backdrop-blur-xs"
    >
      <div
        role="dialog"
        aria-label={effectiveIsCommands ? t("Command Palette") : t("Quick Open File")}
        onClick={(e) => e.stopPropagation()}
        className="w-[calc(100%-2rem)] max-w-xl overflow-hidden rounded-2xl border border-line-strong bg-surface shadow-2xl"
      >
        <div className="flex items-center gap-2 border-b border-line px-3.5 py-2.5">
          {effectiveIsCommands ? (
            <Command className="h-4 w-4 shrink-0 text-accent" />
          ) : (
            <Search className="h-4 w-4 shrink-0 text-accent" />
          )}
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                onClose();
              } else if (e.key === "ArrowDown" && items.length > 0) {
                e.preventDefault();
                setSelectedIndex((i) => (i + 1) % items.length);
              } else if (e.key === "ArrowUp" && items.length > 0) {
                e.preventDefault();
                setSelectedIndex((i) => (i - 1 + items.length) % items.length);
              } else if (e.key === "Enter") {
                e.preventDefault();
                executeItem(selectedIndex);
              }
            }}
            placeholder={
              effectiveIsCommands
                ? t("Type a command name...")
                : t("Type a file name to open (prefix with > for commands)...")
            }
            className="flex-1 bg-transparent text-sm text-ink placeholder-ink-muted focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-80 overflow-y-auto p-1.5 text-xs">
          {items.length === 0 ? (
            <div className="px-3 py-6 text-center text-ink-muted">
              {t("No matching items.")}
            </div>
          ) : (
            items.map((item, idx) => {
              const active = idx === selectedIndex;
              if (item.kind === "cmd") {
                return (
                  <button
                    key={item.key}
                    type="button"
                    onMouseEnter={() => setSelectedIndex(idx)}
                    onClick={() => executeItem(idx)}
                    className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left transition ${
                      active ? "bg-accent-soft text-ink" : "text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <span>
                      {item.cmd.category && (
                        <span className="mr-2 font-mono text-[10px] uppercase text-ink-muted">
                          {item.cmd.category}
                        </span>
                      )}
                      <span className="font-medium text-ink">{item.cmd.label}</span>
                    </span>
                    {item.cmd.shortcut && (
                      <kbd className="rounded border border-line bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                        {item.cmd.shortcut}
                      </kbd>
                    )}
                  </button>
                );
              }
              const name = item.path.split("/").pop() || item.path;
              return (
                <button
                  key={item.key}
                  type="button"
                  onMouseEnter={() => setSelectedIndex(idx)}
                  onClick={() => executeItem(idx)}
                  className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left transition ${
                    active ? "bg-accent-soft text-ink" : "text-ink-secondary hover:bg-surface-hover"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />
                    <span className="truncate font-mono font-medium text-ink">{name}</span>
                  </span>
                  <span className="ml-3 truncate font-mono text-[11px] text-ink-muted">{item.path}</span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}

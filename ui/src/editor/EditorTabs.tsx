import { Columns2, FileCode, FileDiff, X } from "lucide-react";
import { t } from "../i18n";
import type { EditorTab } from "../store/useWorkbenchStore";

interface Props {
  tabs: EditorTab[];
  activeTabId: string;
  isActiveGroup: boolean;
  canSplit: boolean;
  canCloseGroup: boolean;
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onSplitGroup: () => void;
  onCloseGroup: () => void;
}

export function EditorTabs({
  tabs,
  activeTabId,
  isActiveGroup,
  canSplit,
  canCloseGroup,
  onSelectTab,
  onCloseTab,
  onSplitGroup,
  onCloseGroup,
}: Props) {
  return (
    <div
      className={`flex h-9 shrink-0 items-center justify-between border-b border-line bg-sidebar px-1 text-xs ${
        isActiveGroup ? "" : "opacity-85"
      }`}
    >
      <div className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto">
        {tabs.map((tab) => {
          const active = tab.id === activeTabId;
          return (
            <div
              key={tab.id}
              className={`group flex h-8 max-w-48 shrink-0 items-center gap-1.5 rounded-t-lg border px-2.5 transition ${
                active
                  ? "border-line border-b-canvas bg-canvas text-ink"
                  : "border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink"
              }`}
            >
              <button
                type="button"
                title={`${tab.hostId}:${tab.path}`}
                onClick={() => onSelectTab(tab.id)}
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
              >
                {tab.kind === "diff" ? (
                  <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />
                ) : (
                  <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />
                )}
                <span className="truncate font-mono text-[11px]">{tab.label}</span>
                {tab.hostId !== "local" && (
                  <span className="shrink-0 rounded bg-codebg px-1 font-mono text-[9px] text-ok">
                    {tab.hostId.replace(/^ssh:\/\//, "")}
                  </span>
                )}
              </button>
              {tab.dirty && (
                <span title={t("Unsaved")} className="h-2 w-2 shrink-0 rounded-full bg-warn" />
              )}
              <button
                type="button"
                aria-label={`Close ${tab.label}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onCloseTab(tab.id);
                }}
                className="rounded p-0.5 text-ink-muted opacity-70 hover:bg-surface hover:text-ink group-hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          );
        })}
      </div>

      <div className="ml-1 flex shrink-0 items-center gap-0.5 pr-1">
        {canSplit && (
          <button
            type="button"
            title={t("Split Editor Right")}
            onClick={onSplitGroup}
            className="rounded p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <Columns2 className="h-3.5 w-3.5" />
          </button>
        )}
        {canCloseGroup && (
          <button
            type="button"
            title={t("Close Split Group")}
            onClick={onCloseGroup}
            className="rounded p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

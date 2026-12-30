import {
  Files,
  GitBranch,
  Layers,
  Network,
  Search,
  Settings,
} from "lucide-react";
import { t } from "../i18n";
import type { SidebarView } from "../store/useWorkbenchStore";

interface Props {
  activeView: SidebarView;
  sidebarOpen: boolean;
  runningSubagentsCount: number;
  onSelectView: (view: SidebarView) => void;
  onOpenSettings: () => void;
}

export function ActivityBar({
  activeView,
  sidebarOpen,
  runningSubagentsCount,
  onSelectView,
  onOpenSettings,
}: Props) {
  const items: { id: SidebarView; label: string; icon: React.ReactNode; badge?: number }[] = [
    { id: "files", label: t("Explorer"), icon: <Files className="h-4.5 w-4.5" /> },
    { id: "search", label: t("Search (Ctrl+Shift+F)"), icon: <Search className="h-4.5 w-4.5" /> },
    { id: "git", label: t("Source Control"), icon: <GitBranch className="h-4.5 w-4.5" /> },
    { id: "sessions", label: t("Sessions & Devices"), icon: <Layers className="h-4.5 w-4.5" /> },
    {
      id: "subagents",
      label: t("Subagent Tree"),
      icon: <Network className="h-4.5 w-4.5" />,
      badge: runningSubagentsCount > 0 ? runningSubagentsCount : undefined,
    },
  ];

  return (
    <nav
      aria-label={t("Activity Bar")}
      className="hidden w-11 shrink-0 flex-col items-center justify-between border-r border-line bg-sidebar py-2 md:flex"
    >
      <div className="flex flex-col items-center gap-1">
        {items.map((item) => {
          const active = sidebarOpen && activeView === item.id;
          return (
            <button
              key={item.id}
              type="button"
              title={item.label}
              aria-label={item.label}
              aria-pressed={active}
              onClick={() => onSelectView(item.id)}
              className={`relative flex h-9 w-9 items-center justify-center rounded-lg transition ${
                active
                  ? "bg-accent-soft text-accent"
                  : "text-ink-muted hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {active && (
                <span className="absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-r bg-accent" />
              )}
              {item.icon}
              {item.badge !== undefined && (
                <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-ok px-1 font-mono text-[9px] font-bold text-white">
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <button
        type="button"
        title={t("Settings")}
        aria-label={t("Settings")}
        onClick={onOpenSettings}
        className="flex h-9 w-9 items-center justify-center rounded-lg text-ink-muted transition hover:bg-surface-hover hover:text-ink"
      >
        <Settings className="h-4.5 w-4.5" />
      </button>
    </nav>
  );
}

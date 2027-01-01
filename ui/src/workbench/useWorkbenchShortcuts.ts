import { useEffect } from "react";
import type { HostView } from "../generated/protocol";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

export function useWorkbenchShortcuts({
  activeHostId,
  hosts,
  openFolderPicker,
  onReloadWindow,
}: {
  activeHostId: string;
  hosts: HostView[];
  openFolderPicker: (hostId: string, path: string) => Promise<void>;
  onReloadWindow?: () => void;
}) {
  const toggleBottomDock = useWorkbenchStore((s) => s.toggleBottomDock);
  const toggleSidebar = useWorkbenchStore((s) => s.toggleSidebar);
  const toggleChatDock = useWorkbenchStore((s) => s.toggleChatDock);
  const setPaletteMode = useWorkbenchStore((s) => s.setPaletteMode);
  const setSidebarView = useWorkbenchStore((s) => s.setSidebarView);
  const closeActiveTab = useWorkbenchStore((s) => s.closeActiveTab);
  const setInlineEditOpen = useWorkbenchStore((s) => s.setInlineEditOpen);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();
      if (mod && e.key === "`") {
        e.preventDefault();
        toggleBottomDock();
      } else if (mod && !e.shiftKey && !e.altKey && key === "b") {
        e.preventDefault();
        toggleSidebar();
      } else if (mod && e.altKey && key === "b") {
        e.preventDefault();
        toggleChatDock();
      } else if (mod && e.shiftKey && key === "p") {
        e.preventDefault();
        setPaletteMode("commands");
      } else if (mod && !e.shiftKey && key === "p") {
        e.preventDefault();
        setPaletteMode("files");
      } else if (mod && e.shiftKey && key === "f") {
        e.preventDefault();
        setSidebarView("search");
      } else if (mod && !e.shiftKey && key === "k") {
        e.preventDefault();
        setInlineEditOpen(true);
      } else if (mod && e.shiftKey && key === "r") {
        e.preventDefault();
        onReloadWindow?.();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    const unsubMenu = window.nanotaskDesktop?.onMenuCommand?.((commandId) => {
      if (commandId === "workbench.commandPalette") setPaletteMode("commands");
      else if (commandId === "workbench.quickOpen") setPaletteMode("files");
      else if (commandId === "workbench.globalSearch") setSidebarView("search");
      else if (commandId === "workbench.toggleSidebar") toggleSidebar();
      else if (commandId === "workbench.toggleChatDock") toggleChatDock();
      else if (commandId === "workbench.reloadWindow") onReloadWindow?.();
      else if (commandId === "terminal.toggle") toggleBottomDock();
      else if (commandId === "editor.closeActiveTab") closeActiveTab();
      else if (commandId === "editor.saveActive") window.dispatchEvent(new CustomEvent("nanotask:saveActiveEditor"));
      else if (commandId === "ai.inlineEdit") setInlineEditOpen(true);
      else if (commandId === "workspace.openFolder") {
        const curHost = hosts.find((h) => h.id === activeHostId);
        void openFolderPicker(activeHostId, curHost?.workspace ?? ".");
      }
    });
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      unsubMenu?.();
    };
  }, [
    toggleBottomDock,
    toggleSidebar,
    toggleChatDock,
    setPaletteMode,
    setSidebarView,
    closeActiveTab,
    setInlineEditOpen,
    openFolderPicker,
    onReloadWindow,
    activeHostId,
    hosts,
  ]);
}

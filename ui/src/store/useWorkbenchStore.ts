import { create } from "zustand";

export interface EditDiffPayload {
  unifiedDiff?: string;
  oldString?: string;
  newString?: string;
  replaceAll?: boolean;
  title?: string;
  seq?: number;
  toolName?: string;
}

export type SidebarView = "files" | "search" | "git" | "sessions" | "subagents";
export type BottomDockTab = "terminal" | "output";
export type PaletteMode = null | "commands" | "files";

export interface EditorTab {
  id: string; // `${hostId}::${path}` or `diff::${hostId}::${path}`
  kind: "file" | "diff";
  hostId: string;
  path: string;
  label: string;
  dirty?: boolean;
  revealLine?: number;
  revealColumn?: number;
  diffPayload?: EditDiffPayload;
}

export interface EditorGroup {
  id: string;
  tabs: EditorTab[];
  activeTabId: string;
}

export interface CursorPosition {
  line: number;
  column: number;
  language: string;
}

const STORAGE_LAYOUT_KEY = "nanotask_v2_layout_mode";
const STORAGE_WIDTHS_KEY = "nanotask_v2_pane_widths";
const STORAGE_TABS_KEY = "nanotask_v2_editor_groups";
const STORAGE_CHAT_OPEN_KEY = "nanotask_v2_chat_open";
const DEFAULT_LEFT_WIDTH = 260;
const MIN_LEFT_WIDTH = 200;
const MAX_LEFT_WIDTH = 460;
const DEFAULT_CHAT_WIDTH = 480;
const MIN_CHAT_WIDTH = 340;

function readInitialLayout(): "ide" | "chat" {
  try {
    const saved = window.localStorage.getItem(STORAGE_LAYOUT_KEY);
    if (saved === "ide" || saved === "chat") return saved;
  } catch {
    // ignore
  }
  return typeof window !== "undefined" && window.innerWidth >= 960 ? "ide" : "chat";
}

function readInitialChatOpen(): boolean {
  try {
    const saved = window.localStorage.getItem(STORAGE_CHAT_OPEN_KEY);
    if (saved === "0") return false;
    if (saved === "1") return true;
  } catch {
    // ignore
  }
  return true;
}

function readInitialWidths(): { left: number; chat: number } {
  try {
    const raw = window.localStorage.getItem(STORAGE_WIDTHS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<{ left: number; chat: number }>;
      const left = typeof parsed.left === "number" ? parsed.left : DEFAULT_LEFT_WIDTH;
      const chat = typeof parsed.chat === "number" ? parsed.chat : DEFAULT_CHAT_WIDTH;
      return {
        left: Math.max(MIN_LEFT_WIDTH, Math.min(MAX_LEFT_WIDTH, left)),
        chat: Math.max(MIN_CHAT_WIDTH, chat),
      };
    }
  } catch {
    // ignore
  }
  const initialChat =
    typeof window !== "undefined"
      ? Math.max(DEFAULT_CHAT_WIDTH, Math.min(700, Math.round(window.innerWidth * 0.38)))
      : DEFAULT_CHAT_WIDTH;
  return { left: DEFAULT_LEFT_WIDTH, chat: initialChat };
}

function readInitialTermOpen(): boolean {
  try {
    const saved = window.localStorage.getItem("nanotask.termOpen");
    if (saved === "0") return false;
    if (saved === "1") return true;
  } catch {
    // ignore
  }
  return true;
}

function readInitialTermHeight(): number {
  try {
    const saved = Number(window.localStorage.getItem("nanotask.termHeight"));
    if (saved >= 150 && saved <= 700) return saved;
  } catch {
    // ignore
  }
  return 260;
}

function readInitialEditorState(): { editorGroups: EditorGroup[]; activeGroupId: string } {
  try {
    const raw = window.localStorage.getItem(STORAGE_TABS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as { editorGroups?: EditorGroup[]; activeGroupId?: string };
      if (Array.isArray(parsed.editorGroups) && parsed.editorGroups.length > 0) {
        const groups = parsed.editorGroups.map((g) => ({
          id: String(g.id || "group_1"),
          activeTabId: String(g.activeTabId || ""),
          tabs: Array.isArray(g.tabs)
            ? g.tabs.map((tb) => ({ ...tb, dirty: false }))
            : [],
        }));
        const activeId = groups.some((g) => g.id === parsed.activeGroupId)
          ? String(parsed.activeGroupId)
          : groups[0].id;
        return { editorGroups: groups, activeGroupId: activeId };
      }
    }
  } catch {
    // ignore
  }
  return { editorGroups: [{ id: "group_1", tabs: [], activeTabId: "" }], activeGroupId: "group_1" };
}

function saveEditorState(editorGroups: EditorGroup[], activeGroupId: string): void {
  try {
    const persisted = editorGroups.map((g) => ({
      ...g,
      tabs: g.tabs.filter((t) => t.kind === "file").map(({ diffPayload: _drop, ...rest }) => rest),
      activeTabId: g.tabs.some((t) => t.id === g.activeTabId && t.kind === "file")
        ? g.activeTabId
        : g.tabs.find((t) => t.kind === "file")?.id ?? "",
    }));
    window.localStorage.setItem(STORAGE_TABS_KEY, JSON.stringify({ editorGroups: persisted, activeGroupId }));
  } catch {
    // ignore
  }
}

export interface WorkbenchState {
  layoutMode: "ide" | "chat";
  sidebarOpen: boolean;
  sidebarView: SidebarView;
  chatDockOpen: boolean;
  bottomDockOpen: boolean;
  bottomDockTab: BottomDockTab;
  bottomDockMax: boolean;
  bottomDockHeight: number;
  paneWidths: { left: number; chat: number };
  paletteMode: PaletteMode;
  editorGroups: EditorGroup[];
  activeGroupId: string;
  cursor: CursorPosition | null;
  inlineEditOpen: boolean;

  setLayoutMode: (mode: "ide" | "chat") => void;
  toggleLayoutMode: () => void;
  setSidebarOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setSidebarView: (view: SidebarView) => void;
  setChatDockOpen: (open: boolean) => void;
  toggleChatDock: () => void;
  toggleBottomDock: () => void;
  setBottomDockOpen: (open: boolean) => void;
  setBottomDockMax: (max: boolean) => void;
  setBottomDockHeight: (height: number) => void;
  setPaneWidths: (widths: { left: number; chat: number }) => void;
  resetLeftWidth: () => void;
  resetChatWidth: () => void;
  setPaletteMode: (mode: PaletteMode) => void;
  setCursor: (cursor: CursorPosition | null) => void;
  setInlineEditOpen: (open: boolean) => void;

  openFileTab: (opts: {
    hostId: string;
    path: string;
    kind?: "file" | "diff";
    line?: number;
    column?: number;
    groupId?: string;
    diffPayload?: EditDiffPayload;
  }) => void;
  closeTab: (groupId: string, tabId: string) => void;
  closeActiveTab: () => void;
  setActiveTab: (groupId: string, tabId: string) => void;
  setTabDirty: (tabId: string, dirty: boolean) => void;
  splitEditorGroup: () => void;
  closeEditorGroup: (groupId: string) => void;
  setActiveGroupId: (groupId: string) => void;
  reset: () => void;
}

export const useWorkbenchStore = create<WorkbenchState>((set) => ({
  layoutMode: readInitialLayout(),
  sidebarOpen: true,
  sidebarView: "files",
  chatDockOpen: readInitialChatOpen(),
  bottomDockOpen: readInitialTermOpen(),
  bottomDockTab: "terminal",
  bottomDockMax: false,
  bottomDockHeight: readInitialTermHeight(),
  paneWidths: readInitialWidths(),
  paletteMode: null,
  ...readInitialEditorState(),
  cursor: null,
  inlineEditOpen: false,

  setLayoutMode: (mode) => {
    try {
      window.localStorage.setItem(STORAGE_LAYOUT_KEY, mode);
    } catch {
      // ignore
    }
    set({ layoutMode: mode });
  },

  toggleLayoutMode: () =>
    set((s) => {
      const next = s.layoutMode === "ide" ? "chat" : "ide";
      try {
        window.localStorage.setItem(STORAGE_LAYOUT_KEY, next);
      } catch {
        // ignore
      }
      return { layoutMode: next };
    }),

  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  toggleSidebar: () => set((s) => ({ sidebarOpen: !s.sidebarOpen })),
  setSidebarView: (view) => set({ sidebarView: view, sidebarOpen: true }),
  setChatDockOpen: (open) => {
    try { window.localStorage.setItem(STORAGE_CHAT_OPEN_KEY, open ? "1" : "0"); } catch { /* ignore */ }
    set({ chatDockOpen: open });
  },
  toggleChatDock: () =>
    set((s) => {
      const next = !s.chatDockOpen;
      try { window.localStorage.setItem(STORAGE_CHAT_OPEN_KEY, next ? "1" : "0"); } catch { /* ignore */ }
      return { chatDockOpen: next };
    }),

  toggleBottomDock: () =>
    set((s) => {
      const next = !s.bottomDockOpen;
      try {
        window.localStorage.setItem("nanotask.termOpen", next ? "1" : "0");
      } catch {
        // ignore
      }
      return { bottomDockOpen: next };
    }),

  setBottomDockOpen: (open) => {
    try {
      window.localStorage.setItem("nanotask.termOpen", open ? "1" : "0");
    } catch {
      // ignore
    }
    set({ bottomDockOpen: open });
  },

  setBottomDockMax: (max) => set({ bottomDockMax: max }),

  setBottomDockHeight: (height) => {
    try {
      window.localStorage.setItem("nanotask.termHeight", String(height));
    } catch {
      // ignore
    }
    set({ bottomDockHeight: height });
  },

  setPaneWidths: (widths) => {
    try {
      window.localStorage.setItem(STORAGE_WIDTHS_KEY, JSON.stringify(widths));
    } catch {
      // ignore
    }
    set({ paneWidths: widths });
  },

  resetLeftWidth: () =>
    set((s) => {
      const widths = { ...s.paneWidths, left: DEFAULT_LEFT_WIDTH };
      try {
        window.localStorage.setItem(STORAGE_WIDTHS_KEY, JSON.stringify(widths));
      } catch {
        // ignore
      }
      return { paneWidths: widths };
    }),

  resetChatWidth: () =>
    set((s) => {
      const widths = { ...s.paneWidths, chat: DEFAULT_CHAT_WIDTH };
      try {
        window.localStorage.setItem(STORAGE_WIDTHS_KEY, JSON.stringify(widths));
      } catch {
        // ignore
      }
      return { paneWidths: widths };
    }),

  setPaletteMode: (mode) => set({ paletteMode: mode }),
  setCursor: (cursor) => set({ cursor }),
  setInlineEditOpen: (open) => set({ inlineEditOpen: open }),

  openFileTab: ({ hostId, path, kind = "file", line, column, groupId, diffPayload }) =>
    set((s) => {
      const targetGroupId = groupId || s.activeGroupId || s.editorGroups[0]?.id || "group_1";
      const tabId = `${kind}::${hostId}::${path}`;
      const base = path.split(/[\\/]/).pop() || path;
      const label = kind === "diff" ? `${base} (Diff)` : base;
      const groups = s.editorGroups.map((g) => {
        if (g.id !== targetGroupId) return g;
        const existing = g.tabs.find((t) => t.id === tabId);
        const nextTab: EditorTab = existing
          ? { ...existing, label, revealLine: line, revealColumn: column, diffPayload: diffPayload ?? existing.diffPayload }
          : { id: tabId, kind, hostId, path, label, dirty: false, revealLine: line, revealColumn: column, diffPayload };
        const tabs = existing
          ? g.tabs.map((t) => (t.id === tabId ? nextTab : t))
          : [...g.tabs, nextTab];
        return { ...g, tabs, activeTabId: tabId };
      });
      saveEditorState(groups, targetGroupId);
      return { editorGroups: groups, activeGroupId: targetGroupId };
    }),

  closeTab: (groupId, tabId) =>
    set((s) => {
      const groups = s.editorGroups.map((g) => {
        if (g.id !== groupId) return g;
        const idx = g.tabs.findIndex((t) => t.id === tabId);
        if (idx === -1) return g;
        const tabs = g.tabs.filter((t) => t.id !== tabId);
        const nextActive =
          g.activeTabId === tabId
            ? tabs[Math.min(idx, tabs.length - 1)]?.id ?? ""
            : g.activeTabId;
        return { ...g, tabs, activeTabId: nextActive };
      });
      saveEditorState(groups, s.activeGroupId);
      return { editorGroups: groups };
    }),

  closeActiveTab: () =>
    set((s) => {
      const grp = s.editorGroups.find((g) => g.id === s.activeGroupId);
      if (!grp || !grp.activeTabId) return s;
      const idx = grp.tabs.findIndex((t) => t.id === grp.activeTabId);
      const tabs = grp.tabs.filter((t) => t.id !== grp.activeTabId);
      const nextActive = tabs[Math.min(idx, tabs.length - 1)]?.id ?? "";
      const groups = s.editorGroups.map((g) =>
        g.id === grp.id ? { ...g, tabs, activeTabId: nextActive } : g
      );
      saveEditorState(groups, s.activeGroupId);
      return { editorGroups: groups };
    }),

  setActiveTab: (groupId, tabId) =>
    set((s) => {
      const groups = s.editorGroups.map((g) =>
        g.id === groupId ? { ...g, activeTabId: tabId } : g
      );
      saveEditorState(groups, groupId);
      return { activeGroupId: groupId, editorGroups: groups };
    }),

  setTabDirty: (tabId, dirty) =>
    set((s) => ({
      editorGroups: s.editorGroups.map((g) => ({
        ...g,
        tabs: g.tabs.map((t) => (t.id === tabId ? { ...t, dirty } : t)),
      })),
    })),

  splitEditorGroup: () =>
    set((s) => {
      if (s.editorGroups.length >= 2) return s;
      const source = s.editorGroups.find((g) => g.id === s.activeGroupId) ?? s.editorGroups[0];
      const activeTab = source?.tabs.find((t) => t.id === source.activeTabId);
      const newGroup: EditorGroup = {
        id: `group_${s.editorGroups.length + 1}`,
        tabs: activeTab ? [{ ...activeTab }] : [],
        activeTabId: activeTab ? activeTab.id : "",
      };
      const nextGroups = [...s.editorGroups, newGroup];
      saveEditorState(nextGroups, newGroup.id);
      return { editorGroups: nextGroups, activeGroupId: newGroup.id };
    }),

  closeEditorGroup: (groupId) =>
    set((s) => {
      if (s.editorGroups.length <= 1) return s;
      const nextGroups = s.editorGroups.filter((g) => g.id !== groupId);
      const nextActive =
        s.activeGroupId === groupId ? nextGroups[0]?.id ?? "group_1" : s.activeGroupId;
      saveEditorState(nextGroups, nextActive);
      return { editorGroups: nextGroups, activeGroupId: nextActive };
    }),

  setActiveGroupId: (groupId) =>
    set((s) => {
      saveEditorState(s.editorGroups, groupId);
      return { activeGroupId: groupId };
    }),

  reset: () => {
    try {
      window.localStorage.removeItem(STORAGE_TABS_KEY);
    } catch {
      // ignore
    }
    set({
      layoutMode: readInitialLayout(),
      sidebarOpen: true,
      sidebarView: "files",
      bottomDockOpen: readInitialTermOpen(),
      bottomDockTab: "terminal",
      bottomDockMax: false,
      bottomDockHeight: readInitialTermHeight(),
      paneWidths: readInitialWidths(),
      paletteMode: null,
      editorGroups: [{ id: "group_1", tabs: [], activeTabId: "" }],
      activeGroupId: "group_1",
      cursor: null,
      inlineEditOpen: false,
    });
  },
}));

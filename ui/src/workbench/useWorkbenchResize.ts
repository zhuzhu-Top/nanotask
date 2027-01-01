import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

export const ACTIVITY_BAR_WIDTH = 44;
export const SPLITTER_WIDTH = 6;
export const MIN_LEFT_WIDTH = 200;
export const MAX_LEFT_WIDTH = 460;
export const MIN_CHAT_WIDTH = 340;
export const MIN_CENTER_WIDTH = 380;

export interface ResolvedPaneLayout {
  effectiveIdeSplit: boolean;
  showSidebar: boolean;
  leftWidth: number;
  chatWidth: number;
}

/**
 * Pure desktop pane solver: guarantees Center >= MIN_CENTER_WIDTH across every viewport
 * (half-screen 860px, 1080p@150% 1280px, 1440p, 4K) by clamping saved widths proportionally.
 */
export function resolvePaneLayout(opts: {
  viewportWidth: number;
  layoutMode: "ide" | "chat";
  sidebarOpen: boolean;
  chatDockOpen: boolean;
  savedLeft: number;
  savedChat: number;
}): ResolvedPaneLayout {
  const vw = Math.max(640, opts.viewportWidth);
  const avail = vw - ACTIVITY_BAR_WIDTH;

  if (opts.layoutMode !== "ide" || vw < 960) {
    const showSidebar = opts.sidebarOpen && vw >= 760;
    const maxLeft = Math.max(MIN_LEFT_WIDTH, Math.min(MAX_LEFT_WIDTH, avail - MIN_CENTER_WIDTH - SPLITTER_WIDTH));
    return {
      effectiveIdeSplit: false,
      showSidebar,
      leftWidth: Math.round(Math.max(MIN_LEFT_WIDTH, Math.min(maxLeft, opts.savedLeft))),
      chatWidth: 0,
    };
  }

  if (!opts.chatDockOpen) {
    const maxLeft = Math.max(MIN_LEFT_WIDTH, Math.min(MAX_LEFT_WIDTH, avail - MIN_CENTER_WIDTH - SPLITTER_WIDTH));
    return {
      effectiveIdeSplit: false,
      showSidebar: opts.sidebarOpen,
      leftWidth: Math.round(Math.max(MIN_LEFT_WIDTH, Math.min(maxLeft, opts.savedLeft))),
      chatWidth: 0,
    };
  }

  // IDE split with right AI chat dock open:
  // Need room for Center + Right Chat (+ optional Left Sidebar).
  const minThreePane = MIN_LEFT_WIDTH + MIN_CENTER_WIDTH + MIN_CHAT_WIDTH + SPLITTER_WIDTH * 2;
  const showSidebar = opts.sidebarOpen && avail >= minThreePane;

  if (!showSidebar) {
    const maxChat = Math.max(MIN_CHAT_WIDTH, avail - MIN_CENTER_WIDTH - SPLITTER_WIDTH);
    const preferredChat = Math.min(opts.savedChat, Math.round(avail * 0.48));
    return {
      effectiveIdeSplit: true,
      showSidebar: false,
      leftWidth: 0,
      chatWidth: Math.round(Math.max(MIN_CHAT_WIDTH, Math.min(maxChat, preferredChat))),
    };
  }

  const budgetForSidePanes = avail - MIN_CENTER_WIDTH - SPLITTER_WIDTH * 2;
  let left = Math.max(MIN_LEFT_WIDTH, Math.min(MAX_LEFT_WIDTH, opts.savedLeft));
  let chat = Math.max(MIN_CHAT_WIDTH, Math.min(Math.round(avail * 0.52), opts.savedChat));

  if (left + chat > budgetForSidePanes) {
    const overflow = left + chat - budgetForSidePanes;
    const chatSlack = Math.max(0, chat - MIN_CHAT_WIDTH);
    const leftSlack = Math.max(0, left - MIN_LEFT_WIDTH);
    const totalSlack = chatSlack + leftSlack;
    if (totalSlack > 0) {
      chat -= Math.round((overflow * chatSlack) / totalSlack);
      left -= overflow - Math.round((overflow * chatSlack) / totalSlack);
    }
    left = Math.max(MIN_LEFT_WIDTH, left);
    chat = Math.max(MIN_CHAT_WIDTH, Math.min(chat, budgetForSidePanes - left));
  }

  return {
    effectiveIdeSplit: true,
    showSidebar: true,
    leftWidth: Math.round(left),
    chatWidth: Math.round(chat),
  };
}

export function useWorkbenchResize(
  viewportWidth: number,
  layoutMode: "ide" | "chat",
  sidebarOpen: boolean,
  chatDockOpen: boolean,
) {
  const paneWidths = useWorkbenchStore((s) => s.paneWidths);
  const setPaneWidths = useWorkbenchStore((s) => s.setPaneWidths);
  const setBottomDockHeight = useWorkbenchStore((s) => s.setBottomDockHeight);

  const [draggingPane, setDraggingPane] = useState<"left" | "chat" | null>(null);
  const [draggingTerminal, setDraggingTerminal] = useState(false);

  const resolved = useMemo(
    () =>
      resolvePaneLayout({
        viewportWidth,
        layoutMode,
        sidebarOpen,
        chatDockOpen,
        savedLeft: paneWidths.left,
        savedChat: paneWidths.chat,
      }),
    [viewportWidth, layoutMode, sidebarOpen, chatDockOpen, paneWidths.left, paneWidths.chat],
  );

  const resolvedRef = useRef(resolved);
  resolvedRef.current = resolved;

  const startResize = useCallback(
    (pane: "left" | "chat", startEvent: React.PointerEvent<HTMLDivElement>) => {
      startEvent.preventDefault();
      const startX = startEvent.clientX;
      const initialLeft = resolvedRef.current.leftWidth || paneWidths.left;
      const initialChat = resolvedRef.current.chatWidth || paneWidths.chat;
      setDraggingPane(pane);
      document.body.style.userSelect = "none";
      document.body.style.cursor = "col-resize";

      const onMove = (ev: PointerEvent) => {
        const dx = ev.clientX - startX;
        const avail = window.innerWidth - ACTIVITY_BAR_WIDTH;
        const cur = resolvedRef.current;
        if (pane === "left") {
          const usedRight = cur.effectiveIdeSplit ? initialChat + SPLITTER_WIDTH : 0;
          const maxAllowed = Math.max(
            MIN_LEFT_WIDTH,
            Math.min(MAX_LEFT_WIDTH, avail - usedRight - MIN_CENTER_WIDTH - SPLITTER_WIDTH),
          );
          setPaneWidths({
            left: Math.round(Math.max(MIN_LEFT_WIDTH, Math.min(maxAllowed, initialLeft + dx))),
            chat: paneWidths.chat,
          });
        } else {
          const usedLeft = cur.showSidebar ? initialLeft + SPLITTER_WIDTH : 0;
          const maxAllowed = Math.max(MIN_CHAT_WIDTH, avail - usedLeft - MIN_CENTER_WIDTH - SPLITTER_WIDTH);
          setPaneWidths({
            left: paneWidths.left,
            chat: Math.round(Math.max(MIN_CHAT_WIDTH, Math.min(maxAllowed, initialChat - dx))),
          });
        }
      };

      const onUp = () => {
        setDraggingPane(null);
        document.body.style.userSelect = "";
        document.body.style.cursor = "";
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [paneWidths.left, paneWidths.chat, setPaneWidths],
  );

  useEffect(() => {
    if (!draggingTerminal) return;
    const onMove = (e: PointerEvent) =>
      setBottomDockHeight(
        Math.round(Math.max(140, Math.min(window.innerHeight * 0.7, window.innerHeight - e.clientY))),
      );
    const onUp = () => setDraggingTerminal(false);
    document.body.style.cursor = "row-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [draggingTerminal, setBottomDockHeight]);

  return { resolved, draggingPane, draggingTerminal, setDraggingTerminal, startResize };
}

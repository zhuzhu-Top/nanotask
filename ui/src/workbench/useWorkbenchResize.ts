import { useCallback, useEffect, useRef, useState } from "react";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

const MIN_LEFT_WIDTH = 200;
const MAX_LEFT_WIDTH = 520;
const MIN_CHAT_WIDTH = 360;
const MIN_CENTER_WIDTH = 300;

export function useWorkbenchResize(sidebarOpen: boolean, effectiveIdeSplit: boolean) {
  const paneWidths = useWorkbenchStore((s) => s.paneWidths);
  const setPaneWidths = useWorkbenchStore((s) => s.setPaneWidths);
  const setBottomDockHeight = useWorkbenchStore((s) => s.setBottomDockHeight);

  const [draggingPane, setDraggingPane] = useState<"left" | "chat" | null>(null);
  const [draggingTerminal, setDraggingTerminal] = useState(false);

  const leftOpenRef = useRef(sidebarOpen);
  leftOpenRef.current = sidebarOpen;
  const effectiveIdeSplitRef = useRef(effectiveIdeSplit);
  effectiveIdeSplitRef.current = effectiveIdeSplit;

  const startResize = useCallback(
    (pane: "left" | "chat", startEvent: React.PointerEvent<HTMLDivElement>) => {
      startEvent.preventDefault();
      const startX = startEvent.clientX;
      const initialLeft = paneWidths.left;
      const initialChat = paneWidths.chat;
      setDraggingPane(pane);
      document.body.style.userSelect = "none";
      document.body.style.cursor = "col-resize";

      const onMove = (ev: PointerEvent) => {
        const dx = ev.clientX - startX;
        const vw = window.innerWidth;
        if (pane === "left") {
          const maxAllowed = Math.min(
            MAX_LEFT_WIDTH,
            vw - (effectiveIdeSplitRef.current ? initialChat : 0) - MIN_CENTER_WIDTH
          );
          setPaneWidths({
            left: Math.round(Math.max(MIN_LEFT_WIDTH, Math.min(maxAllowed, initialLeft + dx))),
            chat: initialChat,
          });
        } else {
          const leftUsed = leftOpenRef.current ? initialLeft : 0;
          const maxAllowed = Math.max(MIN_CHAT_WIDTH, vw - leftUsed - MIN_CENTER_WIDTH);
          setPaneWidths({
            left: initialLeft,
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
    [paneWidths.left, paneWidths.chat, setPaneWidths]
  );

  useEffect(() => {
    if (!draggingTerminal) return;
    const onMove = (e: PointerEvent) =>
      setBottomDockHeight(
        Math.round(Math.max(150, Math.min(window.innerHeight * 0.7, window.innerHeight - e.clientY)))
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

  return { paneWidths, draggingPane, draggingTerminal, setDraggingTerminal, startResize };
}

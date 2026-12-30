import { useEffect } from "react";
import { wsUrl } from "../transport/apiClient";

export function useWorkspaceWatcher(
  hostId: string,
  token: string,
  connected: boolean,
  onChanged: () => void
): void {
  useEffect(() => {
    if (!connected || !hostId) return;
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) return;

    const ws = new WebSocket(wsUrl(`/ws/workspace-watch?host_id=${encodeURIComponent(hostId)}`, token));
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as { type?: string };
        if (msg.type === "workspace.changed") {
          onChanged();
        }
      } catch {
        // ignore
      }
    };
    return () => {
      ws.close();
    };
  }, [hostId, token, connected, onChanged]);
}

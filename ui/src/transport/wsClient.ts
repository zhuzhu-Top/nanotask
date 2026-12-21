import type { ClientCommand, ServerMessage } from "../generated/protocol";
import { useAppStore } from "../store/useAppStore";

export class NanoTaskWSClient {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private retryDelay = 500;
  private closed = false;
  private frame: number | null = null;
  private deltas: ServerMessage[] = [];
  private loadingRuns = new Set<string>();
  private token: string;

  constructor(token: string) {
    this.token = token;
  }

  connect(): void {
    if (this.ws) return;
    this.closed = false;
    const store = useAppStore.getState();
    store.setConnectionState("connecting");

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = new URL("/ws", `${proto}//${window.location.host}`);
    if (this.token) url.searchParams.set("token", this.token);

    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onmessage = (ev) => {
      if (this.ws !== ws) return;
      try {
        const msg = JSON.parse(String(ev.data)) as ServerMessage;
        if (msg.type === "state.patch" && msg.payload.event.kind === "model.delta") {
          this.deltas.push(msg);
          if (this.deltas.length >= 128) this.flushDeltas();
          else if (this.frame === null) {
            this.frame = window.requestAnimationFrame(() => {
              try {
                this.flushDeltas();
              } catch (err) {
                this.handleMessageError(ws, err);
              }
            });
          }
          return;
        }
        this.flushDeltas();
        if (msg.type === "state.snapshot") this.loadingRuns.clear();
        if (msg.type === "debug.action") {
          const reqId = String(msg.payload.request_id ?? "");
          const action = (msg.payload.action ?? {}) as Record<string, unknown>;
          const ack = useAppStore.getState().executeDebugAction(action);
          this.send({ type: "debug.action_ack", request_id: reqId, payload: ack });
          return;
        }
        useAppStore.getState().applyServerMessage(msg);
        if (msg.type === "state.run_detail") this.loadingRuns.delete(msg.payload.run.run_id);
        if (msg.type === "state.snapshot" && useAppStore.getState().connectionState !== "connected") {
          this.retryDelay = 500;
          useAppStore.getState().setConnectionState("connected");
          this.sendTelemetry();
        }
      } catch (err) {
        this.handleMessageError(ws, err);
      }
    };

    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.takeDeltas();
      this.loadingRuns.clear();
      useAppStore.getState().setConnectionState("disconnected");
      if (!this.closed) {
        this.reconnectTimer = window.setTimeout(() => {
          this.reconnectTimer = null;
          this.retryDelay = Math.min(this.retryDelay * 1.5, 5000);
          this.connect();
        }, this.retryDelay);
      }
    };
  }

  private handleMessageError(ws: WebSocket, err: unknown): void {
    if (this.ws !== ws) return;
    this.takeDeltas();
    useAppStore.getState().recordConsoleError(`WS synchronization error: ${String(err)}`);
    ws.close(); // Reconnect from a fresh snapshot rather than keeping partial state.
  }

  private takeDeltas(): ServerMessage[] {
    if (this.frame !== null) window.cancelAnimationFrame(this.frame);
    this.frame = null;
    const deltas = this.deltas;
    this.deltas = [];
    return deltas;
  }

  private flushDeltas(): void {
    const deltas = this.takeDeltas();
    if (deltas.length) useAppStore.getState().applyServerMessages(deltas);
  }

  requestRun(runId: string): void {
    const state = useAppStore.getState();
    if (state.connectionState !== "connected" || !state.snapshot.runs[runId] ||
        state.runDetails[runId] || this.loadingRuns.has(runId)) return;
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    this.loadingRuns.add(runId);
    this.send({ type: "cmd.run.detail", payload: { run_id: runId } });
  }

  send(cmd: ClientCommand): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(cmd));
    }
  }

  sendTelemetry(): void {
    const s = useAppStore.getState();
    this.send({
      type: "debug.telemetry",
      payload: {
        url: window.location.href,
        active_panel: s.activePanel,
        active_run_id: s.snapshot.active_run_id,
        client_seq: s.snapshot.seq,
        window_errors: s.windowErrors,
        console_errors: s.consoleErrors,
        store_summary: {
          run_count: Object.keys(s.snapshot.runs).length,
          host_count: s.snapshot.hosts.length,
          connection_state: s.connectionState,
        },
      },
    });
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.takeDeltas();
    this.loadingRuns.clear();
    const ws = this.ws;
    this.ws = null;
    ws?.close();
  }
}

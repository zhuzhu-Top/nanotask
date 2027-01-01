import { useCallback, useEffect, useRef, useState } from "react";
import { installDebugBridge } from "./debug/bridge";
import { setLocale, useLocale } from "./i18n";
import { AuthGate } from "./shared/AuthGate";
import { useAppStore } from "./store/useAppStore";
import {
  THEME_PRESETS,
  applyAppearanceToDocument,
  loadAppearance,
  saveAppearance,
  type AppearanceConfig,
} from "./theme/presets";
import { apiFetch, configureTransport } from "./transport/apiClient";
import { NanoTaskWSClient } from "./transport/wsClient";
import { WorkbenchLayout } from "./workbench/WorkbenchLayout";

const STORAGE_TOKEN_KEY = "nanotask_v2_token";

function readInitialToken(): string {
  const fromUrl = new URLSearchParams(window.location.search).get("token")?.trim() ?? "";
  if (fromUrl) {
    try {
      window.localStorage.setItem(STORAGE_TOKEN_KEY, fromUrl);
    } catch {
      // ignore
    }
    return fromUrl;
  }
  try {
    return window.localStorage.getItem(STORAGE_TOKEN_KEY)?.trim() ?? "";
  } catch {
    return "";
  }
}

export function App() {
  useLocale();
  const connectionState = useAppStore((s) => s.connectionState);
  const token = useAppStore((s) => s.token);
  const lastError = useAppStore((s) => s.lastError);

  const [appearance, setAppearance] = useState<AppearanceConfig>(() => loadAppearance());
  const [isSupervised, setIsSupervised] = useState(false);
  const clientRef = useRef<NanoTaskWSClient | null>(null);
  const debugCleanupRef = useRef<(() => void) | null>(null);
  const prefsReadyRef = useRef(typeof window === "undefined" || !window.nanotaskDesktop);
  const bootIdRef = useRef<string>("");
  const wasDisconnectedRef = useRef(false);

  useEffect(() => {
    applyAppearanceToDocument(appearance);
    if (prefsReadyRef.current) {
      saveAppearance(appearance);
    }
  }, [appearance]);

  const toggleQuickLightDark = useCallback(() => {
    const cur = THEME_PRESETS[appearance.presetId] ?? THEME_PRESETS["warm-dark"];
    const nextId =
      cur.id === "warm-dark"
        ? "warm-light"
        : cur.id === "warm-light"
          ? "warm-dark"
          : cur.id === "slate-dark"
            ? "slate-light"
            : "slate-dark";
    setAppearance((prev) => ({ ...prev, presetId: nextId }));
  }, [appearance.presetId]);

  const connectWithToken = useCallback(async (candidate: string, signal?: AbortSignal) => {
    configureTransport({ token: candidate });
    const resp = await apiFetch("/api/session", { token: candidate, signal });
    if (signal?.aborted) return;
    if (resp.status === 401) {
      throw new Error("Server requires a session token (401 Unauthorized).");
    }
    if (!resp.ok) {
      throw new Error(`Server returned HTTP ${resp.status}`);
    }
    if (candidate) {
      try {
        window.localStorage.setItem(STORAGE_TOKEN_KEY, candidate);
      } catch {
        // ignore
      }
    }
    useAppStore.getState().setToken(candidate);
    debugCleanupRef.current?.();
    clientRef.current?.close();
    const client = new NanoTaskWSClient(candidate);
    clientRef.current = client;
    client.connect();
    debugCleanupRef.current = installDebugBridge(client);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const fixtureRun = params.get("fixture");
    const initialToken = readInitialToken();

    if (fixtureRun) {
      useAppStore.getState().setToken(initialToken);
      apiFetch(`/api/fixtures/${encodeURIComponent(fixtureRun)}`, { token: initialToken })
        .then((r) => r.text())
        .then((jsonl) => useAppStore.getState().applyFixtureJsonl(jsonl))
        .catch((err) => useAppStore.getState().recordConsoleError(String(err)));
      return installDebugBridge(null);
    }

    if (useAppStore.getState().connectionState === "fixture") {
      return installDebugBridge(null);
    }

    const controller = new AbortController();
    const bootstrap = async () => {
      let resolvedToken = initialToken;
      if (window.nanotaskDesktop) {
        const [conn, prefs] = await Promise.all([
          window.nanotaskDesktop.getServerConnection(),
          window.nanotaskDesktop.loadPreferences?.() ?? Promise.resolve(undefined),
        ]);
        if (controller.signal.aborted) return;
        if (prefs?.locale === "en" || prefs?.locale === "zh") {
          setLocale(prefs.locale);
        }
        prefsReadyRef.current = true;
        if (prefs?.appearance && typeof prefs.appearance === "object") {
          setAppearance((prev) => ({
            ...prev,
            ...(prefs.appearance as Partial<AppearanceConfig>),
            tokenOverrides: {
              ...prev.tokenOverrides,
              ...((prefs.appearance as Partial<AppearanceConfig>).tokenOverrides ?? {}),
            },
          }));
        }
        configureTransport({ baseUrl: conn.baseUrl, token: conn.token });
        if (conn.token) resolvedToken = conn.token;
      }
      await connectWithToken(resolvedToken, controller.signal);
      if (controller.signal.aborted) return;
      await apiFetch("/api/health", { token: resolvedToken, signal: controller.signal })
        .then((r) => (r.ok ? r.json() : null))
        .then((h: { supervised?: boolean; boot_id?: string } | null) => {
          if (h && typeof h.supervised === "boolean") setIsSupervised(h.supervised);
          if (h && typeof h.boot_id === "string" && h.boot_id) bootIdRef.current = h.boot_id;
        })
        .catch(() => {});
    };

    void bootstrap().catch((err) => {
      if (controller.signal.aborted) return;
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes("401")) {
        useAppStore.getState().setLastError(msg);
        useAppStore.getState().setConnectionState("auth_required");
      } else {
        useAppStore.getState().setLastError(msg);
      }
    });

    return () => {
      controller.abort();
      debugCleanupRef.current?.();
      debugCleanupRef.current = null;
      clientRef.current?.close();
      clientRef.current = null;
    };
  }, [connectWithToken]);

  useEffect(() => {
    if (connectionState === "disconnected") {
      wasDisconnectedRef.current = true;
      return;
    }
    if (connectionState !== "connected" || !wasDisconnectedRef.current) return;
    wasDisconnectedRef.current = false;
    void apiFetch("/api/health", { token })
      .then((r) => (r.ok ? r.json() : null))
      .then((h: { supervised?: boolean; boot_id?: string } | null) => {
        if (!h) return;
        if (typeof h.supervised === "boolean") setIsSupervised(h.supervised);
        if (h.boot_id && bootIdRef.current && h.boot_id !== bootIdRef.current) {
          window.location.reload();
        } else if (h.boot_id) {
          bootIdRef.current = h.boot_id;
        }
      })
      .catch(() => {});
  }, [connectionState, token]);

  if (connectionState === "auth_required") {
    return <AuthGate initialToken={token} error={lastError} onConnect={connectWithToken} />;
  }

  return (
    <WorkbenchLayout
      clientRef={clientRef}
      appearance={appearance}
      isSupervised={isSupervised}
      onUpdateAppearance={setAppearance}
      onToggleTheme={toggleQuickLightDark}
    />
  );
}

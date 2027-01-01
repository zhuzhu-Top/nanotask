export interface DesktopServerConnection {
  baseUrl: string;
  token: string;
  mode: "sidecar" | "external";
}

export interface DesktopPreferences {
  locale?: "en" | "zh";
  appearance?: Record<string, unknown>;
}

export interface NanoTaskDesktopBridge {
  getServerConnection: () => Promise<DesktopServerConnection>;
  pickFolder: () => Promise<string | null>;
  openExternal: (url: string) => Promise<void>;
  windowControls?: (action: "minimize" | "maximize" | "close") => Promise<void>;
  reloadWindow?: (mode?: "soft" | "full") => Promise<void>;
  onMenuCommand?: (cb: (commandId: string) => void) => () => void;
  loadPreferences?: () => Promise<DesktopPreferences>;
  savePreferences?: (patch: DesktopPreferences) => Promise<DesktopPreferences>;
  clipboardWrite?: (text: string) => Promise<void>;
  clipboardRead?: () => Promise<string>;
}

declare global {
  interface Window {
    nanotaskDesktop?: NanoTaskDesktopBridge;
  }
}

let serverBaseUrl = "";
let sessionToken = "";

export function configureTransport(opts: { baseUrl?: string; token?: string }): void {
  if (opts.baseUrl !== undefined) {
    serverBaseUrl = opts.baseUrl.trim().replace(/\/+$/, "");
  }
  if (opts.token !== undefined) {
    sessionToken = opts.token.trim();
  }
}

export function getServerBaseUrl(): string {
  return serverBaseUrl;
}

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const rel = path.startsWith("/") ? path : `/${path}`;
  return serverBaseUrl ? `${serverBaseUrl}${rel}` : rel;
}

export function wsUrl(path: string, tokenOverride?: string): string {
  const tok = (tokenOverride ?? sessionToken).trim();
  const rel = path.startsWith("/") ? path : `/${path}`;
  const base = serverBaseUrl
    ? serverBaseUrl.replace(/^http/i, "ws")
    : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;
  const url = new URL(rel, base);
  if (tok) url.searchParams.set("token", tok);
  return url.toString();
}

export function authHeaders(
  tokenOverride?: string,
  extra?: Record<string, string>
): Record<string, string> {
  const tok = (tokenOverride ?? sessionToken).trim();
  return {
    ...(tok ? { Authorization: `Bearer ${tok}` } : {}),
    ...extra,
  };
}

export async function apiFetch(
  path: string,
  init: RequestInit & { token?: string } = {}
): Promise<Response> {
  const { token, headers, ...rest } = init;
  return fetch(apiUrl(path), {
    ...rest,
    headers: {
      ...authHeaders(token),
      ...(headers as Record<string, string> | undefined),
    },
  });
}

export async function apiJson<T>(
  path: string,
  init: RequestInit & { token?: string } = {}
): Promise<T> {
  const resp = await apiFetch(path, init);
  const data = (await resp.json()) as T & { error?: string };
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

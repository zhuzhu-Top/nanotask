function readCssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return val || fallback;
}

export function buildXtermTheme() {
  const isLight =
    typeof window !== "undefined" &&
    getComputedStyle(document.documentElement).colorScheme === "light";

  const bg = readCssVar("--nt-bg-code", isLight ? "#f4f1ea" : "#151413");
  const fg = readCssVar("--nt-ink-primary", isLight ? "#1f1d1a" : "#eceae4");
  const muted = readCssVar("--nt-ink-muted", isLight ? "#6b665c" : "#7d7a72");
  const accent = readCssVar("--nt-accent", isLight ? "#c65d3b" : "#d97757");
  const ok = readCssVar("--nt-success", isLight ? "#2a7b4f" : "#52b788");
  const warn = readCssVar("--nt-warning", isLight ? "#a16207" : "#e0a458");
  const bad = readCssVar("--nt-danger", isLight ? "#c53030" : "#e06c75");
  const surface = readCssVar("--nt-bg-surface", isLight ? "#ebe7de" : "#232220");

  return {
    background: bg,
    foreground: fg,
    cursor: fg,
    cursorAccent: bg,
    selectionBackground: isLight ? "rgba(198, 93, 59, 0.22)" : "rgba(217, 119, 87, 0.28)",
    black: isLight ? "#26231f" : surface,
    brightBlack: muted,
    red: bad,
    brightRed: bad,
    green: ok,
    brightGreen: ok,
    yellow: warn,
    brightYellow: warn,
    blue: isLight ? "#1d4ed8" : "#60a5fa",
    brightBlue: isLight ? "#2563eb" : "#93c5fd",
    magenta: isLight ? "#7e22ce" : "#c084fc",
    brightMagenta: isLight ? "#9333ea" : "#d8b4fe",
    cyan: isLight ? "#0e7490" : "#22d3ee",
    brightCyan: isLight ? "#0891b2" : "#67e8f9",
    white: isLight ? "#4b4740" : fg,
    brightWhite: isLight ? "#1f1d1a" : "#ffffff",
    accent,
  };
}

export function loadHostHistory(hostId: string): string[] {
  try {
    const raw = window.localStorage.getItem(`nanotask.termHistory.${hostId}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function saveHostHistory(hostId: string, cmd: string): void {
  const clean = cmd.trim();
  if (!clean || clean.length < 2) return;
  try {
    const prev = loadHostHistory(hostId).filter((c) => c !== clean);
    const next = [clean, ...prev].slice(0, 100);
    window.localStorage.setItem(`nanotask.termHistory.${hostId}`, JSON.stringify(next));
  } catch {
    // ignore
  }
}

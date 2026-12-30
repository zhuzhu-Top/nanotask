import type * as MonacoNS from "monaco-editor";

let envInstalled = false;

export async function loadMonaco(): Promise<typeof MonacoNS> {
  const monaco = await import("monaco-editor");
  if (!envInstalled && typeof window !== "undefined") {
    envInstalled = true;
    const [
      { default: EditorWorker },
      { default: JsonWorker },
      { default: CssWorker },
      { default: HtmlWorker },
      { default: TsWorker },
    ] = await Promise.all([
      import("monaco-editor/editor/editor.worker?worker"),
      import("monaco-editor/language/json/json.worker?worker"),
      import("monaco-editor/language/css/css.worker?worker"),
      import("monaco-editor/language/html/html.worker?worker"),
      import("monaco-editor/language/typescript/ts.worker?worker"),
    ]);

    (self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = {
      getWorker(_workerId: string, label: string) {
        if (label === "json") return new JsonWorker();
        if (label === "css" || label === "scss" || label === "less") return new CssWorker();
        if (label === "html" || label === "handlebars" || label === "razor") return new HtmlWorker();
        if (label === "typescript" || label === "javascript") return new TsWorker();
        return new EditorWorker();
      },
    };
  }
  return monaco;
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return val || fallback;
}

function toHexColor(raw: string, fallback: string): string {
  if (/^#[0-9a-f]{3,8}$/i.test(raw)) {
    if (raw.length === 4) {
      return `#${raw[1]}${raw[1]}${raw[2]}${raw[2]}${raw[3]}${raw[3]}`;
    }
    return raw.slice(0, 7);
  }
  return fallback;
}

export function syncMonacoTheme(monaco: typeof MonacoNS): void {
  const isLight =
    typeof window !== "undefined" &&
    getComputedStyle(document.documentElement).colorScheme === "light";

  const bg = toHexColor(cssVar("--nt-bg-code", isLight ? "#f4f1ea" : "#151413"), isLight ? "#f4f1ea" : "#151413");
  const fg = toHexColor(cssVar("--nt-ink-primary", isLight ? "#1f1d1a" : "#eceae4"), isLight ? "#1f1d1a" : "#eceae4");
  const muted = toHexColor(cssVar("--nt-ink-muted", isLight ? "#6b665c" : "#7d7a72"), isLight ? "#6b665c" : "#7d7a72");
  const accent = toHexColor(cssVar("--nt-accent", isLight ? "#c65d3b" : "#d97757"), isLight ? "#c65d3b" : "#d97757");
  const surface = toHexColor(cssVar("--nt-bg-surface", isLight ? "#ebe7de" : "#232220"), isLight ? "#ebe7de" : "#232220");
  const border = toHexColor(cssVar("--nt-border", isLight ? "#dfd8cc" : "#302f2b"), isLight ? "#dfd8cc" : "#302f2b");
  const borderStrong = toHexColor(cssVar("--nt-border-strong", isLight ? "#cdc4b3" : "#44423c"), isLight ? "#cdc4b3" : "#44423c");

  const kw = toHexColor(cssVar("--nt-syn-token-keyword", accent), accent).slice(1);
  const str = toHexColor(cssVar("--nt-syn-token-string", isLight ? "#2a7b4f" : "#98c379"), "#98c379").slice(1);
  const cmt = toHexColor(cssVar("--nt-syn-token-comment", muted), muted).slice(1);
  const num = toHexColor(cssVar("--nt-syn-token-constant", isLight ? "#a16207" : "#e0a458"), "#e0a458").slice(1);
  const fn = toHexColor(cssVar("--nt-syn-token-function", isLight ? "#1d4ed8" : "#61afef"), "#61afef").slice(1);

  monaco.editor.defineTheme("nanotask-theme", {
    base: isLight ? "vs" : "vs-dark",
    inherit: true,
    rules: [
      { token: "keyword", foreground: kw },
      { token: "string", foreground: str },
      { token: "comment", foreground: cmt, fontStyle: "italic" },
      { token: "number", foreground: num },
      { token: "identifier.function", foreground: fn },
      { token: "type", foreground: fn },
    ],
    colors: {
      "editor.background": bg,
      "editor.foreground": fg,
      "editorLineNumber.foreground": muted,
      "editorLineNumber.activeForeground": accent,
      "editorCursor.foreground": accent,
      "editor.lineHighlightBackground": surface,
      "editor.selectionBackground": isLight ? "#c65d3b33" : "#d9775744",
      "editorWidget.background": surface,
      "editorWidget.border": border,
      "scrollbar.shadow": "#00000000",
      "scrollbarSlider.background": `${borderStrong}66`,
      "scrollbarSlider.hoverBackground": `${borderStrong}aa`,
      "scrollbarSlider.activeBackground": `${accent}cc`,
    },
  });
  monaco.editor.setTheme("nanotask-theme");
}

export const MONACO_EDITOR_OPTIONS: MonacoNS.editor.IStandaloneEditorConstructionOptions = {
  automaticLayout: true,
  minimap: { enabled: true },
  fontSize: 13,
  fontFamily: "var(--nt-font-mono, ui-monospace, monospace)",
  scrollBeyondLastLine: false,
  smoothScrolling: true,
  wordWrap: "off",
  overviewRulerBorder: false,
  overviewRulerLanes: 0,
  hideCursorInOverviewRuler: true,
  scrollbar: {
    verticalScrollbarSize: 6,
    horizontalScrollbarSize: 6,
    verticalSliderSize: 6,
    horizontalSliderSize: 6,
    useShadows: false,
  },
};

export const MONACO_DIFF_OPTIONS: MonacoNS.editor.IDiffEditorConstructionOptions = {
  automaticLayout: true,
  readOnly: false,
  originalEditable: false,
  minimap: { enabled: false },
  renderOverviewRuler: false,
  scrollBeyondLastLine: false,
  fontSize: 13,
  fontFamily: "var(--nt-font-mono, ui-monospace, monospace)",
  scrollbar: {
    verticalScrollbarSize: 6,
    horizontalScrollbarSize: 6,
    verticalSliderSize: 6,
    horizontalSliderSize: 6,
    useShadows: false,
  },
};

export function mapLanguageToMonaco(lang: string, path: string): string {
  const lower = (lang || "").toLowerCase();
  if (lower === "tsx" || path.endsWith(".tsx")) return "typescript";
  if (lower === "jsx" || path.endsWith(".jsx")) return "javascript";
  if (lower === "bash") return "shell";
  if (lower === "toml") return "ini";
  if (lower) return lower;
  if (/\.tsx?$/i.test(path)) return "typescript";
  if (/\.jsx?$/i.test(path)) return "javascript";
  if (/\.py$/i.test(path)) return "python";
  if (/\.json$/i.test(path)) return "json";
  if (/\.md$/i.test(path) || /\.markdown$/i.test(path)) return "markdown";
  if (/\.css$/i.test(path)) return "css";
  if (/\.html?$/i.test(path)) return "html";
  if (/\.ya?ml$/i.test(path)) return "yaml";
  if (/\.rs$/i.test(path)) return "rust";
  if (/\.go$/i.test(path)) return "go";
  return "plaintext";
}

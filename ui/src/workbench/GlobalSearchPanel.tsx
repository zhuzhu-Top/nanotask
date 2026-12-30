import { useState } from "react";
import { CaseSensitive, FileCode, Regex, Replace, Search } from "lucide-react";
import { t } from "../i18n";
import { apiJson } from "../transport/apiClient";

export interface GrepMatch {
  path: string;
  line: number;
  column: number;
  text: string;
}

interface Props {
  hostId: string;
  token: string;
  onJumpToFile: (path: string, line: number) => void;
  onReplaced: () => void;
}

export function GlobalSearchPanel({ hostId, token, onJumpToFile, onReplaced }: Props) {
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const [showReplace, setShowReplace] = useState(false);
  const [isRegex, setIsRegex] = useState(false);
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [includeGlob, setIncludeGlob] = useState("");
  const [matches, setMatches] = useState<GrepMatch[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");

  const runSearch = async () => {
    if (!query.trim()) {
      setMatches([]);
      return;
    }
    setLoading(true);
    setError("");
    setStatusMsg("");
    try {
      const data = await apiJson<{ matches: GrepMatch[]; truncated: boolean }>("/api/workspace/grep", {
        method: "POST",
        token,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          host_id: hostId,
          query,
          is_regex: isRegex,
          case_sensitive: caseSensitive,
          include_glob: includeGlob,
          max_matches: 200,
        }),
      });
      setMatches(data.matches);
      setTruncated(data.truncated);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const runReplaceAll = async () => {
    if (!query) return;
    setLoading(true);
    setError("");
    try {
      const paths = Array.from(new Set(matches.map((m) => m.path)));
      const data = await apiJson<{ files_changed: number; replacements: number }>(
        "/api/workspace/replace",
        {
          method: "POST",
          token,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            host_id: hostId,
            query,
            replacement,
            is_regex: isRegex,
            case_sensitive: caseSensitive,
            include_glob: includeGlob,
            paths: paths.length > 0 ? paths : undefined,
          }),
        }
      );
      setStatusMsg(`Replaced ${data.replacements} match(es) across ${data.files_changed} file(s).`);
      onReplaced();
      await runSearch();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const grouped = matches.reduce<Record<string, GrepMatch[]>>((acc, m) => {
    (acc[m.path] ??= []).push(m);
    return acc;
  }, {});

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 text-xs">
      <div className="space-y-1.5">
        <div className="flex items-center gap-1">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-muted" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void runSearch();
              }}
              placeholder={t("Search across workspace...")}
              className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-8 pr-2 text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
          </div>
          <button
            type="button"
            title={t("Toggle Replace")}
            aria-pressed={showReplace}
            onClick={() => setShowReplace((v) => !v)}
            className={`rounded-lg border p-1.5 ${
              showReplace ? "border-accent bg-accent-soft text-accent" : "border-line text-ink-muted hover:text-ink"
            }`}
          >
            <Replace className="h-3.5 w-3.5" />
          </button>
        </div>

        {showReplace && (
          <div className="flex items-center gap-1">
            <input
              value={replacement}
              onChange={(e) => setReplacement(e.target.value)}
              placeholder={t("Replace with...")}
              className="flex-1 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
            <button
              type="button"
              disabled={loading || !query}
              onClick={() => void runReplaceAll()}
              className="rounded-lg bg-accent px-2.5 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
            >
              {t("Replace All")}
            </button>
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <input
            value={includeGlob}
            onChange={(e) => setIncludeGlob(e.target.value)}
            placeholder={t("Files to include (e.g. *.ts,*.py)")}
            className="min-w-0 flex-1 rounded-lg border border-line bg-canvas px-2.5 py-1 font-mono text-[11px] text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
          <button
            type="button"
            title={t("Match Case")}
            aria-pressed={caseSensitive}
            onClick={() => setCaseSensitive((v) => !v)}
            className={`rounded-md border p-1 ${
              caseSensitive ? "border-accent bg-accent-soft text-accent" : "border-line text-ink-muted hover:text-ink"
            }`}
          >
            <CaseSensitive className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title={t("Use Regular Expression")}
            aria-pressed={isRegex}
            onClick={() => setIsRegex((v) => !v)}
            className={`rounded-md border p-1 ${
              isRegex ? "border-accent bg-accent-soft text-accent" : "border-line text-ink-muted hover:text-ink"
            }`}
          >
            <Regex className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {error && <div className="rounded-lg border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-bad">{error}</div>}
      {statusMsg && <div className="rounded-lg border border-ok/40 bg-ok/10 px-2.5 py-1.5 text-ok">{statusMsg}</div>}

      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5">
        {loading && <div className="px-2 py-2 text-ink-muted">{t("Searching…")}</div>}
        {!loading &&
          Object.entries(grouped).map(([filePath, hits]) => (
            <div key={filePath} className="space-y-0.5">
              <div className="flex items-center justify-between px-1.5 py-0.5 font-mono text-[11px] font-semibold text-ink">
                <span className="flex min-w-0 items-center gap-1.5 truncate">
                  <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />
                  <span className="truncate">{filePath}</span>
                </span>
                <span className="ml-2 shrink-0 rounded bg-codebg px-1.5 text-[10px] text-ink-muted">
                  {hits.length}
                </span>
              </div>
              {hits.map((hit, idx) => (
                <button
                  key={`${hit.line}-${hit.column}-${idx}`}
                  type="button"
                  onClick={() => onJumpToFile(hit.path, hit.line)}
                  className="flex w-full items-start gap-2 rounded-md px-2 py-1 text-left font-mono text-[11px] text-ink-secondary hover:bg-surface-hover hover:text-ink"
                >
                  <span className="w-8 shrink-0 text-right text-ink-muted">{hit.line}</span>
                  <span className="truncate">{hit.text.trim()}</span>
                </button>
              ))}
            </div>
          ))}
        {!loading && matches.length === 0 && query.trim() && !error && (
          <div className="px-2 py-4 text-center text-ink-muted">{t("No results")}</div>
        )}
        {truncated && (
          <div className="px-2 py-1 text-center text-[10px] text-ink-muted">
            {t("Showing first 200 matches")}
          </div>
        )}
      </div>
    </div>
  );
}

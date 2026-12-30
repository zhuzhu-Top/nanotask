import { useState } from "react";
import { FileJson, Plus, Trash2 } from "lucide-react";
import type { MCPServerView } from "../generated/protocol";
import { t } from "../i18n";
import { Select } from "../shared/Select";

interface Props {
  servers: MCPServerView[];
  onUpsertMcp: (server: Partial<MCPServerView>) => void;
  onDeleteMcp: (name: string) => void;
  onTestMcp: (name: string) => void;
  onImportMcpJson: (rawJson: string) => void;
}

export function McpTab({ servers, onUpsertMcp, onDeleteMcp, onTestMcp, onImportMcpJson }: Props) {
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"stdio" | "sse" | "streamableHttp">("stdio");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [showMcpImport, setShowMcpImport] = useState(false);
  const [mcpImportText, setMcpImportText] = useState("");

  const handleAddMcp = () => {
    const cleanName = mcpName.trim();
    if (!cleanName) return;
    onUpsertMcp({
      name: cleanName,
      transport: mcpTransport,
      command: mcpCommand.trim(),
      args: mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [],
      url: mcpUrl.trim(),
      enabled: true,
      tool_timeout: 30,
    });
    setMcpName("");
    setMcpCommand("");
    setMcpArgs("");
    setMcpUrl("");
  };

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div className="flex items-center justify-between">
        <p className="text-xs text-ink-muted">
          {t("MCP tools use lazy discovery (`discover_dynamic_tools` -> `call_dynamic_tool`) so initial prompt context stays tiny.")}
        </p>
        <button
          type="button"
          onClick={() => setShowMcpImport((v) => !v)}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong bg-canvas px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
        >
          <FileJson className="h-3.5 w-3.5 text-accent" /> {t("Import mcp.json")}
        </button>
      </div>

      {showMcpImport && (
        <div className="space-y-2 rounded-xl border border-accent/40 bg-canvas p-3">
          <div className="text-xs font-medium text-ink">
            {t("Paste Claude Desktop / Cursor / CodeBuddy `mcp.json`:")}
          </div>
          <textarea
            rows={5}
            value={mcpImportText}
            onChange={(e) => setMcpImportText(e.target.value)}
            placeholder='{"mcpServers": {"trace": {"command": "python", "args": ["-m", "trace_mcp"]}}}'
            className="w-full rounded-lg border border-line-strong bg-codebg p-2.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowMcpImport(false)}
              className="rounded-lg border border-line px-3 py-1 text-xs text-ink-secondary"
            >
              {t("Cancel")}
            </button>
            <button
              type="button"
              onClick={() => {
                if (!mcpImportText.trim()) return;
                onImportMcpJson(mcpImportText);
                setMcpImportText("");
                setShowMcpImport(false);
              }}
              className="rounded-lg bg-accent px-3 py-1 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
            >
              {t("Import & Connect")}
            </button>
          </div>
        </div>
      )}

      <div className="space-y-2">
        {servers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
            {t("No MCP servers configured yet. Add one below or click Import mcp.json.")}
          </div>
        ) : (
          servers.map((srv) => (
            <div key={srv.name} className="rounded-xl border border-line bg-canvas p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-sm font-semibold text-ink">{srv.name}</span>
                  <span className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                    {srv.transport}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      srv.health === "online"
                        ? "bg-ok/20 text-ok"
                        : srv.health === "error"
                        ? "bg-bad/20 text-bad"
                        : "bg-codebg text-ink-muted"
                    }`}
                  >
                    {t(srv.health)} ({t("{n} tools", { n: srv.tool_count })})
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => onTestMcp(srv.name)}
                    className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    {t("Reconnect")}
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpsertMcp({ ...srv, enabled: !srv.enabled })}
                    className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    {srv.enabled ? t("Disable") : t("Enable")}
                  </button>
                  <button
                    type="button"
                    onClick={() => onDeleteMcp(srv.name)}
                    className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
              <div className="mt-1 truncate font-mono text-[11px] text-ink-muted">
                {srv.transport === "stdio" ? `${srv.command} ${srv.args.join(" ")}` : srv.url}
              </div>
              {srv.error && <div className="mt-1 text-bad">{srv.error}</div>}
              {srv.tools.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1">
                  {srv.tools.slice(0, 12).map((tool) => (
                    <span key={tool} className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-accent">
                      {tool}
                    </span>
                  ))}
                  {srv.tools.length > 12 && (
                    <span className="text-[10px] text-ink-muted">
                      {t("+{n} more", { n: srv.tools.length - 12 })}
                    </span>
                  )}
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <div className="space-y-2.5 rounded-xl border border-line bg-canvas p-3.5 text-xs">
        <div className="font-semibold text-ink">{t("Add MCP Server")}</div>
        <div className="grid grid-cols-2 gap-2">
          <input
            value={mcpName}
            onChange={(e) => setMcpName(e.target.value)}
            placeholder={t("Server name (e.g. trace)")}
            className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
          />
          <Select
            ariaLabel="MCP Transport"
            value={mcpTransport}
            options={[
              { value: "stdio", label: t("stdio (local process)") },
              { value: "streamableHttp", label: t("streamableHttp (URL)") },
              { value: "sse", label: t("sse (URL)") },
            ]}
            onChange={(v) => setMcpTransport(v as "stdio" | "sse" | "streamableHttp")}
            buttonClassName="flex w-full items-center justify-between gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-left text-xs text-ink focus:border-accent focus:outline-none"
          />
        </div>
        {mcpTransport === "stdio" ? (
          <div className="grid grid-cols-2 gap-2">
            <input
              value={mcpCommand}
              onChange={(e) => setMcpCommand(e.target.value)}
              placeholder={t("Command (e.g. python / npx)")}
              className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
            />
            <input
              value={mcpArgs}
              onChange={(e) => setMcpArgs(e.target.value)}
              placeholder={t("Args space-separated")}
              className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
            />
          </div>
        ) : (
          <input
            value={mcpUrl}
            onChange={(e) => setMcpUrl(e.target.value)}
            placeholder={t("http://127.0.0.1:8083/mcp")}
            className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
          />
        )}
        <button
          type="button"
          onClick={handleAddMcp}
          className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover"
        >
          <Plus className="h-3.5 w-3.5" /> {t("Add & Connect Server")}
        </button>
      </div>
    </div>
  );
}

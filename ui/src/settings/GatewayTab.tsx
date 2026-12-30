import { useState } from "react";
import { Check, CheckCircle2, Copy, KeyRound, Plus, Radio, RefreshCw, Trash2, XCircle } from "lucide-react";
import type { GatewaySettingsView } from "../generated/protocol";

interface Props {
  gateway: GatewaySettingsView;
  onUpdateGateway: (payload: Record<string, unknown>) => void;
  onCreateClient: (payload: { user: string; allowed_models?: string[]; max_concurrent?: number; rpm?: number }) => void;
  onDeleteClient: (user: string) => void;
  onRefreshUsage: () => void;
}

export function GatewayTab({
  gateway,
  onUpdateGateway,
  onCreateClient,
  onDeleteClient,
  onRefreshUsage,
}: Props) {
  const [portDraft, setPortDraft] = useState(String(gateway.port || 8766));
  const [newUser, setNewUser] = useState("");
  const [newModels, setNewModels] = useState("*");
  const [newMaxConc, setNewMaxConc] = useState("3");
  const [newRpm, setNewRpm] = useState("60");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const primaryUrl = gateway.lan_urls[0] || `http://127.0.0.1:${gateway.port}`;

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 2000);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 2000);
    }
  };

  const handleToggleEnabled = () => {
    const parsedPort = Number(portDraft);
    const port = Number.isInteger(parsedPort) && parsedPort >= 1 && parsedPort <= 65535 ? parsedPort : gateway.port;
    onUpdateGateway({ enabled: !gateway.enabled, port });
  };

  const handleAddClient = () => {
    const clean = newUser.trim();
    if (!clean) return;
    const allowed = newModels
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    onCreateClient({
      user: clean,
      allowed_models: allowed.length ? allowed : ["*"],
      max_concurrent: Math.max(1, Number(newMaxConc) || 3),
      rpm: Math.max(1, Number(newRpm) || 60),
    });
    setNewUser("");
  };

  return (
    <div className="mt-4 space-y-4 text-sm">
      <div
        className={`rounded-xl border p-4 ${
          gateway.running ? "border-ok/45 bg-ok/5" : "border-line bg-canvas"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2 font-semibold text-ink">
              <Radio className={`h-4 w-4 ${gateway.running ? "text-ok" : "text-ink-muted"}`} />
              内网模型共享网关 (LAN Model Gateway)
              <span
                className={`rounded-full px-2 py-0.5 font-mono text-[11px] font-medium ${
                  gateway.running ? "bg-ok/15 text-ok" : "bg-surface text-ink-muted"
                }`}
              >
                {gateway.running ? "运行中" : "已停止"}
              </span>
            </div>
            <p className="text-xs text-ink-muted">
              仅在独立端口转发模型推理，绝不暴露本机文件、终端或 SSH 主机；同事在自己电脑本地处理任务。
            </p>
          </div>
          <button
            type="button"
            onClick={handleToggleEnabled}
            className={`rounded-lg px-4 py-2 text-xs font-semibold transition ${
              gateway.enabled
                ? "bg-bad/15 text-bad hover:bg-bad/25"
                : "bg-accent text-accent-ink hover:bg-accent-hover"
            }`}
          >
            {gateway.enabled ? "停止共享" : "开启共享"}
          </button>
        </div>

        {gateway.last_error && (
          <div className="mt-3 flex items-center gap-1.5 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
            <XCircle className="h-3.5 w-3.5 shrink-0" />
            <span>{gateway.last_error}</span>
          </div>
        )}

        {gateway.running && (
          <div className="mt-3 space-y-1.5 rounded-lg border border-line bg-surface px-3 py-2.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-ok">
                <CheckCircle2 className="h-3.5 w-3.5" />
                同事连接地址（Base URL）：
              </span>
              <button
                type="button"
                onClick={() => void copyText("url", primaryUrl)}
                className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-ink hover:bg-surface-hover"
              >
                {copiedKey === "url" ? <Check className="h-3 w-3 text-ok" /> : <Copy className="h-3 w-3" />}
                {copiedKey === "url" ? "已复制" : "复制地址"}
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5 font-mono text-ink">
              {gateway.lan_urls.map((u) => (
                <code key={u} className="rounded bg-codebg px-2 py-0.5 text-xs text-accent">
                  {u}
                </code>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-line bg-canvas p-3.5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label className="text-xs font-medium text-ink-secondary">网关监听端口（独立于 WebUI）</label>
          <div className="flex gap-2">
            <input
              type="number"
              min={1}
              max={65535}
              value={portDraft}
              onChange={(e) => setPortDraft(e.target.value)}
              className="w-28 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
            />
            <button
              type="button"
              onClick={() => {
                const p = Number(portDraft);
                if (Number.isInteger(p) && p >= 1 && p <= 65535) {
                  onUpdateGateway({ port: p });
                }
              }}
              className="rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
            >
              应用端口
            </button>
          </div>
        </div>

        <div className="space-y-2 text-xs">
          <div className="font-medium text-ink-secondary">共享给同事的模型上游</div>
          <label className="flex cursor-pointer items-center gap-2 text-ink">
            <input
              type="checkbox"
              checked={gateway.expose_antigravity}
              onChange={(e) => onUpdateGateway({ expose_antigravity: e.target.checked })}
            />
            <span>Antigravity OAuth（Gemini Neon / Carbon / Claude）</span>
          </label>
          <label className="flex cursor-pointer items-center gap-2 text-ink">
            <input
              type="checkbox"
              checked={gateway.expose_current_provider}
              onChange={(e) => onUpdateGateway({ expose_current_provider: e.target.checked })}
            />
            <span>同时共享当前 HTTP Provider（如本地 CodeBuddy / OpenAI）</span>
          </label>
        </div>
      </div>

      <div className="space-y-2.5 rounded-xl border border-line bg-canvas p-3.5">
        <div className="flex items-center justify-between">
          <span className="flex items-center gap-1.5 text-xs font-semibold text-ink">
            <KeyRound className="h-3.5 w-3.5 text-accent" />
            同事访问令牌（{gateway.clients.length}）
          </span>
          <button
            type="button"
            onClick={onRefreshUsage}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink-secondary hover:text-ink"
          >
            <RefreshCw className="h-3 w-3" /> 刷新用量
          </button>
        </div>

        <div className="space-y-2">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="space-y-1">
              <span className="block text-[11px] text-ink-muted">同事名字</span>
              <input
                value={newUser}
                onChange={(e) => setNewUser(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleAddClient();
                }}
                placeholder="例如 alice"
                className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-[11px] text-ink-muted">允许模型（* 或通配）</span>
              <input
                value={newModels}
                onChange={(e) => setNewModels(e.target.value)}
                placeholder="* 或 gemini-*,claude-*"
                className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </label>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="space-y-1">
              <span className="block text-[11px] text-ink-muted">最大并发</span>
              <input
                type="number"
                min={1}
                value={newMaxConc}
                onChange={(e) => setNewMaxConc(e.target.value)}
                className="w-24 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-[11px] text-ink-muted">每分钟上限 (RPM)</span>
              <input
                type="number"
                min={1}
                value={newRpm}
                onChange={(e) => setNewRpm(e.target.value)}
                className="w-28 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
            </label>
            <button
              type="button"
              disabled={!newUser.trim()}
              onClick={handleAddClient}
              className="ml-auto inline-flex items-center justify-center gap-1 rounded-lg bg-accent px-4 py-1.5 text-xs font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" /> 生成 Token
            </button>
          </div>
        </div>

        {gateway.clients.length === 0 ? (
          <div className="rounded-lg border border-dashed border-line py-4 text-center text-xs text-ink-muted">
            暂无同事 Token — 在上方输入同事名字点「生成 Token」，然后点击「开启共享」即可发给同事直连。
          </div>
        ) : (
          <div className="space-y-2">
            {gateway.clients.map((cl) => {
              const shareSnippet = `NanoTask 内网模型网关接入信息：\n1. 打开你本机 NanoTask WebUI → 设置 → 供应商\n2. 供应商类型选：NanoTask Model Gateway (LAN Shared)\n3. Base URL：${primaryUrl}\n4. Gateway Token：${cl.token}\n5. 点击「测试 / 模型」选择模型后保存即可`;
              return (
                <div
                  key={cl.user}
                  className="space-y-2 rounded-lg border border-line bg-surface p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-ink">{cl.user}</span>
                      <span className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[11px] text-ink-muted">
                        模型: {cl.allowed_models.join(", ")}
                      </span>
                      <span className="font-mono text-[11px] text-ink-muted">
                        并发 {cl.max_concurrent} · {cl.rpm} rpm
                      </span>
                      <span className="font-mono text-[11px] text-ok">
                        请求 {cl.requests} · Token {(cl.input_tokens + cl.output_tokens).toLocaleString()}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void copyText(`tok:${cl.user}`, cl.token)}
                        className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-ink hover:bg-surface-hover"
                      >
                        {copiedKey === `tok:${cl.user}` ? (
                          <Check className="h-3 w-3 text-ok" />
                        ) : (
                          <Copy className="h-3 w-3" />
                        )}
                        {copiedKey === `tok:${cl.user}` ? "已复制 Token" : "复制 Token"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void copyText(`share:${cl.user}`, shareSnippet)}
                        className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent-soft px-2 py-1 font-medium text-accent hover:opacity-90"
                      >
                        {copiedKey === `share:${cl.user}` ? (
                          <Check className="h-3 w-3 text-ok" />
                        ) : (
                          <Copy className="h-3 w-3" />
                        )}
                        {copiedKey === `share:${cl.user}` ? "已复制接入信息" : "复制发给同事"}
                      </button>
                      <button
                        type="button"
                        title="吊销该 Token"
                        onClick={() => onDeleteClient(cl.user)}
                        className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <div className="truncate rounded bg-codebg px-2.5 py-1.5 font-mono text-[11px] text-accent select-all">
                    {cl.token}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

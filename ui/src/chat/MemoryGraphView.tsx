import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, BookMarked, CheckCircle2, GitBranch, Lightbulb,
  Network, Plus, Search, ShieldAlert, ShieldCheck, Trash2, XCircle,
} from "lucide-react";
import type { MemoryEdgeView, MemoryGraphPayload, MemoryNodeKind } from "../generated/protocol";
import { apiFetch } from "../transport/apiClient";
import { CausalGraphCanvas } from "./CausalGraphCanvas";

interface Props {
  runId: string;
  hostId: string;
  workspace: string;
  token: string;
  graphVersion: number;
  onAnnotateNode: (payload: Record<string, unknown>) => void;
  onAddNode: (payload: Record<string, unknown>) => void;
  onDeleteNode: (nodeId: string) => void;
}

const KIND_META: Record<MemoryNodeKind, { label: string; tone: string; Icon: typeof Lightbulb }> = {
  goal: { label: "目标", tone: "border-accent/40 bg-accent-soft text-accent", Icon: GitBranch },
  attempt: { label: "尝试", tone: "border-line-strong bg-codebg text-ink", Icon: Network },
  obstacle: { label: "报错/障碍", tone: "border-bad/45 bg-bad/10 text-bad", Icon: ShieldAlert },
  finding: { label: "结论", tone: "border-ok/40 bg-ok/10 text-ok", Icon: Lightbulb },
  pitfall: { label: "避坑经验", tone: "border-warn/50 bg-warn/15 text-warn", Icon: BookMarked },
};

const EDGE_LABELS: Record<string, string> = {
  spawns: "拆出",
  blocked_by: "受阻于",
  pivots_to: "转向",
  confirms: "证实",
  refutes: "证伪",
  yields_pitfall: "沉淀避坑",
  relates_to: "关联",
};

const STATUS_BADGE: Record<string, string> = {
  active: "bg-accent-soft text-accent",
  succeeded: "bg-ok/15 text-ok",
  verified: "bg-ok/15 text-ok",
  human_verified: "bg-ok/20 text-ok font-semibold",
  deviated: "bg-warn/20 text-warn font-semibold",
  failed: "bg-bad/15 text-bad",
  refuted: "bg-bad/15 text-bad line-through",
  superseded: "bg-codebg text-ink-muted line-through",
};

export function MemoryGraphView({
  runId,
  hostId,
  workspace,
  token,
  graphVersion,
  onAnnotateNode,
  onAddNode,
  onDeleteNode,
}: Props) {
  const [scopeMode, setScopeMode] = useState<"run" | "project">("run");
  const [viewMode, setViewMode] = useState<"timeline" | "graph">("timeline");
  const [kindFilter, setKindFilter] = useState<string>("all");
  const [query, setQuery] = useState("");
  const [graph, setGraph] = useState<MemoryGraphPayload>({ scope: "", run_id: "", nodes: [], edges: [] });
  const [loadError, setLoadError] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [adding, setAdding] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newDetail, setNewDetail] = useState("");
  const [newKeywords, setNewKeywords] = useState("");

  const loadGraph = useCallback(async () => {
    if (typeof window === "undefined" || window.location.protocol === "about:") return;
    const params = new URLSearchParams({
      mode: scopeMode,
      host_id: hostId || "local",
      ...(runId ? { run_id: runId } : {}),
      ...(workspace ? { workspace } : {}),
    });
    try {
      const resp = await apiFetch(`/api/memory/graph?${params}`, { token });
      if (!resp.ok) {
        setLoadError(`HTTP ${resp.status}`);
        return;
      }
      const data = (await resp.json()) as MemoryGraphPayload;
      setGraph(data);
      setLoadError("");
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : String(err));
    }
  }, [scopeMode, hostId, runId, workspace, token]);

  useEffect(() => {
    void loadGraph();
  }, [loadGraph, graphVersion]);

  const filteredNodes = useMemo(() => {
    const q = query.trim().toLowerCase();
    return graph.nodes.filter((n) => {
      if (kindFilter === "deviated" && n.status !== "deviated") return false;
      if (kindFilter !== "all" && kindFilter !== "deviated" && n.kind !== kindFilter) return false;
      if (!q) return true;
      return (
        n.title.toLowerCase().includes(q) ||
        n.detail.toLowerCase().includes(q) ||
        n.keywords.some((k) => k.toLowerCase().includes(q)) ||
        n.files.some((f) => f.toLowerCase().includes(q))
      );
    });
  }, [graph.nodes, kindFilter, query]);

  const selectedNode = useMemo(
    () => filteredNodes.find((n) => n.id === selectedId) ?? filteredNodes[filteredNodes.length - 1] ?? null,
    [filteredNodes, selectedId],
  );

  const edgesByNode = useMemo(() => {
    const map = new Map<string, MemoryEdgeView[]>();
    for (const e of graph.edges) {
      map.set(e.src_id, [...(map.get(e.src_id) ?? []), e]);
      map.set(e.dst_id, [...(map.get(e.dst_id) ?? []), e]);
    }
    return map;
  }, [graph.edges]);

  const nodeTitleMap = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n.title])), [graph.nodes]);

  const submitManualPitfall = () => {
    if (!newTitle.trim()) return;
    onAddNode({
      run_id: runId,
      host_id: hostId,
      workspace,
      kind: "pitfall",
      status: "human_verified",
      title: newTitle.trim(),
      detail: newDetail.trim(),
      keywords: newKeywords.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
    });
    setNewTitle("");
    setNewDetail("");
    setNewKeywords("");
    setAdding(false);
    window.setTimeout(() => void loadGraph(), 250);
  };

  return (
    <div className="space-y-3 rounded-2xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Network className="h-4 w-4 text-accent" />
          <h3 className="text-sm font-semibold text-ink">共享记忆图谱（历史脉络 & 可复用经验）</h3>
          <span className="rounded-full border border-line bg-codebg px-2 py-0.5 font-mono text-[11px] text-ink-muted">
            {graph.nodes.length} 节点 · {graph.edges.length} 因果边 · FTS5 本地可查
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <div className="inline-flex rounded-lg border border-line bg-canvas p-0.5">
            {(["run", "project"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setScopeMode(m)}
                className={`rounded-md px-2 py-0.5 font-medium ${scopeMode === m ? "bg-accent text-accent-ink" : "text-ink-secondary hover:text-ink"}`}
              >
                {m === "run" ? "当前任务" : "全项目历史"}
              </button>
            ))}
          </div>
          <div className="inline-flex rounded-lg border border-line bg-canvas p-0.5">
            {(["timeline", "graph"] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setViewMode(v)}
                className={`rounded-md px-2 py-0.5 font-medium ${viewMode === v ? "bg-surface text-ink" : "text-ink-muted hover:text-ink"}`}
              >
                {v === "timeline" ? "演进脉络" : "因果画布"}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => setAdding((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-accent/40 bg-accent-soft px-2 py-1 font-medium text-accent hover:opacity-90"
          >
            <Plus className="h-3.5 w-3.5" /> 记避坑
          </button>
        </div>
      </div>

      {adding && (
        <div className="space-y-2 rounded-xl border border-accent/40 bg-canvas p-3 text-xs">
          <div className="font-semibold text-ink">手动录入项目避坑经验（立即对主模型 `memory_search` 生效）</div>
          <input
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="一句话标题（如：不要在运行时尝试 remount / 为 RW）"
            className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
          />
          <textarea
            rows={2}
            value={newDetail}
            onChange={(e) => setNewDetail(e.target.value)}
            placeholder="详细根因与正确做法（模型查到后会直接遵循）"
            className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
          />
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={newKeywords}
              onChange={(e) => setNewKeywords(e.target.value)}
              placeholder="关键词（空格/逗号分隔，如：MNT_RDONLY app_launch.c lsd）"
              className="flex-1 rounded-lg border border-line bg-surface px-2.5 py-1 font-mono text-[11px] text-ink focus:border-accent focus:outline-none"
            />
            <button type="button" onClick={() => setAdding(false)} className="rounded-md px-2 py-1 text-ink-muted hover:bg-surface-hover">取消</button>
            <button type="button" onClick={submitManualPitfall} className="rounded-md bg-accent px-3 py-1 font-semibold text-accent-ink hover:bg-accent-hover">保存经验</button>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <div className="relative min-w-44 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="按标题、根因、文件或关键词检索历史图谱…"
            className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-8 pr-2.5 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
        </div>
        <div className="flex flex-wrap gap-1">
          {[
            { id: "all", label: "全部" },
            { id: "pitfall", label: "避坑经验" },
            { id: "obstacle", label: "报错障碍" },
            { id: "deviated", label: "方案偏差" },
            { id: "finding", label: "已证结论" },
            { id: "attempt", label: "执行尝试" },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setKindFilter(tab.id)}
              className={`rounded-md border px-2 py-1 text-[11px] ${
                kindFilter === tab.id ? "border-accent bg-accent-soft text-accent font-medium" : "border-line bg-canvas text-ink-secondary hover:text-ink"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {loadError && (
        <div className="rounded-lg bg-bad/10 px-3 py-1.5 font-mono text-[11px] text-bad">
          加载图谱失败: {loadError}
        </div>
      )}

      {filteredNodes.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line-strong bg-canvas/60 p-6 text-center text-xs text-ink-muted">
          当前范围暂无记忆图谱节点。执行中的任务会由独立审计模型在后台增量编译节点；你也可以点上方「记避坑」手动沉淀。
        </div>
      ) : viewMode === "graph" ? (
        <CausalGraphCanvas
          nodes={filteredNodes}
          edges={graph.edges}
          selectedId={selectedNode?.id ?? ""}
          onSelect={setSelectedId}
        />
      ) : (
        <div className="max-h-72 space-y-1.5 overflow-y-auto pr-1">
          {filteredNodes.map((n) => {
            const meta = KIND_META[n.kind];
            const Icon = meta.Icon;
            const relEdges = (edgesByNode.get(n.id) ?? []).filter((e) => e.src_id === n.id);
            const active = selectedNode?.id === n.id;
            return (
              <button
                key={n.id}
                type="button"
                onClick={() => setSelectedId(n.id)}
                className={`w-full rounded-xl border px-3 py-2 text-left text-xs transition ${
                  active ? "border-accent bg-accent-soft/60" : "border-line bg-canvas hover:bg-surface-hover"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="flex min-w-0 items-center gap-1.5 font-medium text-ink">
                    <span className={`inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] ${meta.tone}`}>
                      <Icon className="h-3 w-3" /> {meta.label}
                    </span>
                    <span className="truncate">{n.title}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1 font-mono text-[10px]">
                    {n.source_turns.length > 0 && (
                      <span className="text-ink-muted">t{n.source_turns[0]}{n.source_turns.length > 1 ? `..${n.source_turns[n.source_turns.length - 1]}` : ""}</span>
                    )}
                    <span className={`rounded px-1.5 py-0.5 ${STATUS_BADGE[n.status] ?? "bg-codebg text-ink-muted"}`}>
                      {n.status}
                    </span>
                  </span>
                </div>
                {relEdges.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1.5 text-[10px] text-ink-muted">
                    {relEdges.slice(0, 3).map((e) => (
                      <span key={e.id} className="truncate rounded bg-surface px-1.5 py-0.5">
                        {EDGE_LABELS[e.kind] || e.kind} → {nodeTitleMap.get(e.dst_id) ?? e.dst_id}
                      </span>
                    ))}
                  </div>
                )}
              </button>
            );
          })}
        </div>
      )}

      {selectedNode && (
        <div className="space-y-2.5 rounded-xl border border-line-strong bg-canvas p-3.5 text-xs">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] ${KIND_META[selectedNode.kind].tone}`}>
                  {KIND_META[selectedNode.kind].label}
                </span>
                <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${STATUS_BADGE[selectedNode.status] ?? ""}`}>
                  {selectedNode.status}
                </span>
                <span className="font-mono text-[10px] text-ink-muted">{selectedNode.id} · {selectedNode.confidence}</span>
              </div>
              <div className="mt-1 text-sm font-semibold text-ink">{selectedNode.title}</div>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  onAnnotateNode({ node_id: selectedNode.id, run_id: runId, status: "human_verified", confidence: "human_verified" });
                  window.setTimeout(() => void loadGraph(), 200);
                }}
                className="inline-flex items-center gap-1 rounded-md border border-ok/40 bg-ok/10 px-2 py-1 text-[11px] font-medium text-ok hover:bg-ok/20"
              >
                <ShieldCheck className="h-3 w-3" /> 人工确认
              </button>
              <button
                type="button"
                onClick={() => {
                  onAnnotateNode({ node_id: selectedNode.id, run_id: runId, status: "refuted", confidence: "human_verified" });
                  window.setTimeout(() => void loadGraph(), 200);
                }}
                className="inline-flex items-center gap-1 rounded-md border border-bad/40 bg-bad/10 px-2 py-1 text-[11px] font-medium text-bad hover:bg-bad/20"
              >
                <XCircle className="h-3 w-3" /> 标为证伪
              </button>
              {selectedNode.kind !== "pitfall" && (
                <button
                  type="button"
                  onClick={() => {
                    onAnnotateNode({ node_id: selectedNode.id, run_id: runId, kind: "pitfall", status: "human_verified", confidence: "human_verified" });
                    window.setTimeout(() => void loadGraph(), 200);
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-warn/40 bg-warn/10 px-2 py-1 text-[11px] font-medium text-warn hover:bg-warn/20"
                >
                  <BookMarked className="h-3 w-3" /> 沉淀避坑
                </button>
              )}
              <button
                type="button"
                title="删除节点"
                onClick={() => {
                  onDeleteNode(selectedNode.id);
                  setSelectedId("");
                  window.setTimeout(() => void loadGraph(), 200);
                }}
                className="rounded-md border border-line p-1 text-ink-muted hover:bg-bad/15 hover:text-bad"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {selectedNode.detail && (
            <div className="whitespace-pre-wrap rounded-lg border border-line bg-surface p-2.5 leading-relaxed text-ink-secondary">
              {selectedNode.detail}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-ink-muted">
            {selectedNode.source_turns.length > 0 && (
              <span>来源轮次: {selectedNode.source_turns.map((t) => `t${t}`).join(", ")}</span>
            )}
            {selectedNode.files.map((f) => (
              <span key={f} className="rounded bg-codebg px-1.5 py-0.5 text-accent">{f}</span>
            ))}
            {selectedNode.keywords.map((k) => (
              <span key={k} className="rounded border border-line px-1.5 py-0.5">#{k}</span>
            ))}
          </div>

          {(edgesByNode.get(selectedNode.id) ?? []).length > 0 && (
            <div className="space-y-1 border-t border-line pt-2 text-[11px]">
              <div className="font-semibold text-ink-secondary">因果关联</div>
              {(edgesByNode.get(selectedNode.id) ?? []).map((e) => {
                const outgoing = e.src_id === selectedNode.id;
                const otherId = outgoing ? e.dst_id : e.src_id;
                return (
                  <button
                    key={e.id}
                    type="button"
                    onClick={() => setSelectedId(otherId)}
                    className="flex w-full items-center gap-1.5 rounded px-1.5 py-0.5 text-left text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    {e.kind === "blocked_by" || e.kind === "refutes" ? (
                      <AlertTriangle className="h-3 w-3 shrink-0 text-bad" />
                    ) : (
                      <CheckCircle2 className="h-3 w-3 shrink-0 text-accent" />
                    )}
                    <span className="font-medium text-ink">
                      {outgoing ? `${EDGE_LABELS[e.kind] || e.kind} →` : `← 被 ${EDGE_LABELS[e.kind] || e.kind}`}
                    </span>
                    <span className="truncate">{nodeTitleMap.get(otherId) ?? otherId}</span>
                    {e.note && <span className="truncate text-ink-muted">({e.note})</span>}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

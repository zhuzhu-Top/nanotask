import { useMemo } from "react";
import type { MemoryEdgeView, MemoryNodeKind, MemoryNodeView } from "../generated/protocol";

const KIND_LABELS: Record<MemoryNodeKind, string> = {
  goal: "目标",
  attempt: "尝试",
  obstacle: "报错/障碍",
  finding: "结论",
  pitfall: "避坑经验",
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

interface Props {
  nodes: MemoryNodeView[];
  edges: MemoryEdgeView[];
  selectedId: string;
  onSelect: (id: string) => void;
}

export function CausalGraphCanvas({ nodes, edges, selectedId, onSelect }: Props) {
  const layout = useMemo(() => {
    const colOrder: Record<MemoryNodeKind, number> = { goal: 0, attempt: 1, obstacle: 2, finding: 2, pitfall: 3 };
    const colCounts = [0, 0, 0, 0];
    const pos = new Map<string, { x: number; y: number }>();
    const colX = [20, 230, 440, 650];
    const cardW = 185;
    const cardH = 54;
    for (const n of nodes) {
      const col = colOrder[n.kind] ?? 1;
      const row = colCounts[col]++;
      pos.set(n.id, { x: colX[col], y: 18 + row * (cardH + 18) });
    }
    const maxRow = Math.max(1, ...colCounts);
    return { pos, width: 860, height: Math.max(220, 32 + maxRow * (cardH + 18)), cardW, cardH };
  }, [nodes]);

  const connectedIds = useMemo(() => {
    if (!selectedId) return new Set<string>();
    const set = new Set<string>([selectedId]);
    for (const e of edges) {
      if (e.src_id === selectedId) set.add(e.dst_id);
      if (e.dst_id === selectedId) set.add(e.src_id);
    }
    return set;
  }, [edges, selectedId]);

  return (
    <div className="max-h-[420px] overflow-auto rounded-xl border border-line bg-codebg p-2">
      <svg width={layout.width} height={layout.height} className="block">
        {edges.map((e) => {
          const a = layout.pos.get(e.src_id);
          const b = layout.pos.get(e.dst_id);
          if (!a || !b) return null;
          const x1 = a.x + layout.cardW;
          const y1 = a.y + layout.cardH / 2;
          const x2 = b.x;
          const y2 = b.y + layout.cardH / 2;
          const midX = (x1 + x2) / 2;
          const hi = !selectedId || e.src_id === selectedId || e.dst_id === selectedId;
          const stroke =
            e.kind === "refutes" || e.kind === "blocked_by"
              ? "var(--color-bad, #ef4444)"
              : e.kind === "pivots_to" || e.kind === "yields_pitfall"
              ? "var(--color-warn, #f59e0b)"
              : "var(--color-accent, #6366f1)";
          return (
            <g key={e.id} opacity={hi ? 0.9 : 0.2}>
              <path
                d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
                fill="none"
                stroke={stroke}
                strokeWidth={hi && selectedId ? 2 : 1.3}
              />
              <text x={midX} y={(y1 + y2) / 2 - 4} textAnchor="middle" fontSize="9" className="fill-ink-muted">
                {EDGE_LABELS[e.kind] || e.kind}
              </text>
            </g>
          );
        })}
        {nodes.map((n) => {
          const p = layout.pos.get(n.id);
          if (!p) return null;
          const isSel = n.id === selectedId;
          const dim = Boolean(selectedId && !connectedIds.has(n.id));
          return (
            <g
              key={n.id}
              transform={`translate(${p.x}, ${p.y})`}
              onClick={() => onSelect(n.id)}
              opacity={dim ? 0.3 : 1}
              className="cursor-pointer"
            >
              <rect
                width={layout.cardW}
                height={layout.cardH}
                rx={10}
                fill="var(--color-surface, #1e1e22)"
                stroke={
                  isSel
                    ? "var(--color-accent, #6366f1)"
                    : n.status === "deviated"
                    ? "var(--color-warn, #f59e0b)"
                    : n.kind === "obstacle"
                    ? "var(--color-bad, #ef4444)"
                    : "var(--color-line-strong, #3f3f46)"
                }
                strokeWidth={isSel ? 2.2 : 1.2}
              />
              <text x={10} y={18} fontSize="9" className="fill-ink-muted font-mono">
                {KIND_LABELS[n.kind]} · {n.status}
                {n.source_turns.length ? ` · t${n.source_turns[0]}` : ""}
              </text>
              <text x={10} y={36} fontSize="11" className="fill-ink font-medium">
                {n.title.length > 18 ? `${n.title.slice(0, 18)}…` : n.title}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

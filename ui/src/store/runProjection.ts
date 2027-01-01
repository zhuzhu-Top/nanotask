import type {
  AttachmentView, ContextMeterView, ObserverReportView, RunEventView, RunView, SideReviewView, TimelineEntry, ToolCallView,
} from "../generated/protocol";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const record = (value: unknown) => isRecord(value) ? value : {};
const roundPercent = (value: number) => Number(value.toFixed(1));
const truncate = (value: string, limit: number) =>
  value.length <= limit ? value : Array.from(value).slice(0, limit).join("");

export function summarizeTitle(text: string): string {
  const line = text.trim().split(/\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/u).join(" ");
  const prefix = truncate(line, 44);
  return prefix === line ? line : `${prefix}...`;
}

function pinnedContext(context: ContextMeterView, facts: unknown): ContextMeterView {
  if (!Array.isArray(facts)) return context;
  let pinned = context.pinned_facts;
  for (const value of facts) {
    const fact = typeof value === "string" ? value.trim() : "";
    if (fact && !pinned.includes(fact)) {
      if (pinned === context.pinned_facts) pinned = [...pinned];
      pinned.push(fact);
    }
  }
  return pinned === context.pinned_facts ? context : { ...context, pinned_facts: pinned };
}

function occupancy(c: ContextMeterView): number {
  return roundPercent(100 * (c.last_real_input_tokens || c.estimated_tokens) / Math.max(1, c.context_window_tokens));
}

const attachmentKinds = ["file", "folder", "range", "image", "pasted", "changes"];
function attachments(value: unknown): AttachmentView[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!isRecord(item)) return [];
    const kind = item.kind === undefined ? "file" : item.kind;
    if (typeof kind !== "string" || !attachmentKinds.includes(kind)) return [];
    const stringKeys = ["id", "label", "path", "preview", "url", "mime_type"];
    if (stringKeys.some((key) => item[key] !== undefined && typeof item[key] !== "string")) return [];
    const isInt = (v: unknown) => (typeof v === "number" || typeof v === "boolean" ||
      (typeof v === "string" && v.trim() !== "")) && Number.isInteger(Number(v));
    if ([item.start_line, item.end_line].some((v) => v != null && !isInt(v)) ||
        (item.line_count !== undefined && !isInt(item.line_count))) return [];
    return [{
      kind: kind as AttachmentView["kind"], id: String(item.id ?? ""), label: String(item.label ?? ""),
      path: String(item.path ?? ""), preview: String(item.preview ?? ""), url: String(item.url ?? ""),
      mime_type: String(item.mime_type ?? ""), start_line: item.start_line == null ? null : Number(item.start_line),
      end_line: item.end_line == null ? null : Number(item.end_line), line_count: Number(item.line_count ?? 0),
    }];
  });
}

function parseObserver(data: Record<string, unknown>): ObserverReportView | null {
  const status = data.status;
  const risk = data.risk_level;
  const strings = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);
  if (
    (status !== "idle" && status !== "analyzing" && status !== "ready" && status !== "error") ||
    (risk !== "ok" && risk !== "warn" && risk !== "alert")
  ) {
    return null;
  }
  return {
    seq: Number(data.seq ?? 0),
    turn: Number(data.turn ?? 0),
    updated_at: String(data.updated_at ?? ""),
    model: String(data.model ?? ""),
    status,
    current_action: String(data.current_action ?? ""),
    decisions_and_deviations: strings(data.decisions_and_deviations),
    file_intents: strings(data.file_intents),
    risk_level: risk,
    risk_note: String(data.risk_note ?? ""),
    last_error: String(data.last_error ?? ""),
    node_count: Number(data.node_count ?? 0),
    pitfall_count: Number(data.pitfall_count ?? 0),
    deviation_count: Number(data.deviation_count ?? 0),
    obstacle_count: Number(data.obstacle_count ?? 0),
    graph_version: Number(data.graph_version ?? 0),
  };
}

function parseSideReview(data: Record<string, unknown>): SideReviewView | null {
  const status = data.status;
  if (status !== "idle" && status !== "active" && status !== "thinking" && status !== "resolved") {
    return null;
  }
  const rawMsgs = Array.isArray(data.messages) ? data.messages : [];
  const messages = rawMsgs.flatMap((m) => {
    if (!isRecord(m) || (m.role !== "user" && m.role !== "assistant")) return [];
    const role: "user" | "assistant" = m.role;
    return [{ role, text: String(m.text ?? ""), created_at: String(m.created_at ?? "") }];
  });
  return {
    review_id: String(data.review_id ?? ""),
    run_id: String(data.run_id ?? ""),
    thread_id: String(data.thread_id ?? ""),
    paused_at_turn: Number(data.paused_at_turn ?? 0),
    status,
    resolution: String(data.resolution ?? ""),
    model: String(data.model ?? ""),
    messages,
    draft_instruction: String(data.draft_instruction ?? ""),
    error: String(data.error ?? ""),
  };
}

function appendTimeline(run: RunView, event: RunEventView, fields: Partial<TimelineEntry>): TimelineEntry[] {
  return [...run.timeline, {
    seq: event.seq, kind: event.kind, timestamp: event.timestamp, turn: run.turn,
    role: "", text: "", reasoning_summary: "", tool_name: "", call_id: "", arguments: {},
    duration_ms: 0, is_error: false, pinned: false, artifact_id: "", attachments: [], ...fields,
  }];
}

export function reduceRunEvent(run: RunView, event: RunEventView): RunView {
  const p = event.payload;
  switch (event.kind) {
    case "run.queued":
      return { ...run, status: "queued", user_prompt: String(p.prompt ?? ""), model: String(p.model || run.model),
        host_id: String(p.host_id || run.host_id), workspace: String(p.workspace || run.workspace),
        role: String(p.role || run.role), background: Boolean(p.background) };
    case "run.started":
      return { ...run, status: "running", can_resume: false, model: String(p.model || run.model), outcome: null, error: "", pending_approval: null,
        human_request_reason: "", context: pinnedContext(run.context, p.pinned_facts),
        system_prompt: String(p.system_prompt || run.system_prompt),
        tools: Array.isArray(p.tools) ? p.tools.map(String) : run.tools, user_prompt: String(p.prompt || run.user_prompt) };
    case "user.message": {
      const text = String(p.text ?? "");
      const attached = attachments(p.attachments);
      if (!text && !attached.length) return run;
      const isHumanInput = Boolean(p.human_input);
      return {
        ...run,
        status: isHumanInput && run.status === "need_human" ? "running" : run.status,
        human_request_reason: isHumanInput ? "" : run.human_request_reason,
        user_prompt: text || run.user_prompt,
        timeline: appendTimeline(run, event, { role: "user", text, turn: Number(p.turn ?? 0), attachments: attached }),
      };
    }
    case "turn.started":
      return { ...run, turn: Number(p.turn ?? run.turn), streaming_text: "", streaming_thought: "" };
    case "model.delta": {
      const text = String(p.text ?? "");
      const thought = String(p.thought ?? "");
      if (!text && !thought) return run;
      return {
        ...run,
        streaming_text: text ? run.streaming_text + text : run.streaming_text,
        streaming_thought: thought ? run.streaming_thought + thought : run.streaming_thought,
      };
    }
    case "context.built": {
      const prev = run.context;
      const context = {
        ...pinnedContext(prev, p.pinned_facts),
        estimated_tokens: Number(p.estimated_tokens ?? prev.estimated_tokens),
        context_window_tokens: Number(p.context_window_tokens ?? prev.context_window_tokens),
        last_real_input_tokens: Number(p.last_real_input_tokens ?? prev.last_real_input_tokens),
        last_cached_tokens: Number(p.last_cached_tokens ?? prev.last_cached_tokens),
        decayed_images: Number(p.decayed_images ?? prev.decayed_images),
        compactions: prev.compactions + (p.l2_cleared || p.l3_folded ? 1 : 0),
      };
      context.occupancy_pct = occupancy(context);
      if (context.last_real_input_tokens > 0) {
        context.cache_hit_pct = roundPercent((context.last_cached_tokens / context.last_real_input_tokens) * 100);
      }
      return { ...run, context };
    }
    case "model.completed": {
      const text = String(p.text || run.streaming_text);
      const reasoning_summary = String(p.reasoning_summary || run.streaming_thought);
      let context = run.context;
      if (isRecord(p.usage)) {
        const input = Number(p.usage.input ?? 0);
        const cached = Number(p.usage.cached ?? 0);
        const output = Number(p.usage.output ?? 0);
        const disjoint = Boolean(p.usage.disjoint_cache) || cached > input;
        const totalInput = disjoint ? input + cached : input;
        const cumulative = Boolean(p.usage.cumulative) || run.execution_mode === "acp";
        context = { ...context, total_tokens: context.total_tokens + totalInput + output };
        if (totalInput > 0) {
          context.last_real_input_tokens = cumulative && context.estimated_tokens > 0 ? context.estimated_tokens : totalInput;
          context.last_cached_tokens = cached;
          context.cache_hit_pct = roundPercent(Math.min(100, (cached / totalInput) * 100));
          context.occupancy_pct = occupancy(context);
        }
      }
      if (!text && !reasoning_summary) return context === run.context ? run : { ...run, context };
      return { ...run, context, streaming_text: "", streaming_thought: "", final_text: text || run.final_text,
        timeline: appendTimeline(run, event, { role: "assistant", text, reasoning_summary, turn: Number(p.turn ?? run.turn) }) };
    }
    case "tool.started": {
      const call: ToolCallView = { call_id: String(p.call_id ?? ""), name: String(p.tool ?? ""), status: "running",
        arguments: record(p.arguments), preview: "", output: "", duration_ms: 0, is_error: false, started_at: event.timestamp };
      return { ...run, tool_calls: [...run.tool_calls, call] };
    }
    case "tool.completed": {
      const call_id = String(p.call_id ?? "");
      const tool_name = String(p.tool ?? "");
      const preview = truncate(String(p.preview ?? ""), 500);
      const raw = String(p.output ?? preview);
      const max = 32_768;
      const note = "\n... [truncated in live UI state; full output stored in run events]";
      const output = truncate(raw, max) === raw ? raw : truncate(raw, max - note.length) + note;
      const duration_ms = Number(p.duration_ms ?? 0);
      const is_error = Boolean(p.is_error);
      let index = run.tool_calls.length - 1;
      while (index >= 0 && run.tool_calls[index].call_id !== call_id) index--;
      const existing = run.tool_calls[index];
      const call: ToolCallView = {
        ...(existing ?? { call_id, name: tool_name, arguments: record(p.arguments), started_at: "" }),
        status: is_error ? "error" : "completed", preview, output, duration_ms, is_error,
      };
      const tool_calls = [...run.tool_calls];
      tool_calls[index < 0 ? tool_calls.length : index] = call;
      return { ...run, tool_calls, timeline: appendTimeline(run, event, {
        role: "tool", text: preview, tool_name, call_id, arguments: call.arguments, duration_ms, is_error,
      }) };
    }
    case "artifact.created": {
      const kind = String(p.kind ?? "text");
      const data = record(p.data);
      if (kind === "context.compacted") return { ...run, context: { ...run.context, compactions: run.context.compactions + 1 } };
      if (kind === "mission") return run;
      return { ...run, artifacts: [...run.artifacts, { id: String(p.artifact_id ?? ""), kind,
        title: String(p.title ?? ""), path: String(p.path ?? ""), mime_type: "", data }] };
    }
    case "observer.updated": {
      const observer = parseObserver(p);
      return observer ? { ...run, observer } : run;
    }
    case "side_review.updated": {
      const side_review = parseSideReview(p);
      return side_review ? { ...run, side_review } : run;
    }
    case "approval.requested":
      return { ...run, status: "waiting_approval", pending_approval: {
        run_id: run.run_id, approval_id: String(p.approval_id ?? ""), call_id: String(p.call_id ?? ""),
        tool: String(p.tool ?? ""), reason: String(p.reason ?? ""), risk: String(p.risk ?? "medium"),
      } };
    case "approval.resolved": {
      const pending = run.pending_approval;
      if (!pending) return run;
      const resolvedAid = String(p.approval_id ?? "");
      const resolvedCid = String(p.call_id ?? "");
      const aidMatch = !resolvedAid || pending.approval_id === resolvedAid;
      const cidMatch = !resolvedCid || pending.call_id === resolvedCid;
      if (!aidMatch || !cidMatch) return run;
      return {
        ...run,
        status: run.status === "waiting_approval" ? "running" : run.status,
        pending_approval: null,
      };
    }
    case "human.requested":
      return { ...run, status: "need_human", human_request_reason: String(p.reason ?? "") };
    case "steer.received":
      return { ...run, timeline: appendTimeline(run, event, { role: "user", text: String(p.text ?? ""), turn: Number(p.turn ?? run.turn) }) };
    case "error.raised":
      return { ...run, error: String(p.message ?? "") };
    case "run.finished": {
      const status = String(p.status ?? "completed");
      return {
        ...run,
        status,
        outcome: p.outcome == null ? null : String(p.outcome),
        can_resume: p.can_resume === true,
        error: String(p.error || ""),
        streaming_thought: "",
        pending_approval: status === "waiting_approval" ? run.pending_approval : null,
        human_request_reason: status === "need_human" ? run.human_request_reason : "",
      };
    }
    default:
      return run;
  }
}

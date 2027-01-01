import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RunEventView, ServerMessage, StatePatch } from "../generated/protocol";
import { useAppStore } from "./useAppStore";

const store = useAppStore.getState;
const event = (seq: number, kind: string, payload: Record<string, unknown> = {}): RunEventView =>
  ({ run_id: "r", seq, kind, payload, timestamp: "2026-01-01T00:00:00Z" });
const patch = (seq: number, ev: RunEventView, fields: Partial<StatePatch> = {}): ServerMessage =>
  ({ type: "state.patch", seq, payload: { seq, run_id: ev.run_id, event: ev, ...fields } });
const fixture = (...events: RunEventView[]) => store().applyFixtureJsonl(events.map((row) => JSON.stringify(row)).join("\n"));

beforeEach(() => store().reset());

describe("workspace event projection", () => {
  it("hydrates only the targeted run, applies newer patches in order and publishes once per batch", () => {
    fixture(event(1, "run.started", { prompt: "A session" }));
    const { snapshot, runDetails: { r: base } } = store();
    store().setActiveRunId("other");
    store().applyServerMessage({ type: "state.snapshot", seq: snapshot.seq, payload: snapshot });
    expect(store().selectedRunId).toBe("");
    expect(store().runDetails).toEqual({});

    const status = { ...snapshot.runs.r, status: "need_human" };
    const thread = { ...snapshot.threads.r, title: "Server title" };
    store().applyServerMessage(patch(2, event(10, "human.requested"), { summary: status, thread }));
    expect(store().runDetails).toEqual({});
    expect(store().snapshot.runs.r).toBe(status);
    expect(store().snapshot.threads.r).toBe(thread);
    const hydrated = { ...base, status: "need_human", streaming_text: "before " };
    const subscriber = vi.fn();
    const unsubscribe = useAppStore.subscribe(subscriber);
    try {
      store().applyServerMessages([
        { type: "state.run_detail", seq: 2, payload: { run: hydrated } },
        patch(3, event(15, "model.delta", { text: "one" })),
        patch(3, event(15, "model.delta", { text: "duplicate" })),
        patch(2, event(22, "model.delta", { text: "stale" })),
        patch(4, event(16, "model.delta", { text: " two" })),
      ]);
      expect(subscriber).toHaveBeenCalledTimes(1);
      expect(store().snapshot.seq).toBe(4);
      expect(store().snapshot.runs.r).toBe(status);
      expect(store().snapshot.threads.r).toBe(thread);
      expect(store().runDetails.r.streaming_text).toBe("before one two");
      expect(store().runDetails.r.timeline).toBe(hydrated.timeline);
      expect(store().runDetails.r.tool_calls).toBe(hydrated.tool_calls);
      expect(store().runDetails.r.artifacts).toBe(hydrated.artifacts);
      expect(store().runDetails.r.context).toBe(hydrated.context);
      expect(hydrated.streaming_text).toBe("before ");
    } finally {
      unsubscribe();
    }
  });

  it("projects the same run from fixture and live events, including attachment-only messages and missing tool starts", () => {
    const prompt = `  ${"😀".repeat(42)}\nABC   `;
    const events = [
      event(1, "run.started", { prompt, pinned_facts: [" fact ", "fact"] }),
      event(1, "user.message", { attachments: [{ kind: "range", start_line: 2 }, { kind: "invalid" }] }),
      event(3, "turn.started", { turn: 2 }),
      event(4, "context.built", { estimated_tokens: 10, context_window_tokens: 40, l2_cleared: 1 }),
      event(5, "model.delta", { text: "answer" }),
      event(6, "model.completed", { text: "", usage: { input: 20, cached: 5, output: 3 } }),
      event(7, "tool.completed", { call_id: "c", tool: "example", arguments: { x: 1 }, preview: "done", output: "full output" }),
      event(8, "artifact.created", { kind: "context.compacted" }),
      event(9, "observer.updated", {
        seq: 9, turn: 2, updated_at: "", model: "gemini-3-flash", status: "ready",
        current_action: "正在核查协议解析", decisions_and_deviations: ["改用流式解析"],
        file_intents: ["proto.py：重写帧解析"], risk_level: "warn", risk_note: "注意边界", last_error: "",
      }),
      event(10, "artifact.created", { artifact_id: "a", kind: "text" }),
      event(11, "approval.requested", { approval_id: "approval" }),
      event(12, "human.requested", { reason: "verify" }),
      event(13, "error.raised", { message: "transient" }),
      event(14, "run.finished", { status: "failed", can_resume: true, outcome: "failure", error: "failed" }),
      event(15, "run.started", { model: "selected-model" }),
    ];
    fixture(event(1, "hook.decision"));
    const seed = store().runDetails.r;
    fixture(...events.slice(0, -1));
    expect(store().runDetails.r.can_resume).toBe(true);
    fixture(...events);
    const expected = store().runDetails.r;
    expect(store().snapshot.threads.r.title).toBe(`${"😀".repeat(42)} A...`);
    expect(store().snapshot.runs.r).toMatchObject({ has_observer: true, observer_risk: "warn", tool_call_count: 1 });
    expect(expected).toMatchObject({ final_text: "answer", streaming_text: "", status: "running", can_resume: false,
      model: "selected-model", outcome: null,
      error: "", pending_approval: null, human_request_reason: "",
      observer: { status: "ready", risk_level: "warn", current_action: "正在核查协议解析" },
      context: { compactions: 2, total_tokens: 23, occupancy_pct: 50, cache_hit_pct: 25, pinned_facts: ["fact"] },
      artifacts: [{ id: "a" }], tool_calls: [{ call_id: "c", arguments: { x: 1 }, output: "full output" }],
    });
    expect(expected.timeline[0]).toMatchObject({ seq: 1, attachments: [{ kind: "range", start_line: 2 }] });
    expect(expected.timeline[2]).not.toHaveProperty("output");
    store().reset();
    store().applyServerMessages(events.map((ev, i) => patch(i + 1, ev, i === 0 ? { run: seed } : {})));
    expect(store().runDetails.r).toEqual(expected);
  });

  it("retains local debug selection and resets errors, attachments, and projection state", () => {
    fixture(event(1, "run.started"));
    expect(store().executeDebugAction({ type: "select_run", run_id: "other" }).active_run_id).toBe("other");
    expect(store().snapshot.active_run_id).toBe("r");
    store().addComposerAttachment({ kind: "file", label: "Example", path: "example.txt" });
    store().addComposerAttachment({ kind: "file", label: "Example", path: "example.txt" });
    expect(store().composerAttachments).toHaveLength(1);
    store().applyServerMessage({ type: "error", seq: 0, payload: { message: "server failed" } });
    expect(store().lastError).toBe("server failed");
    store().reset();
    expect(store()).toMatchObject({ selectedRunId: "", runDetails: {}, composerAttachments: [], lastError: null });
  });

  it("clears pending_approval on approval.resolved and terminal run.finished, and clears human_request_reason on human_input", () => {
    fixture(
      event(1, "run.started", { prompt: "Test approval lifecycle" }),
      event(2, "approval.requested", { approval_id: "apr_1", call_id: "c1", tool: "execute", reason: "execute: ls", risk: "medium" }),
    );
    expect(store().runDetails.r.status).toBe("waiting_approval");
    expect(store().runDetails.r.pending_approval?.approval_id).toBe("apr_1");

    // Non-matching approval_id must not clear the active approval
    store().applyServerMessage(patch(3, event(3, "approval.resolved", { approval_id: "apr_other", call_id: "c0", approved: true })));
    expect(store().runDetails.r.pending_approval?.approval_id).toBe("apr_1");
    expect(store().runDetails.r.status).toBe("waiting_approval");

    // Matching approval.resolved clears banner and resumes running status
    store().applyServerMessage(patch(4, event(4, "approval.resolved", { approval_id: "apr_1", call_id: "c1", tool: "execute", approved: true })));
    expect(store().runDetails.r.pending_approval).toBeNull();
    expect(store().runDetails.r.status).toBe("running");

    // Human elicitation cleared by human_input user.message
    store().applyServerMessage(patch(5, event(5, "human.requested", { reason: "Solve captcha" })));
    expect(store().runDetails.r.status).toBe("need_human");
    expect(store().runDetails.r.human_request_reason).toBe("Solve captcha");
    store().applyServerMessage(patch(6, event(6, "user.message", { text: "Done", human_input: true })));
    expect(store().runDetails.r.status).toBe("running");
    expect(store().runDetails.r.human_request_reason).toBe("");

    // run.finished preserves pending_approval ONLY when status is waiting_approval
    store().applyServerMessage(patch(7, event(7, "approval.requested", { approval_id: "apr_2", call_id: "c2", tool: "execute", reason: "run", risk: "high" })));
    store().applyServerMessage(patch(8, event(8, "run.finished", { status: "waiting_approval" })));
    expect(store().runDetails.r.pending_approval?.approval_id).toBe("apr_2");

    // Terminal run.finished clears any stale pending_approval
    store().applyServerMessage(patch(9, event(9, "run.finished", { status: "completed", outcome: "success" })));
    expect(store().runDetails.r.pending_approval).toBeNull();
    expect(store().runDetails.r.human_request_reason).toBe("");
  });

  it("projects ACP cumulative disjoint-cache usage accurately without >100% cache hit or collapsed occupancy", () => {
    fixture(
      event(1, "run.queued", { execution_mode: "acp", prompt: "Audit context" }),
      event(2, "run.started", { model: "gemini-4-neon-high" }),
      event(3, "context.built", { context_window_tokens: 512000, estimated_tokens: 402797 }),
      event(4, "model.completed", {
        text: "done",
        usage: { input: 34918, output: 20464, cached: 2723181, cumulative: true, disjoint_cache: true },
      }),
    );
    expect(store().runDetails.r.context).toMatchObject({
      context_window_tokens: 512000,
      estimated_tokens: 402797,
      last_real_input_tokens: 402797,
      last_cached_tokens: 2723181,
      occupancy_pct: 78.7,
      cache_hit_pct: 98.7,
      total_tokens: 2778563,
    });
  });

  it("accumulates live streaming_thought from model.delta and folds it into reasoning_summary on model.completed", () => {
    fixture(event(1, "run.started", { prompt: "Think live" }));
    store().applyServerMessage(patch(2, event(2, "model.delta", { thought: "Step 1. " })));
    store().applyServerMessage(patch(3, event(3, "model.delta", { thought: "Step 2." })));
    expect(store().runDetails.r.streaming_thought).toBe("Step 1. Step 2.");
    store().applyServerMessage(patch(4, event(4, "model.completed", { text: "Final answer" })));
    expect(store().runDetails.r.streaming_thought).toBe("");
    expect(store().runDetails.r.timeline.at(-1)?.reasoning_summary).toBe("Step 1. Step 2.");
  });

  it("persists and restores open editor tabs across window reloads", async () => {
    const { useWorkbenchStore } = await import("./useWorkbenchStore");
    useWorkbenchStore.getState().reset();
    useWorkbenchStore.getState().openFileTab({ hostId: "local", path: "src/app.py" });
    useWorkbenchStore.getState().setTabDirty("file::local::src/app.py", true);
    const saved = localStorage.getItem("nanotask_v2_editor_groups");
    expect(saved).toContain("src/app.py");
    useWorkbenchStore.getState().reset();
    expect(localStorage.getItem("nanotask_v2_editor_groups")).toBeNull();
  });

  it("retains unchanged terminal runDetails across state.snapshot broadcasts", () => {
    fixture(
      event(1, "run.started", { prompt: "First task" }),
      event(2, "model.completed", { text: "First answer" }),
      event(3, "run.finished", { status: "completed", outcome: "success" }),
    );
    const { snapshot, runDetails: { r: completedDetail } } = store();
    expect(completedDetail.status).toBe("completed");
    store().applyServerMessage({
      type: "state.snapshot",
      seq: snapshot.seq + 1,
      payload: { ...snapshot, seq: snapshot.seq + 1 },
    });
    expect(store().runDetails.r).toBe(completedDetail);
  });

  it("retains prior completed runs and seeds newly created active run so patches apply immediately", () => {
    fixture(
      event(1, "run.started", { prompt: "First task" }),
      event(2, "model.completed", { text: "First answer" }),
      event(3, "run.finished", { status: "completed", outcome: "success" }),
    );
    const { snapshot, runDetails: { r: firstDetail } } = store();
    store().applyServerMessage({
      type: "state.snapshot",
      seq: snapshot.seq + 1,
      payload: {
        ...snapshot,
        seq: snapshot.seq + 1,
        active_run_id: "r2",
        threads: {
          ...snapshot.threads,
          r: { ...snapshot.threads.r, run_ids: ["r", "r2"] },
        },
        runs: {
          ...snapshot.runs,
          r2: {
            run_id: "r2",
            thread_id: "r",
            parent_run_id: null,
            role: "",
            background: false,
            host_id: "local",
            model: "gemini-4-neon-high",
            status: "created",
            turn: 0,
            prompt_preview: "Second task",
            tool_call_count: 0,
            has_observer: false,
            observer_risk: "ok",
          },
        },
      },
    });
    expect(store().runDetails.r).toBe(firstDetail);
    expect(store().runDetails.r2).toBeDefined();
    store().applyServerMessage(patch(snapshot.seq + 2, {
      run_id: "r2", seq: 2, kind: "user.message", payload: { turn: 0, text: "Second task" }, timestamp: "2026-01-01T00:00:01Z",
    }));
    expect(store().runDetails.r2.timeline[0]?.text).toBe("Second task");
  });
});

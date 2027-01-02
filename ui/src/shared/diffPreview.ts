import type { EditDiffPayload } from "../store/useWorkbenchStore";
export type { EditDiffPayload };

export interface InlineDiffRow {
  kind: "add" | "remove" | "context" | "hunk";
  lineNo: number | null;
  prefix: "+" | "-" | " " | "";
  text: string;
  highlight?: { start: number; end: number };
}

export interface ReconstructedEditPair {
  original: string;
  modified: string;
  revealLine: number;
  mode: "full-file" | "snippet-only";
  note?: string;
}

function commonSpan(a: string, b: string): { aStart: number; aEnd: number; bStart: number; bEnd: number } | null {
  if (a === b) return null;
  const maxPrefix = Math.min(a.length, b.length);
  let p = 0;
  while (p < maxPrefix && a[p] === b[p]) p++;
  let s = 0;
  const maxSuffix = Math.min(a.length - p, b.length - p);
  while (s < maxSuffix && a[a.length - 1 - s] === b[b.length - 1 - s]) s++;
  if (p === 0 && s === 0) return null;
  return { aStart: p, aEnd: a.length - s, bStart: p, bEnd: b.length - s };
}

function attachInlineHighlights(rows: InlineDiffRow[]): InlineDiffRow[] {
  let i = 0;
  while (i < rows.length) {
    if (rows[i].kind !== "remove") {
      i++;
      continue;
    }
    const remStart = i;
    while (i < rows.length && rows[i].kind === "remove") i++;
    const remEnd = i;
    const addStart = i;
    while (i < rows.length && rows[i].kind === "add") i++;
    const addEnd = i;
    const remCount = remEnd - remStart;
    const addCount = addEnd - addStart;
    if (remCount > 0 && remCount === addCount && remCount <= 8) {
      for (let k = 0; k < remCount; k++) {
        const span = commonSpan(rows[remStart + k].text, rows[addStart + k].text);
        if (!span) continue;
        if (span.aEnd > span.aStart) rows[remStart + k].highlight = { start: span.aStart, end: span.aEnd };
        if (span.bEnd > span.bStart) rows[addStart + k].highlight = { start: span.bStart, end: span.bEnd };
      }
    }
  }
  return rows;
}

export function parseUnifiedDiffRows(unifiedDiff: string): InlineDiffRow[] {
  if (!unifiedDiff.trim()) return [];
  const rawLines = unifiedDiff.replace(/\r\n/g, "\n").split("\n");
  const rows: InlineDiffRow[] = [];
  let oldLine = 0;
  let newLine = 0;
  let inHunk = false;

  for (const line of rawLines) {
    if (line.startsWith("@@")) {
      const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
      if (m) {
        oldLine = Number(m[1]);
        newLine = Number(m[2]);
        if (inHunk) rows.push({ kind: "hunk", lineNo: null, prefix: "", text: line });
        inHunk = true;
      }
      continue;
    }
    if (!inHunk) continue;
    if (line.startsWith("\\ No newline at end of file")) continue;
    if (line.startsWith("+")) {
      rows.push({ kind: "add", lineNo: newLine, prefix: "+", text: line.slice(1) });
      newLine++;
    } else if (line.startsWith("-")) {
      rows.push({ kind: "remove", lineNo: oldLine, prefix: "-", text: line.slice(1) });
      oldLine++;
    } else if (line.startsWith(" ")) {
      rows.push({ kind: "context", lineNo: newLine, prefix: " ", text: line.slice(1) });
      oldLine++;
      newLine++;
    }
  }
  return attachInlineHighlights(rows);
}

export function buildFallbackDiffRows(
  diffLines: ReadonlyArray<{ kind: "add" | "remove" | "hunk" | "context"; text: string }>
): InlineDiffRow[] {
  const rows: InlineDiffRow[] = [];
  for (const item of diffLines) {
    if (item.text.startsWith("*** Begin Patch") || item.text.startsWith("*** End Patch") || item.text.startsWith("*** Update File:") || item.text.startsWith("*** Add File:") || item.text.startsWith("*** Delete File:")) {
      continue;
    }
    if (item.kind === "hunk") {
      rows.push({ kind: "hunk", lineNo: null, prefix: "", text: item.text });
    } else if (item.kind === "add") {
      rows.push({ kind: "add", lineNo: null, prefix: "+", text: item.text.startsWith("+") ? item.text.slice(1) : item.text });
    } else if (item.kind === "remove") {
      rows.push({ kind: "remove", lineNo: null, prefix: "-", text: item.text.startsWith("-") ? item.text.slice(1) : item.text });
    } else {
      rows.push({ kind: "context", lineNo: null, prefix: " ", text: item.text.startsWith(" ") ? item.text.slice(1) : item.text });
    }
  }
  return attachInlineHighlights(rows);
}

export function selectCompactPreviewRows(rows: InlineDiffRow[], maxLines = 8): { visible: InlineDiffRow[]; hiddenCount: number } {
  if (rows.length <= maxLines) return { visible: rows, hiddenCount: 0 };
  const firstChange = rows.findIndex((r) => r.kind === "add" || r.kind === "remove");
  const start = firstChange > 1 ? Math.max(0, firstChange - 1) : 0;
  const visible = rows.slice(start, start + maxLines);
  return { visible, hiddenCount: Math.max(0, rows.length - visible.length) };
}

function lineNumberAtOffset(text: string, offset: number): number {
  let line = 1;
  for (let i = 0; i < offset && i < text.length; i++) {
    if (text.charCodeAt(i) === 10) line++;
  }
  return line;
}

function reverseApplyUnifiedDiff(modified: string, diff: string): { original: string; firstLine: number; matched: boolean } {
  const modNorm = modified.replace(/\r\n/g, "\n");
  const modLines = modNorm.split("\n");
  const hunks: Array<{ modStart: number; modCount: number; origLines: string[]; modExpected: string[] }> = [];
  let cur: { modStart: number; modCount: number; origLines: string[]; modExpected: string[] } | null = null;

  for (const line of diff.replace(/\r\n/g, "\n").split("\n")) {
    if (line.startsWith("@@")) {
      const m = /@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(line);
      if (m) {
        if (cur) hunks.push(cur);
        cur = { modStart: Number(m[1]), modCount: m[2] !== undefined ? Number(m[2]) : 1, origLines: [], modExpected: [] };
      }
      continue;
    }
    if (!cur || line.startsWith("\\ No newline")) continue;
    if (line.startsWith("-")) cur.origLines.push(line.slice(1));
    else if (line.startsWith("+")) cur.modExpected.push(line.slice(1));
    else if (line.startsWith(" ")) {
      cur.origLines.push(line.slice(1));
      cur.modExpected.push(line.slice(1));
    }
  }
  if (cur) hunks.push(cur);
  if (hunks.length === 0) return { original: modNorm, firstLine: 1, matched: false };

  let matched = true;
  for (const h of hunks) {
    const startIdx = Math.max(0, h.modStart - 1);
    const slice = modLines.slice(startIdx, startIdx + h.modExpected.length);
    if (slice.length !== h.modExpected.length || slice.some((l, idx) => l !== h.modExpected[idx])) {
      matched = false;
      break;
    }
  }
  if (!matched) return { original: modNorm, firstLine: Math.max(1, hunks[0].modStart), matched: false };

  const out: string[] = [];
  let cursor = 1;
  for (const h of hunks) {
    const start = Math.max(1, h.modStart);
    while (cursor < start && cursor <= modLines.length) {
      out.push(modLines[cursor - 1]);
      cursor++;
    }
    out.push(...h.origLines);
    cursor = start + h.modCount;
  }
  while (cursor <= modLines.length) {
    out.push(modLines[cursor - 1]);
    cursor++;
  }
  return { original: out.join("\n"), firstLine: Math.max(1, hunks[0].modStart), matched: true };
}

export function reconstructEditPair(fullCurrent: string, payload?: EditDiffPayload): ReconstructedEditPair {
  const currentNorm = fullCurrent.replace(/\r\n/g, "\n");
  if (!payload) return { original: currentNorm, modified: currentNorm, revealLine: 1, mode: "full-file" };

  if (payload.unifiedDiff?.trim()) {
    const rev = reverseApplyUnifiedDiff(currentNorm, payload.unifiedDiff);
    if (rev.matched) {
      return { original: rev.original, modified: currentNorm, revealLine: rev.firstLine, mode: "full-file" };
    }
  }

  if (payload.oldString !== undefined && payload.newString !== undefined) {
    const oldNorm = payload.oldString.replace(/\r\n/g, "\n");
    const newNorm = payload.newString.replace(/\r\n/g, "\n");
    if (newNorm.length > 0) {
      const idx = currentNorm.indexOf(newNorm);
      if (idx !== -1) {
        const original = payload.replaceAll
          ? currentNorm.split(newNorm).join(oldNorm)
          : currentNorm.slice(0, idx) + oldNorm + currentNorm.slice(idx + newNorm.length);
        return {
          original,
          modified: currentNorm,
          revealLine: lineNumberAtOffset(currentNorm, idx),
          mode: "full-file",
        };
      }
    }
    return {
      original: oldNorm,
      modified: newNorm,
      revealLine: 1,
      mode: "snippet-only",
      note: "This file was modified again later; showing this edit's original snippet diff.",
    };
  }

  if (payload.unifiedDiff?.trim()) {
    const rows = parseUnifiedDiffRows(payload.unifiedDiff);
    const orig = rows.filter((r) => r.kind === "context" || r.kind === "remove").map((r) => r.text).join("\n");
    const mod = rows.filter((r) => r.kind === "context" || r.kind === "add").map((r) => r.text).join("\n");
    const firstLine = rows.find((r) => r.kind === "add" && r.lineNo !== null)?.lineNo ?? 1;
    return {
      original: orig,
      modified: mod,
      revealLine: firstLine,
      mode: "snippet-only",
      note: "This file was modified again later; showing this edit's original hunk diff.",
    };
  }

  return { original: currentNorm, modified: currentNorm, revealLine: 1, mode: "full-file" };
}

export function indexRunDiffArtifacts(
  timeline: ReadonlyArray<{ seq: number; role: string; tool_name: string; arguments: Record<string, unknown> }>,
  artifacts: ReadonlyArray<{ kind: string; path: string; data: Record<string, unknown> }>
): Map<number, string> {
  const byPath = new Map<string, string[]>();
  const norm = (p: string) => p.replace(/\\/g, "/").replace(/^\.\//, "");
  for (const art of artifacts) {
    if (art.kind !== "diff") continue;
    const diff = typeof art.data?.diff === "string" ? art.data.diff : "";
    if (!diff) continue;
    const key = norm(art.path);
    const list = byPath.get(key) ?? [];
    list.push(diff);
    byPath.set(key, list);
  }
  const cursorByPath = new Map<string, number>();
  const result = new Map<number, string>();
  for (const entry of timeline) {
    if (entry.role !== "tool") continue;
    if (entry.tool_name !== "edit" && entry.tool_name !== "write" && entry.tool_name !== "apply_patch") continue;
    let targetPath = typeof entry.arguments.path === "string" ? entry.arguments.path : "";
    if (!targetPath && entry.tool_name === "apply_patch" && typeof entry.arguments.patch === "string") {
      const m = /^\*\*\* (?:Add|Update|Delete) File: (.+)$/m.exec(entry.arguments.patch);
      if (m) targetPath = m[1].trim();
    }
    if (!targetPath) continue;
    const key = norm(targetPath);
    let list = byPath.get(key);
    let matchedKey = key;
    if (!list) {
      const tail = key.split("/").pop() ?? key;
      for (const [k, v] of byPath.entries()) {
        if (k.endsWith(`/${tail}`) || k === tail) {
          list = v;
          matchedKey = k;
          break;
        }
      }
    }
    if (!list || list.length === 0) continue;
    const idx = cursorByPath.get(matchedKey) ?? 0;
    if (idx < list.length) {
      result.set(entry.seq, list[idx]);
      cursorByPath.set(matchedKey, idx + 1);
    }
  }
  return result;
}

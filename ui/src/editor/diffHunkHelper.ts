export interface DiffHunkSpan {
  index: number;
  originalStartLineNumber: number;
  originalEndLineNumber: number;
  modifiedStartLineNumber: number;
  modifiedEndLineNumber: number;
}

export function reconstructOriginalFromDiff(modified: string, diff: string): string {
  if (!diff.trim()) return modified;
  const modLines = modified.split("\n");
  const hunks: Array<{ modStart: number; modCount: number; origLines: string[] }> = [];
  let cur: { modStart: number; modCount: number; origLines: string[] } | null = null;

  for (const line of diff.split("\n")) {
    if (line.startsWith("@@")) {
      const m = /@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(line);
      if (m) {
        if (cur) hunks.push(cur);
        cur = { modStart: Number(m[1]), modCount: m[2] !== undefined ? Number(m[2]) : 1, origLines: [] };
      }
      continue;
    }
    if (!cur) continue;
    if (line.startsWith("-")) cur.origLines.push(line.slice(1));
    else if (line.startsWith(" ")) cur.origLines.push(line.slice(1));
  }
  if (cur) hunks.push(cur);
  if (hunks.length === 0) return modified;

  const out: string[] = [];
  let cursor = 1;
  for (const h of hunks) {
    const start = Math.max(1, h.modStart);
    while (cursor < start && cursor <= modLines.length) {
      out.push(modLines[cursor - 1]);
      cursor += 1;
    }
    out.push(...h.origLines);
    cursor = start + h.modCount;
  }
  while (cursor <= modLines.length) {
    out.push(modLines[cursor - 1]);
    cursor += 1;
  }
  return out.join("\n");
}

export function revertSingleHunk(original: string, modified: string, hunk: DiffHunkSpan): string {
  const origLines = original.split("\n");
  const modLines = modified.split("\n");

  const origSlice =
    hunk.originalEndLineNumber >= hunk.originalStartLineNumber && hunk.originalStartLineNumber > 0
      ? origLines.slice(hunk.originalStartLineNumber - 1, hunk.originalEndLineNumber)
      : [];

  const insertAt =
    hunk.modifiedEndLineNumber >= hunk.modifiedStartLineNumber && hunk.modifiedStartLineNumber > 0
      ? hunk.modifiedStartLineNumber - 1
      : hunk.modifiedStartLineNumber;

  const deleteCount =
    hunk.modifiedEndLineNumber >= hunk.modifiedStartLineNumber && hunk.modifiedStartLineNumber > 0
      ? hunk.modifiedEndLineNumber - hunk.modifiedStartLineNumber + 1
      : 0;

  const next = [...modLines];
  next.splice(Math.max(0, insertAt), deleteCount, ...origSlice);
  return next.join("\n");
}

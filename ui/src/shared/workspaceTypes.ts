export const NT_DRAG_MIME = "application/x-nanotask-entry";

export interface TreeEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  git_status: string;
}

export interface TerminalEntryView {
  terminal_id: string;
  kind: "pty" | "agent_bg" | "agent_exec";
  title: string;
  command: string;
  host_id: string;
  cwd: string;
  shell: string;
  pid: number;
  status: string;
  exit_code: number | null;
  elapsed_seconds?: number;
  output_bytes?: number;
  read_only: boolean;
}

export interface TerminalSuggestion {
  label: string;
  insert_text: string;
  kind: "history" | "command" | "path";
  detail: string;
}

export interface ChangedFile {
  path: string;
  status: string;
  language: string;
  added: number;
  removed: number;
  diff: string;
}

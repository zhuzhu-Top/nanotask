import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";

export interface SidecarConnection {
  baseUrl: string;
  token: string;
  mode: "sidecar" | "external";
}

export interface SidecarHooks {
  onReloaded?: () => void;
  onError?: (message: string) => void;
}

const RELOAD_EXIT_CODE = 75;
const LAST_KNOWN_GOOD_REF = "refs/nanotask/last-known-good";

function tryListenPort(port: number): Promise<number | null> {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", () => resolve(null));
    srv.listen(port, "127.0.0.1", () => {
      const addr = srv.address();
      const bound = addr && typeof addr !== "string" ? addr.port : null;
      srv.close(() => resolve(bound));
    });
  });
}

async function findPreferredPort(): Promise<number> {
  for (let p = 18787; p <= 18797; p++) {
    const ok = await tryListenPort(p);
    if (ok !== null) return ok;
  }
  const ephemeral = await tryListenPort(0);
  if (ephemeral === null) throw new Error("failed to allocate free TCP port");
  return ephemeral;
}

function resolvePythonExecutable(repoRoot: string): string {
  const fromEnv = process.env.NANOTASK_PYTHON?.trim();
  if (fromEnv) return fromEnv;

  const candidates = process.platform === "win32"
    ? [
        path.join(repoRoot, ".venv", "Scripts", "python.exe"),
        path.join(repoRoot, "venv", "Scripts", "python.exe"),
      ]
    : [
        path.join(repoRoot, ".venv", "bin", "python"),
        path.join(repoRoot, "venv", "bin", "python"),
      ];

  for (const cand of candidates) {
    if (fs.existsSync(cand)) return cand;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function runGit(repoRoot: string, args: string[]): { ok: boolean; stdout: string; stderr: string } {
  try {
    const stdout = execFileSync("git", args, {
      cwd: repoRoot,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    });
    return { ok: true, stdout: stdout.trim(), stderr: "" };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return { ok: false, stdout: "", stderr: msg };
  }
}

function recordLastKnownGood(repoRoot: string): void {
  if (!fs.existsSync(path.join(repoRoot, ".git"))) return;
  const rev = runGit(repoRoot, ["rev-parse", "--verify", "HEAD"]);
  if (rev.ok && rev.stdout) {
    runGit(repoRoot, ["update-ref", LAST_KNOWN_GOOD_REF, rev.stdout]);
  }
}

function rollbackToLastKnownGood(repoRoot: string): boolean {
  if (!fs.existsSync(path.join(repoRoot, ".git"))) return false;
  const ref = runGit(repoRoot, ["rev-parse", "--verify", LAST_KNOWN_GOOD_REF]);
  if (!ref.ok || !ref.stdout) return false;
  const status = runGit(repoRoot, ["status", "--porcelain"]);
  if (!status.ok) return false;
  if (status.stdout) {
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const stash = runGit(repoRoot, [
      "stash",
      "push",
      "--include-untracked",
      "-m",
      `nanotask-desktop-pre-rollback-${stamp}`,
    ]);
    if (!stash.ok) return false;
  }
  return runGit(repoRoot, ["reset", "--hard", ref.stdout]).ok;
}

async function waitForHealth(baseUrl: string, token: string, proc: ChildProcess | null, timeoutMs = 20_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let exited = false;
  let exitInfo = "";
  if (proc) {
    proc.once("exit", (code, sig) => {
      exited = true;
      exitInfo = `code=${code} signal=${sig}`;
    });
  }

  while (Date.now() < deadline) {
    if (exited) {
      throw new Error(`NanoTask Python sidecar exited prematurely (${exitInfo})`);
    }
    try {
      const resp = await fetch(`${baseUrl}/api/health`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (resp.ok) return;
    } catch {
      // sidecar still booting
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for NanoTask sidecar health at ${baseUrl}`);
}

export class SidecarManager {
  private child: ChildProcess | null = null;
  private connection: SidecarConnection | null = null;
  private hooks: SidecarHooks;
  private repoRoot = "";
  private workspacePath = "";
  private port = 0;
  private token = "";
  private usePackaged = false;
  private stopping = false;
  private restarting: Promise<void> | null = null;

  constructor(hooks: SidecarHooks = {}) {
    this.hooks = hooks;
  }

  async start(repoRoot: string, workspacePath: string): Promise<SidecarConnection> {
    const externalUrl = process.env.NANOTASK_SERVER_URL?.trim().replace(/\/+$/, "");
    const externalToken = process.env.NANOTASK_TOKEN?.trim() ?? "";
    if (externalUrl) {
      await waitForHealth(externalUrl, externalToken, null, 8_000);
      this.connection = { baseUrl: externalUrl, token: externalToken, mode: "external" };
      return this.connection;
    }

    this.repoRoot = repoRoot;
    this.workspacePath = workspacePath;
    this.port = await findPreferredPort();
    this.token = crypto.randomBytes(24).toString("hex");
    const packagedBinName = process.platform === "win32" ? "nanotask-sidecar.exe" : "nanotask-sidecar";
    this.usePackaged = fs.existsSync(path.join(repoRoot, "sidecar", packagedBinName));

    await this.spawnAndWait();
    this.connection = { baseUrl: `http://127.0.0.1:${this.port}`, token: this.token, mode: "sidecar" };
    return this.connection;
  }

  private async spawnAndWait(): Promise<void> {
    const baseUrl = `http://127.0.0.1:${this.port}`;
    const packagedBinName = process.platform === "win32" ? "nanotask-sidecar.exe" : "nanotask-sidecar";
    const packagedSidecar = path.join(this.repoRoot, "sidecar", packagedBinName);
    const executable = this.usePackaged ? packagedSidecar : resolvePythonExecutable(this.repoRoot);
    const uiDistDir = path.join(this.repoRoot, "ui-dist");

    const args = [
      ...(this.usePackaged ? [] : ["-m", "nanotask"]),
      "ui",
      "--host",
      "127.0.0.1",
      "--port",
      String(this.port),
      "--token",
      this.token,
      "--workspace",
      this.workspacePath,
    ];

    const proc = spawn(executable, args, {
      cwd: this.usePackaged ? this.workspacePath : this.repoRoot,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUTF8: "1",
        ...(!this.usePackaged ? { NANOTASK_SUPERVISED: "1" } : {}),
        ...(fs.existsSync(uiDistDir) ? { NANOTASK_UI_DIST: uiDistDir } : {}),
      },
    });
    this.child = proc;

    const stderrChunks: string[] = [];
    proc.stderr?.on("data", (buf: Buffer) => {
      stderrChunks.push(buf.toString("utf8"));
      if (stderrChunks.length > 40) stderrChunks.shift();
    });

    try {
      await waitForHealth(baseUrl, this.token, proc);
    } catch (err) {
      await this.stop();
      const tail = stderrChunks.join("").trim();
      throw new Error(
        `${err instanceof Error ? err.message : String(err)}${tail ? `\n${tail}` : ""}`
      );
    }

    if (!this.usePackaged) {
      recordLastKnownGood(this.repoRoot);
    }

    proc.once("exit", (code) => {
      if (this.child === proc) this.child = null;
      if (this.stopping || this.restarting) return;
      if (code === RELOAD_EXIT_CODE && !this.usePackaged) {
        void this.handleSupervisedExit();
      }
    });
  }

  private async handleSupervisedExit(): Promise<void> {
    if (this.restarting) return this.restarting;
    this.restarting = (async () => {
      try {
        await this.spawnAndWait();
        this.hooks.onReloaded?.();
      } catch (err) {
        if (rollbackToLastKnownGood(this.repoRoot)) {
          try {
            await this.spawnAndWait();
            this.hooks.onReloaded?.();
            return;
          } catch (rbErr) {
            this.hooks.onError?.(rbErr instanceof Error ? rbErr.message : String(rbErr));
            return;
          }
        }
        this.hooks.onError?.(err instanceof Error ? err.message : String(err));
      } finally {
        this.restarting = null;
      }
    })();
    return this.restarting;
  }

  async restart(): Promise<void> {
    if (this.restarting) return this.restarting;
    if (this.connection?.mode !== "sidecar") {
      this.hooks.onReloaded?.();
      return;
    }
    this.restarting = (async () => {
      try {
        await this.stop();
        await this.spawnAndWait();
        this.hooks.onReloaded?.();
      } finally {
        this.restarting = null;
      }
    })();
    return this.restarting;
  }

  getConnection(): SidecarConnection | null {
    return this.connection;
  }

  async stop(): Promise<void> {
    const proc = this.child;
    this.child = null;
    if (!proc || proc.killed || proc.exitCode !== null) return;
    this.stopping = true;
    try {
      await new Promise<void>((resolve) => {
        const done = () => resolve();
        proc.once("exit", done);
        if (process.platform === "win32" && proc.pid) {
          const killer = spawn("taskkill", ["/pid", String(proc.pid), "/t", "/f"], {
            windowsHide: true,
            stdio: "ignore",
          });
          killer.once("error", () => proc.kill());
        } else {
          proc.kill("SIGTERM");
        }
        setTimeout(() => {
          if (proc.exitCode === null) proc.kill("SIGKILL");
          resolve();
        }, 2500).unref();
      });
    } finally {
      this.stopping = false;
    }
  }
}

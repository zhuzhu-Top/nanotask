import { spawn, type ChildProcess } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";

export interface SidecarConnection {
  baseUrl: string;
  token: string;
  mode: "sidecar" | "external";
}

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

  async start(repoRoot: string, workspacePath: string): Promise<SidecarConnection> {
    const externalUrl = process.env.NANOTASK_SERVER_URL?.trim().replace(/\/+$/, "");
    const externalToken = process.env.NANOTASK_TOKEN?.trim() ?? "";
    if (externalUrl) {
      await waitForHealth(externalUrl, externalToken, null, 8_000);
      this.connection = { baseUrl: externalUrl, token: externalToken, mode: "external" };
      return this.connection;
    }

    const port = await findPreferredPort();
    const token = crypto.randomBytes(24).toString("hex");
    const baseUrl = `http://127.0.0.1:${port}`;

    const packagedBinName = process.platform === "win32" ? "nanotask-sidecar.exe" : "nanotask-sidecar";
    const packagedSidecar = path.join(repoRoot, "sidecar", packagedBinName);
    const usePackaged = fs.existsSync(packagedSidecar);
    const executable = usePackaged ? packagedSidecar : resolvePythonExecutable(repoRoot);
    const uiDistDir = path.join(repoRoot, "ui-dist");

    const args = [
      ...(usePackaged ? [] : ["-m", "nanotask"]),
      "ui",
      "--host",
      "127.0.0.1",
      "--port",
      String(port),
      "--token",
      token,
      "--workspace",
      workspacePath,
    ];

    const proc = spawn(executable, args, {
      cwd: usePackaged ? workspacePath : repoRoot,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUTF8: "1",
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
      await waitForHealth(baseUrl, token, proc);
    } catch (err) {
      await this.stop();
      const tail = stderrChunks.join("").trim();
      throw new Error(
        `${err instanceof Error ? err.message : String(err)}${tail ? `\n${tail}` : ""}`
      );
    }

    this.connection = { baseUrl, token, mode: "sidecar" };
    return this.connection;
  }

  getConnection(): SidecarConnection | null {
    return this.connection;
  }

  async stop(): Promise<void> {
    const proc = this.child;
    this.child = null;
    if (!proc || proc.killed || proc.exitCode !== null) return;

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
  }
}

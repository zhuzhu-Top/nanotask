import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, screen, shell } from "electron";
import fs from "node:fs";
import path from "node:path";
import { SidecarManager, type SidecarConnection } from "./sidecar";

interface WindowBoundsPref {
  x?: number;
  y?: number;
  width: number;
  height: number;
  isMaximized?: boolean;
}

interface IdePrefs {
  windowBounds?: WindowBoundsPref;
  zoomFactor?: number;
  [key: string]: unknown;
}

let mainWindow: BrowserWindow | null = null;
let connectionPromise: Promise<SidecarConnection> | null = null;
const sidecar = new SidecarManager({
  onReloaded: () => {
    mainWindow?.webContents.reloadIgnoringCache();
  },
  onError: (msg) => {
    dialog.showErrorBox("NanoTask Reload Failed", msg);
  },
});

function prefsFilePath(): string {
  return path.join(app.getPath("userData"), "ide-prefs.json");
}

function readPrefs(): IdePrefs {
  try {
    const raw = fs.readFileSync(prefsFilePath(), "utf8");
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as IdePrefs) : {};
  } catch {
    return {};
  }
}

function writePrefs(patch: Record<string, unknown>): IdePrefs {
  const next = { ...readPrefs(), ...patch };
  fs.mkdirSync(path.dirname(prefsFilePath()), { recursive: true });
  fs.writeFileSync(prefsFilePath(), JSON.stringify(next, null, 2), "utf8");
  return next;
}

function resolveRestoredBounds(saved?: WindowBoundsPref): WindowBoundsPref {
  const primary = screen.getPrimaryDisplay().workArea;
  const fallback: WindowBoundsPref = {
    width: Math.min(1480, Math.max(960, Math.round(primary.width * 0.88))),
    height: Math.min(920, Math.max(660, Math.round(primary.height * 0.88))),
  };
  if (!saved || typeof saved.width !== "number" || typeof saved.height !== "number") {
    return fallback;
  }
  const width = Math.max(860, Math.round(saved.width));
  const height = Math.max(600, Math.round(saved.height));
  if (typeof saved.x === "number" && typeof saved.y === "number") {
    const visible = screen.getAllDisplays().some((d) => {
      const a = d.workArea;
      return (
        saved.x! + width > a.x + 80 &&
        saved.x! < a.x + a.width - 80 &&
        saved.y! + height > a.y + 80 &&
        saved.y! < a.y + a.height - 80
      );
    });
    if (visible) {
      return { x: Math.round(saved.x), y: Math.round(saved.y), width, height, isMaximized: Boolean(saved.isMaximized) };
    }
  }
  return { width: Math.min(width, primary.width), height: Math.min(height, primary.height), isMaximized: Boolean(saved.isMaximized) };
}

function resolveRepoRoot(): string {
  if (app.isPackaged) {
    return process.resourcesPath;
  }
  return path.resolve(__dirname, "..", "..");
}

function resolveUiEntry(_repoRoot: string, conn: SidecarConnection): { type: "url"; value: string } {
  const devUrl = process.env.NANOTASK_DEV_URL?.trim();
  if (devUrl) {
    const u = new URL(devUrl);
    if (conn.token) u.searchParams.set("token", conn.token);
    return { type: "url", value: u.toString() };
  }
  const u = new URL(conn.baseUrl);
  if (conn.token) u.searchParams.set("token", conn.token);
  return { type: "url", value: u.toString() };
}

function sendCommand(commandId: string): void {
  mainWindow?.webContents.send("nanotask:menuCommand", commandId);
}

function adjustZoom(win: BrowserWindow, delta: number | "reset"): void {
  const cur = win.webContents.getZoomFactor();
  const next = delta === "reset" ? 1.0 : Math.max(0.75, Math.min(1.5, Math.round((cur + delta) * 20) / 20));
  win.webContents.setZoomFactor(next);
  writePrefs({ zoomFactor: next });
}

function installIdeShortcuts(win: BrowserWindow): void {
  win.webContents.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown") return;
    const mod = process.platform === "darwin" ? input.meta : input.control;
    const key = input.key.toLowerCase();

    if (mod && key === "w") {
      event.preventDefault();
      sendCommand("editor.closeActiveTab");
      return;
    }
    if (mod && key === "r" && !input.shift) {
      event.preventDefault();
      return;
    }
    if (mod && input.shift && key === "r") {
      event.preventDefault();
      sendCommand("workbench.reloadWindow");
      return;
    }
    if (mod && key === "b" && !input.shift && !input.alt) {
      event.preventDefault();
      sendCommand("workbench.toggleSidebar");
      return;
    }
    if (mod && input.alt && key === "b") {
      event.preventDefault();
      sendCommand("workbench.toggleChatDock");
      return;
    }
    if (mod && (key === "=" || key === "+")) {
      event.preventDefault();
      adjustZoom(win, 0.05);
      return;
    }
    if (mod && key === "-") {
      event.preventDefault();
      adjustZoom(win, -0.05);
      return;
    }
    if (mod && key === "0") {
      event.preventDefault();
      adjustZoom(win, "reset");
      return;
    }
    if (mod && input.shift && key === "i") {
      event.preventDefault();
      win.webContents.toggleDevTools();
      return;
    }
    if (mod && input.shift && key === "p") {
      event.preventDefault();
      sendCommand("workbench.commandPalette");
      return;
    }
    if (mod && key === "p" && !input.shift) {
      event.preventDefault();
      sendCommand("workbench.quickOpen");
      return;
    }
    if (mod && input.shift && key === "f") {
      event.preventDefault();
      sendCommand("workbench.globalSearch");
      return;
    }
    if (mod && key === "k" && !input.shift) {
      event.preventDefault();
      sendCommand("ai.inlineEdit");
    }
  });
}

function buildApplicationMenu(): void {
  const template: Electron.MenuItemConstructorOptions[] = [
    {
      label: "File",
      submenu: [
        { label: "Open Folder...", accelerator: "CmdOrCtrl+O", click: () => sendCommand("workspace.openFolder") },
        { label: "Save File", accelerator: "CmdOrCtrl+S", click: () => sendCommand("editor.saveActive") },
        { label: "Close Tab", click: () => sendCommand("editor.closeActiveTab") },
        { type: "separator" },
        { role: "quit" },
      ],
    },
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { label: "Command Palette...", click: () => sendCommand("workbench.commandPalette") },
        { label: "Quick Open...", click: () => sendCommand("workbench.quickOpen") },
        { label: "Global Search...", click: () => sendCommand("workbench.globalSearch") },
        { label: "Toggle Left Sidebar", accelerator: "CmdOrCtrl+B", click: () => sendCommand("workbench.toggleSidebar") },
        { label: "Toggle AI Chat Panel", accelerator: "CmdOrCtrl+Alt+B", click: () => sendCommand("workbench.toggleChatDock") },
        { label: "Toggle Terminal", click: () => sendCommand("terminal.toggle") },
        { type: "separator" },
        { label: "Zoom In", accelerator: "CmdOrCtrl+=", click: () => mainWindow && adjustZoom(mainWindow, 0.05) },
        { label: "Zoom Out", accelerator: "CmdOrCtrl+-", click: () => mainWindow && adjustZoom(mainWindow, -0.05) },
        { label: "Reset Zoom", accelerator: "CmdOrCtrl+0", click: () => mainWindow && adjustZoom(mainWindow, "reset") },
        { type: "separator" },
        { label: "Reload Window", accelerator: "CmdOrCtrl+Shift+R", click: () => sendCommand("workbench.reloadWindow") },
        {
          label: "Relaunch Desktop App",
          click: () => {
            void sidecar.stop().finally(() => {
              app.relaunch();
              app.exit(0);
            });
          },
        },
        { type: "separator" },
        { role: "toggleDevTools" },
        { role: "togglefullscreen" },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

async function createMainWindow(): Promise<void> {
  const repoRoot = resolveRepoRoot();
  const initialWorkspace =
    process.env.NANOTASK_WORKSPACE?.trim() || (app.isPackaged ? app.getPath("home") : repoRoot);

  if (!connectionPromise) {
    connectionPromise = sidecar.start(repoRoot, initialWorkspace);
  }
  const conn = await connectionPromise;

  const preloadPath = path.join(__dirname, "preload.js");
  if (!fs.existsSync(preloadPath)) {
    throw new Error(`Missing Electron preload script: ${preloadPath}`);
  }

  const prefs = readPrefs();
  const bounds = resolveRestoredBounds(prefs.windowBounds);

  const win = new BrowserWindow({
    ...(typeof bounds.x === "number" && typeof bounds.y === "number" ? { x: bounds.x, y: bounds.y } : {}),
    width: bounds.width,
    height: bounds.height,
    minWidth: 860,
    minHeight: 600,
    frame: false,
    ...(process.platform === "darwin" ? { titleBarStyle: "hidden" as const } : {}),
    backgroundColor: "#141312",
    show: false,
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mainWindow = win;
  installIdeShortcuts(win);

  if (typeof prefs.zoomFactor === "number" && prefs.zoomFactor >= 0.75 && prefs.zoomFactor <= 1.5) {
    win.webContents.setZoomFactor(prefs.zoomFactor);
  }

  let saveTimer: NodeJS.Timeout | null = null;
  const persistBounds = () => {
    if (win.isDestroyed()) return;
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      if (win.isDestroyed()) return;
      const normal = win.getNormalBounds();
      writePrefs({
        windowBounds: {
          x: normal.x,
          y: normal.y,
          width: normal.width,
          height: normal.height,
          isMaximized: win.isMaximized(),
        },
      });
    }, 300);
  };
  win.on("resize", persistBounds);
  win.on("move", persistBounds);
  win.on("maximize", persistBounds);
  win.on("unmaximize", persistBounds);

  win.once("ready-to-show", () => {
    if (bounds.isMaximized) win.maximize();
    win.show();
  });
  win.on("closed", () => {
    if (saveTimer) clearTimeout(saveTimer);
    if (mainWindow === win) mainWindow = null;
  });

  const entry = resolveUiEntry(repoRoot, conn);
  await win.loadURL(entry.value);
}

ipcMain.handle("nanotask:getServerConnection", async () => {
  if (!connectionPromise) {
    const repoRoot = resolveRepoRoot();
    const ws = process.env.NANOTASK_WORKSPACE?.trim() || (app.isPackaged ? app.getPath("home") : repoRoot);
    connectionPromise = sidecar.start(repoRoot, ws);
  }
  return connectionPromise;
});

ipcMain.handle("nanotask:pickFolder", async () => {
  const target = mainWindow ?? BrowserWindow.getFocusedWindow() ?? undefined;
  const opts: Electron.OpenDialogOptions = { properties: ["openDirectory"] };
  const result = target ? await dialog.showOpenDialog(target, opts) : await dialog.showOpenDialog(opts);
  if (result.canceled || result.filePaths.length === 0) return null;
  return result.filePaths[0];
});

ipcMain.handle("nanotask:openExternal", async (_ev, url: string) => {
  if (/^https?:\/\//i.test(url)) {
    await shell.openExternal(url);
  }
});

ipcMain.handle("nanotask:windowControls", (_ev, action: "minimize" | "maximize" | "close") => {
  if (!mainWindow) return;
  if (action === "minimize") mainWindow.minimize();
  else if (action === "maximize") {
    if (mainWindow.isMaximized()) mainWindow.unmaximize();
    else mainWindow.maximize();
  } else if (action === "close") mainWindow.close();
});

ipcMain.handle("nanotask:reloadWindow", async (_ev, mode: "soft" | "full" = "soft") => {
  if (mode === "full") {
    await sidecar.stop();
    app.relaunch();
    app.exit(0);
    return;
  }
  await sidecar.restart();
});

ipcMain.handle("nanotask:loadPreferences", () => readPrefs());

ipcMain.handle("nanotask:savePreferences", (_ev, patch: Record<string, unknown>) => writePrefs(patch));

ipcMain.handle("nanotask:clipboardWrite", (_ev, text: string) => {
  clipboard.writeText(String(text ?? ""));
});

ipcMain.handle("nanotask:clipboardRead", () => clipboard.readText());

app.whenReady().then(async () => {
  buildApplicationMenu();
  try {
    await createMainWindow();
  } catch (err) {
    dialog.showErrorBox(
      "NanoTask IDE Startup Error",
      err instanceof Error ? err.message : String(err)
    );
    app.quit();
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

app.on("before-quit", (event) => {
  if (sidecar.getConnection()?.mode === "sidecar") {
    event.preventDefault();
    void sidecar.stop().finally(() => app.exit(0));
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    void createMainWindow();
  }
});

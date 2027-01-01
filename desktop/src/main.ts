import { app, BrowserWindow, dialog, ipcMain, Menu, shell } from "electron";
import fs from "node:fs";
import path from "node:path";
import { SidecarManager, type SidecarConnection } from "./sidecar";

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

function resolveRepoRoot(): string {
  if (app.isPackaged) {
    return process.resourcesPath;
  }
  return path.resolve(__dirname, "..", "..");
}

function resolveUiEntry(repoRoot: string, conn: SidecarConnection): { type: "url"; value: string } {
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
        { label: "Toggle Terminal", click: () => sendCommand("terminal.toggle") },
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

  const win = new BrowserWindow({
    width: 1480,
    height: 920,
    minWidth: 1024,
    minHeight: 680,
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

  win.once("ready-to-show", () => {
    win.show();
  });
  win.on("closed", () => {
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

function prefsFilePath(): string {
  return path.join(app.getPath("userData"), "ide-prefs.json");
}

ipcMain.handle("nanotask:loadPreferences", () => {
  try {
    const raw = fs.readFileSync(prefsFilePath(), "utf8");
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
});

ipcMain.handle("nanotask:savePreferences", (_ev, patch: Record<string, unknown>) => {
  let cur: Record<string, unknown> = {};
  try {
    const raw = fs.readFileSync(prefsFilePath(), "utf8");
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") cur = parsed as Record<string, unknown>;
  } catch {
    // fresh file
  }
  const next = { ...cur, ...patch };
  fs.mkdirSync(path.dirname(prefsFilePath()), { recursive: true });
  fs.writeFileSync(prefsFilePath(), JSON.stringify(next, null, 2), "utf8");
  return next;
});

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

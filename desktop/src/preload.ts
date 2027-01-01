import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("nanotaskDesktop", {
  getServerConnection: () => ipcRenderer.invoke("nanotask:getServerConnection"),
  pickFolder: () => ipcRenderer.invoke("nanotask:pickFolder"),
  openExternal: (url: string) => ipcRenderer.invoke("nanotask:openExternal", url),
  windowControls: (action: "minimize" | "maximize" | "close") =>
    ipcRenderer.invoke("nanotask:windowControls", action),
  reloadWindow: (mode: "soft" | "full" = "soft") =>
    ipcRenderer.invoke("nanotask:reloadWindow", mode),
  loadPreferences: () => ipcRenderer.invoke("nanotask:loadPreferences"),
  savePreferences: (patch: Record<string, unknown>) =>
    ipcRenderer.invoke("nanotask:savePreferences", patch),
  clipboardWrite: (text: string) => ipcRenderer.invoke("nanotask:clipboardWrite", text),
  clipboardRead: () => ipcRenderer.invoke("nanotask:clipboardRead"),
  onMenuCommand: (cb: (commandId: string) => void) => {
    const listener = (_ev: Electron.IpcRendererEvent, commandId: string) => cb(commandId);
    ipcRenderer.on("nanotask:menuCommand", listener);
    return () => ipcRenderer.removeListener("nanotask:menuCommand", listener);
  },
});

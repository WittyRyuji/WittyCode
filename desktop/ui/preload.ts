// Sandboxed preload: import only Electron, never export an IPC event, arbitrary channel or file primitive.
import { contextBridge, ipcRenderer } from "electron";

if (process.isMainFrame) {
  // The main process supplies the allowlist, not the rendered page. A sandboxed preload cannot import local modules.
  const argument = (prefix: string) => process.argv.find(arg => arg.startsWith(prefix))?.slice(prefix.length);
  const names = (argument("--wittycode-commands=") ?? "").split(",")
    .filter(name => /^[a-z][a-zA-Z0-9]*\.[a-z][a-zA-Z0-9]*$/.test(name));
  const commands = Object.fromEntries(names.map(name => [name, async (params: object = {}) => {
    const response = await ipcRenderer.invoke(`witty:${name}`, params);
    if (!response.ok) throw new Error(response.error);
    return response.value;
  }]));
  contextBridge.exposeInMainWorld("wittycode", {
    buildId: argument("--wittycode-build-id="),
    commands,
    onEvent(listener: (name: string, payload: unknown) => void) {
      const receive = (_event: Electron.IpcRendererEvent, name: string, payload: unknown) => listener(name, payload);
      ipcRenderer.on("witty:event", receive);
      return () => { ipcRenderer.removeListener("witty:event", receive); };
    },
  });
}

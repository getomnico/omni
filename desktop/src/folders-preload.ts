import { contextBridge, ipcRenderer } from 'electron';

// A sandboxed preload can't import local modules, so this repeats the channel names in local/service.ts.
const SETTINGS_CHANNEL = 'omni:folders';
const SETTINGS_CHANGED_CHANNEL = 'omni:folders-changed';

// Only the app's own Local folders page gets this.
if (window.location.protocol === 'file:' && window.location.pathname.endsWith('/folders.html')) {
    contextBridge.exposeInMainWorld('omniFolders', {
        state: () => ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'state' }),
        add: () => ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'add' }),
        remove: (rootId: string) => ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'remove', rootId }),
        reveal: (rootId: string) => ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'reveal', rootId }),
        setReadOnly: (rootId: string, readOnly: boolean) =>
            ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'set', rootId, readOnly }),
        setAllowEnvFiles: (rootId: string, allowEnvFiles: boolean) =>
            ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'set', rootId, allowEnvFiles }),
        setAllowCommands: (rootId: string, allowCommands: boolean) =>
            ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'set', rootId, allowCommands }),
        removePrefix: (rootId: string, prefix: string) =>
            ipcRenderer.invoke(SETTINGS_CHANNEL, { action: 'remove-prefix', rootId, prefix }),
        onChange: (listener: () => void) => {
            ipcRenderer.on(SETTINGS_CHANGED_CHANNEL, () => listener());
        },
    });
}

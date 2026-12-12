import { contextBridge, ipcRenderer } from 'electron';

// A sandboxed preload can't import local modules, so this repeats the channel name in main.ts.
const OPEN_EXTERNAL_CHANNEL = 'omni:open-external';
const LOCAL_FOLDERS_CHANNEL = 'omni:local-folders';
const PICK_FOLDER_CHANNEL = 'omni:pick-folder';

function argValue(name: string): string | null {
    const prefix = `--${name}=`;
    const arg = process.argv.find((a) => a.startsWith(prefix));
    return arg ? arg.slice(prefix.length) : null;
}

function notAvailable(name: string): () => Promise<never> {
    return () => Promise.reject(new Error(`${name} is not available in this version of Omni`));
}

const workspaceOrigin = argValue('omni-workspace-origin');
const appVersion = argValue('omni-app-version');

// Only the workspace itself gets the bridge; bundled pages and anything else loaded in the window do not.
if (workspaceOrigin !== null && appVersion !== null && window.location.origin === workspaceOrigin) {
    contextBridge.exposeInMainWorld('omniDesktop', {
        version: appVersion,
        platform: process.platform,
        openExternal: (url: string): Promise<void> =>
            ipcRenderer.invoke(OPEN_EXTERNAL_CHANNEL, url),
        connectors: {
            authorizeInBrowser: notAvailable('connectors.authorizeInBrowser'),
        },
        // The page can see which folders are shared and ask the user to share one. Tool calls
        // never go through the page: they arrive over the device channel in the main process.
        files: {
            listFolders: (): Promise<{ root_id: string; label: string; read_only: boolean }[]> =>
                ipcRenderer.invoke(LOCAL_FOLDERS_CHANNEL),
            pickFolder: (): Promise<{ root_id: string; label: string; read_only: boolean } | null> =>
                ipcRenderer.invoke(PICK_FOLDER_CHANNEL),
        },
    });
}

const SHELL_ACTIONS = new Set(['sign-in', 'retry', 'sign-out']);

// The app's own bundled pages (sign-in, waking, errors) get a way to ask the app to act. Nothing else does.
if (window.location.protocol === 'file:') {
    contextBridge.exposeInMainWorld('omniShell', {
        action: (name: string) => {
            if (SHELL_ACTIONS.has(name)) ipcRenderer.send('omni-shell', name);
        },
    });
}

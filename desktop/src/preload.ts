import { contextBridge } from 'electron';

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
        connectors: {
            authorizeInBrowser: notAvailable('connectors.authorizeInBrowser'),
        },
        localTools: {
            list: notAvailable('localTools.list'),
            run: notAvailable('localTools.run'),
        },
        files: {
            pickFolder: notAvailable('files.pickFolder'),
        },
    });
}

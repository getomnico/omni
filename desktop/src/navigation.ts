import { shell, WebContents } from 'electron';
import { Workspace } from './workspace';

export function isWorkspaceUrl(workspace: Workspace, raw: string): boolean {
    try {
        return new URL(raw).origin === workspace.origin;
    } catch {
        return false;
    }
}

/** Links the workspace may ask the app to open in the system browser: https, or its own origin. */
export function isAllowedExternalUrl(workspace: Workspace, raw: string): boolean {
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        return false;
    }
    if (url.username || url.password) return false;
    return url.protocol === 'https:' || url.origin === workspace.origin;
}

export function openInSystemBrowser(raw: string): void {
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        return;
    }
    if (url.protocol !== 'https:') return;
    void shell.openExternal(url.toString());
}

/**
 * The main frame stays on the workspace origin. Anything else is handed to the system browser,
 * including every window.open, so no second Electron window can ever be created by page content.
 */
export function lockNavigation(contents: WebContents, workspace: Workspace): void {
    contents.setWindowOpenHandler(({ url }) => {
        openInSystemBrowser(url);
        return { action: 'deny' };
    });

    const guard = (event: Electron.Event, url: string, isMainFrame: boolean) => {
        if (!isMainFrame) return;
        if (isWorkspaceUrl(workspace, url)) return;
        event.preventDefault();
        openInSystemBrowser(url);
    };

    contents.on('will-navigate', (event) => guard(event, event.url, event.isMainFrame));
    contents.on('will-redirect', (event) => guard(event, event.url, event.isMainFrame));
}

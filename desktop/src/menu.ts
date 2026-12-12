import { app, BrowserWindow, Menu, MenuItemConstructorOptions } from 'electron';
import { getUpdateState, openReleasePage, restartToUpdate } from './updater';

function updateMenuItems(): MenuItemConstructorOptions[] {
    const update = getUpdateState();
    switch (update.kind) {
        case 'ready':
            return [{ label: 'Restart to update', click: restartToUpdate }];
        case 'manual':
            return [{ label: `New version available (${update.version})`, click: openReleasePage }];
        case 'none':
            return [];
    }
}

/** onSignOut and onLocalFolders add their items to the File menu, for an app signed in through Omni Cloud. */
export function buildMenu(options: { onSignOut?: () => void; onLocalFolders?: () => void } = {}): Menu {
    const isMac = process.platform === 'darwin';
    const template: MenuItemConstructorOptions[] = [
        ...(isMac ? [{ role: 'appMenu' as const }] : []),
        {
            label: 'File',
            submenu: [
                ...(options.onLocalFolders
                    ? [{ label: 'Local folders…', click: options.onLocalFolders }]
                    : []),
                ...(options.onSignOut
                    ? [
                          { label: 'Sign out', click: options.onSignOut },
                          { type: 'separator' as const },
                      ]
                    : []),
                isMac ? { role: 'close' as const } : { role: 'quit' as const },
            ],
        },
        { role: 'editMenu' },
        {
            label: 'View',
            submenu: [
                { role: 'reload' },
                { role: 'forceReload' },
                ...(app.isPackaged ? [] : [{ role: 'toggleDevTools' as const }]),
                { type: 'separator' },
                { role: 'resetZoom' },
                { role: 'zoomIn' },
                { role: 'zoomOut' },
                { type: 'separator' },
                { role: 'togglefullscreen' },
            ],
        },
        { role: 'windowMenu' },
        ...updateMenuItems(),
    ];
    return Menu.buildFromTemplate(template);
}

/** Electron shows no context menu by default; give text fields the usual edit actions. */
export function attachContextMenu(win: BrowserWindow): void {
    win.webContents.on('context-menu', (_event, params) => {
        const { editFlags, isEditable, selectionText } = params;
        const items: MenuItemConstructorOptions[] = [];
        if (isEditable) {
            items.push(
                { role: 'undo', enabled: editFlags.canUndo },
                { role: 'redo', enabled: editFlags.canRedo },
                { type: 'separator' },
                { role: 'cut', enabled: editFlags.canCut },
                { role: 'copy', enabled: editFlags.canCopy },
                { role: 'paste', enabled: editFlags.canPaste },
                { type: 'separator' },
                { role: 'selectAll', enabled: editFlags.canSelectAll },
            );
        } else if (selectionText.trim().length > 0) {
            items.push({ role: 'copy' });
        }
        if (items.length > 0) Menu.buildFromTemplate(items).popup({ window: win });
    });
}

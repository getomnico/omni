import { app, BrowserWindow, dialog, ipcMain, type IpcMainInvokeEvent, net, shell } from 'electron';
import { join } from 'node:path';
import { DeviceChannel } from './channel.ts';
import { GrantError, GrantStore } from './grants.ts';
import { ToolLog } from './log.ts';
import type { RootAnnouncement, ToolRequest, ToolResult } from './protocol.ts';
import { execute } from './tools.ts';

// The workspace page's preload repeats these names, since a sandboxed preload can't import modules.
const PAGE_LIST_CHANNEL = 'omni:local-folders';
const PAGE_PICK_CHANNEL = 'omni:pick-folder';
const SETTINGS_CHANNEL = 'omni:folders';
const SETTINGS_CHANGED_CHANNEL = 'omni:folders-changed';

const PAGES_DIR = join(__dirname, '..', '..', 'pages');

const NOTICE_MESSAGE = [
    'Omni can list, search and read files in folders you share. It asks you before it changes a file.',
    "Files it reads are sent to your workspace, saved in the chat, and sent to the AI model your workspace uses. Only share folders you're comfortable sending there.",
    'Omni never reads .ssh, cloud credentials, browser profiles or .env files, even inside a shared folder.',
].join('\n\n');

export interface ChannelTarget {
    origin: string;
    deviceToken: string;
    /** Whether the workspace is asleep, checked without waking it. */
    isAsleep: () => Promise<boolean>;
    onRevoked: () => void;
}

type SettingsAction =
    | { action: 'state' }
    | { action: 'add' }
    | { action: 'remove'; rootId: string }
    | { action: 'set'; rootId: string; readOnly?: boolean; allowEnvFiles?: boolean }
    | { action: 'reveal'; rootId: string };

function parseSettingsAction(raw: unknown): SettingsAction | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const { action, rootId, readOnly, allowEnvFiles } = raw as Record<string, unknown>;
    if (action === 'state' || action === 'add') return { action };
    if (typeof rootId !== 'string') return null;
    if (action === 'remove' || action === 'reveal') return { action, rootId };
    if (action === 'set') {
        if (readOnly !== undefined && typeof readOnly !== 'boolean') return null;
        if (allowEnvFiles !== undefined && typeof allowEnvFiles !== 'boolean') return null;
        return { action, rootId, readOnly, allowEnvFiles };
    }
    return null;
}

/**
 * Shared folders, the tool log, the device channel, and the Local folders window. Tool requests only
 * arrive over the channel; the workspace page can only list folder labels and open the picker.
 */
export class LocalFiles {
    private readonly grants: GrantStore;
    private readonly log: ToolLog;
    private channel: DeviceChannel | null = null;
    private channelOrigin: string | null = null;
    private settingsWindow: BrowserWindow | null = null;

    private readonly isWorkspaceFrame: (event: IpcMainInvokeEvent) => boolean;

    constructor(isWorkspaceFrame: (event: IpcMainInvokeEvent) => boolean) {
        this.isWorkspaceFrame = isWorkspaceFrame;
        const dir = app.getPath('userData');
        this.grants = new GrantStore(join(dir, 'folders.json'));
        this.log = new ToolLog(join(dir, 'tool-log.json'));
        this.grants.onChange(() => {
            this.channel?.rootsChanged();
            this.notifySettings();
        });
        this.log.onChange(() => this.notifySettings());
        app.on('before-quit', () => this.log.flush());
        this.registerIpc();
    }

    /** Opens the channel for a signed-in device, or nudges the open one to reconnect now. */
    connect(target: ChannelTarget): void {
        if (this.channel && this.channelOrigin === target.origin) {
            this.channel.nudge();
            return;
        }
        this.disconnect();
        this.channelOrigin = target.origin;
        this.channel = new DeviceChannel({
            origin: target.origin,
            deviceToken: target.deviceToken,
            fetch: (url, init) => net.fetch(url, init),
            roots: () => this.grants.announcement(),
            handle: (request) => this.handle(request),
            isAsleep: target.isAsleep,
            onRevoked: () => {
                this.disconnect();
                target.onRevoked();
            },
            onConnectedChange: () => this.notifySettings(),
            log: (message) => console.warn(`[local files] ${message}`),
        });
        this.channel.start();
        this.notifySettings();
    }

    disconnect(): void {
        this.channel?.stop();
        this.channel = null;
        this.channelOrigin = null;
        this.notifySettings();
    }

    openSettings(): void {
        if (this.settingsWindow) {
            this.settingsWindow.focus();
            return;
        }
        const win = new BrowserWindow({
            width: 720,
            height: 640,
            minWidth: 520,
            minHeight: 420,
            title: 'Local folders',
            webPreferences: {
                preload: join(__dirname, '..', 'folders-preload.js'),
                contextIsolation: true,
                sandbox: true,
                nodeIntegration: false,
                webviewTag: false,
            },
        });
        win.setMenuBarVisibility(false);
        win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
        win.webContents.on('will-navigate', (event) => event.preventDefault());
        win.on('closed', () => {
            if (this.settingsWindow === win) this.settingsWindow = null;
        });
        this.settingsWindow = win;
        void win.loadFile(join(PAGES_DIR, 'folders.html'));
    }

    private async handle(request: ToolRequest): Promise<ToolResult> {
        const grant = this.grants.get(request.rootId);
        const result = await execute(request, (id) => this.grants.get(id));
        this.log.add({
            time: new Date().toISOString(),
            tool: request.tool,
            folder: grant?.label ?? '(not shared)',
            path: request.input.path,
            ok: result.ok,
            resultBytes: Buffer.byteLength(result.content ?? result.error ?? '', 'utf8'),
        });
        return result;
    }

    /** Explains what sharing means the first time, then shows the folder picker. */
    private async pickFolder(parent: BrowserWindow | null): Promise<RootAnnouncement | null> {
        if (!this.grants.noticeShown) {
            const options = {
                type: 'info' as const,
                buttons: ['Choose folder', 'Cancel'],
                defaultId: 0,
                cancelId: 1,
                message: 'Share a folder with Omni?',
                detail: NOTICE_MESSAGE,
            };
            const { response } = parent
                ? await dialog.showMessageBox(parent, options)
                : await dialog.showMessageBox(options);
            if (response !== 0) return null;
            this.grants.markNoticeShown();
        }
        const options = {
            title: 'Share a folder with Omni',
            buttonLabel: 'Share folder',
            properties: ['openDirectory' as const, 'createDirectory' as const],
        };
        const picked = parent ? await dialog.showOpenDialog(parent, options) : await dialog.showOpenDialog(options);
        if (picked.canceled || picked.filePaths.length === 0) return null;
        try {
            const grant = this.grants.add(picked.filePaths[0]);
            return { root_id: grant.rootId, label: grant.label, read_only: grant.readOnly };
        } catch (err) {
            if (!(err instanceof GrantError)) throw err;
            const box = { type: 'warning' as const, message: "That folder can't be shared", detail: err.message };
            if (parent) await dialog.showMessageBox(parent, box);
            else await dialog.showMessageBox(box);
            return null;
        }
    }

    private settingsState() {
        return {
            connected: this.channel?.isConnected ?? false,
            workspace: this.channelOrigin === null ? null : new URL(this.channelOrigin).host,
            folders: this.grants.list().map(({ rootId, path, label, readOnly, allowEnvFiles }) => ({
                rootId,
                path,
                label,
                readOnly,
                allowEnvFiles,
            })),
            log: this.log.list(),
        };
    }

    private notifySettings(): void {
        this.settingsWindow?.webContents.send(SETTINGS_CHANGED_CHANNEL);
    }

    private registerIpc(): void {
        ipcMain.handle(PAGE_LIST_CHANNEL, (event) => {
            if (!this.isWorkspaceFrame(event)) throw new Error('Only the workspace can list folders');
            return this.grants.announcement();
        });
        ipcMain.handle(PAGE_PICK_CHANNEL, (event) => {
            if (!this.isWorkspaceFrame(event)) throw new Error('Only the workspace can share folders');
            return this.pickFolder(BrowserWindow.fromWebContents(event.sender));
        });
        ipcMain.handle(SETTINGS_CHANNEL, async (event, raw: unknown) => {
            const win = this.settingsWindow;
            if (!win || event.sender !== win.webContents) throw new Error('Not the Local folders window');
            const request = parseSettingsAction(raw);
            if (request === null) throw new Error('Unknown request');
            switch (request.action) {
                case 'state':
                    break;
                case 'add':
                    await this.pickFolder(win);
                    break;
                case 'remove':
                    this.grants.remove(request.rootId);
                    break;
                case 'set':
                    this.grants.update(request.rootId, request);
                    break;
                case 'reveal': {
                    const grant = this.grants.get(request.rootId);
                    if (grant) await shell.openPath(grant.path);
                    break;
                }
            }
            return this.settingsState();
        });
    }
}

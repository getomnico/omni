import { app, BrowserWindow, dialog, ipcMain, type IpcMainInvokeEvent, net, shell } from 'electron';
import { join } from 'node:path';
import { DeviceChannel } from './channel.ts';
import { type CommandOutcome, type ConfirmAnswer, type ConfirmRequest, executeCommand } from './commands.ts';
import { announce, GrantError, GrantStore } from './grants.ts';
import { ToolLog } from './log.ts';
import type { CommandToolRequest, RootAnnouncement, ToolRequest, ToolResult } from './protocol.ts';
import { execute } from './tools.ts';

// The workspace page's preload repeats these names, since a sandboxed preload can't import modules.
const PAGE_LIST_CHANNEL = 'omni:local-folders';
const PAGE_PICK_CHANNEL = 'omni:pick-folder';
const SETTINGS_CHANNEL = 'omni:folders';
const SETTINGS_CHANGED_CHANNEL = 'omni:folders-changed';

const PAGES_DIR = join(__dirname, '..', '..', 'pages');

/** How long the app's own question about a command stays up. The workspace waits a little longer. */
const CONFIRM_TIMEOUT_MS = 5 * 60_000;

const OUTCOME_NOTES: Record<CommandOutcome, string> = {
    'allowed-by-prefix': 'Always allowed',
    confirmed: 'Approved in the app',
    declined: 'Not run',
    refused: 'Refused',
};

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
    | { action: 'set'; rootId: string; readOnly?: boolean; allowEnvFiles?: boolean; allowCommands?: boolean }
    | { action: 'remove-prefix'; rootId: string; prefix: string }
    | { action: 'reveal'; rootId: string };

function parseSettingsAction(raw: unknown): SettingsAction | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const { action, rootId, readOnly, allowEnvFiles, allowCommands, prefix } = raw as Record<string, unknown>;
    if (action === 'state' || action === 'add') return { action };
    if (typeof rootId !== 'string') return null;
    if (action === 'remove' || action === 'reveal') return { action, rootId };
    if (action === 'remove-prefix') return typeof prefix === 'string' ? { action, rootId, prefix } : null;
    if (action === 'set') {
        if (readOnly !== undefined && typeof readOnly !== 'boolean') return null;
        if (allowEnvFiles !== undefined && typeof allowEnvFiles !== 'boolean') return null;
        if (allowCommands !== undefined && typeof allowCommands !== 'boolean') return null;
        return { action, rootId, readOnly, allowEnvFiles, allowCommands };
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
    /** Requests still running, so the workspace can stop them. */
    private readonly running = new Map<string, AbortController>();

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
        app.on('before-quit', () => {
            for (const controller of this.running.values()) controller.abort();
            this.log.flush();
        });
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
            cancel: (requestId) => this.running.get(requestId)?.abort(),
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
        if (request.tool === 'local_run_command') return this.handleCommand(request);
        const grant = this.grants.get(request.rootId);
        const result = await execute(request, (id) => this.grants.get(id));
        this.log.add({
            time: new Date().toISOString(),
            tool: request.tool,
            folder: grant?.label ?? '(not shared)',
            path: request.input.path,
            ok: result.ok,
            resultBytes: Buffer.byteLength(result.content ?? result.error ?? '', 'utf8'),
            note: null,
        });
        return result;
    }

    private async handleCommand(request: CommandToolRequest): Promise<ToolResult> {
        const grant = this.grants.get(request.rootId);
        const controller = new AbortController();
        this.running.set(request.id, controller);
        try {
            const { result, outcome, exitCode } = await executeCommand(
                request,
                {
                    getGrant: (id) => this.grants.get(id),
                    confirm: (ask) => this.confirmCommand(ask),
                    allowPrefix: (rootId, prefix) => this.grants.addCommandPrefix(rootId, prefix),
                },
                controller.signal,
            );
            const ended = controller.signal.aborted ? 'stopped' : exitCode === null ? null : `exit code ${exitCode}`;
            this.log.add({
                time: new Date().toISOString(),
                tool: request.tool,
                folder: grant?.label ?? '(not shared)',
                path: request.input.command,
                ok: result.ok,
                resultBytes: Buffer.byteLength(result.content ?? result.error ?? '', 'utf8'),
                note: [OUTCOME_NOTES[outcome], ended].filter(Boolean).join(', '),
            });
            return result;
        } finally {
            this.running.delete(request.id);
        }
    }

    /** Asks on this device before a command runs, with the full command and the folder. */
    private async confirmCommand(ask: ConfirmRequest): Promise<ConfirmAnswer> {
        const parent = BrowserWindow.getFocusedWindow() ?? BrowserWindow.getAllWindows()[0] ?? null;
        if (parent?.isMinimized()) parent.restore();
        parent?.flashFrame(true);
        const timeout = AbortSignal.timeout(CONFIRM_TIMEOUT_MS);
        const options = {
            type: 'question' as const,
            buttons: ['Run', "Don't run"],
            defaultId: 1,
            cancelId: 1,
            noLink: true,
            title: 'Run a command',
            message: `Run this command in ${ask.folderLabel}?`,
            detail: `${ask.command}\n\nIt runs on this computer with your access, so it can change or delete files.${
                ask.noPrefixReason ? ` It can't be always allowed because ${ask.noPrefixReason}.` : ''
            }`,
            checkboxLabel:
                ask.offeredPrefix === null
                    ? undefined
                    : `Always allow commands that start with "${ask.offeredPrefix}" in ${ask.folderLabel}`,
            checkboxChecked: false,
            signal: AbortSignal.any([ask.signal, timeout]),
        };
        try {
            const { response, checkboxChecked } = parent
                ? await dialog.showMessageBox(parent, options)
                : await dialog.showMessageBox(options);
            if (ask.signal.aborted || timeout.aborted || response !== 0) return { run: false };
            return { run: true, alwaysAllow: checkboxChecked };
        } finally {
            parent?.flashFrame(false);
        }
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
            return announce(grant);
        } catch (err) {
            if (!(err instanceof GrantError)) throw err;
            const box = { type: 'warning' as const, message: "That folder can't be shared", detail: err.message };
            if (parent) await dialog.showMessageBox(parent, box);
            else await dialog.showMessageBox(box);
            return null;
        }
    }

    private async confirmAllowCommands(parent: BrowserWindow): Promise<boolean> {
        const { response } = await dialog.showMessageBox(parent, {
            type: 'warning',
            buttons: ['Allow commands', 'Cancel'],
            defaultId: 1,
            cancelId: 1,
            noLink: true,
            message: 'Let Omni ask to run commands in this folder?',
            detail:
                'Omni can then ask to run shell commands here, such as tests or git status. Commands run with your access and can change any file you can. You approve each one, unless you choose to always allow it.',
        });
        return response === 0;
    }

    private settingsState() {
        return {
            connected: this.channel?.isConnected ?? false,
            workspace: this.channelOrigin === null ? null : new URL(this.channelOrigin).host,
            folders: this.grants
                .list()
                .map(({ rootId, path, label, readOnly, allowEnvFiles, allowCommands, commandPrefixes }) => ({
                    rootId,
                    path,
                    label,
                    readOnly,
                    allowEnvFiles,
                    allowCommands,
                    commandPrefixes,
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
                    if (request.allowCommands === true && !(await this.confirmAllowCommands(win))) break;
                    this.grants.update(request.rootId, request);
                    break;
                case 'remove-prefix':
                    this.grants.removeCommandPrefix(request.rootId, request.prefix);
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

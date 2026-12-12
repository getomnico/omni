import { app, BrowserWindow, ipcMain, Menu, net, session, shell } from 'electron';
import { join } from 'node:path';
import { buildMenu, attachContextMenu } from './menu';
import {
    isAllowedExternalUrl,
    isWorkspaceUrl,
    lockNavigation,
    openInSystemBrowser,
} from './navigation';
import { restrictPermissions } from './permissions';
import { startUpdater } from './updater';
import { loadWindowState, trackWindowState } from './window-state';
import { loadWorkspace, settingsPath, Workspace, WorkspaceConfigError } from './workspace';

// Chromium net error codes (net/base/net_error_list.h).
const ERR_ABORTED = -3;
const ERR_INTERNET_DISCONNECTED = -106;

const PAGES_DIR = join(__dirname, '..', 'pages');
const OPEN_EXTERNAL_CHANNEL = 'omni:open-external';

let mainWindow: BrowserWindow | null = null;

function showPage(win: BrowserWindow, page: string, query: Record<string, string>): void {
    void win.loadFile(join(PAGES_DIR, page), { query });
}

function createWindow(workspace: Workspace | null, configError: string | null): BrowserWindow {
    const { bounds, maximized } = loadWindowState();
    const additionalArguments = [`--omni-app-version=${app.getVersion()}`];
    if (workspace) additionalArguments.push(`--omni-workspace-origin=${workspace.origin}`);

    const win = new BrowserWindow({
        ...bounds,
        minWidth: 480,
        minHeight: 400,
        title: 'Omni',
        show: false,
        icon: join(__dirname, '..', 'resources', 'icon.png'),
        webPreferences: {
            preload: join(__dirname, 'preload.js'),
            contextIsolation: true,
            sandbox: true,
            nodeIntegration: false,
            webSecurity: true,
            webviewTag: false,
            spellcheck: true,
            additionalArguments,
        },
    });
    if (maximized) win.maximize();
    win.once('ready-to-show', () => win.show());
    trackWindowState(win);
    attachContextMenu(win);

    if (!workspace) {
        win.webContents.setWindowOpenHandler(({ url }) => {
            openInSystemBrowser(url);
            return { action: 'deny' };
        });
        win.webContents.on('will-navigate', (event) => event.preventDefault());
        showPage(win, 'setup.html', {
            settingsPath: settingsPath(),
            ...(configError ? { error: configError } : {}),
        });
        return win;
    }

    lockNavigation(win.webContents, workspace);

    win.webContents.on('did-fail-load', (_event, errorCode, _desc, validatedUrl, isMainFrame) => {
        if (!isMainFrame || errorCode === ERR_ABORTED) return;
        if (!isWorkspaceUrl(workspace, validatedUrl)) return;
        const offline = errorCode === ERR_INTERNET_DISCONNECTED || !net.isOnline();
        showPage(win, offline ? 'offline.html' : 'unreachable.html', {
            retry: validatedUrl,
            host: workspace.url.host,
        });
    });

    win.webContents.on('render-process-gone', (_event, details) => {
        if (details.reason !== 'clean-exit') win.webContents.reload();
    });

    void win.loadURL(workspace.url.toString());
    return win;
}

/** The preload only exposes this to the workspace; checked again here in case a page gets around it. */
function handleOpenExternal(workspace: Workspace): void {
    ipcMain.handle(OPEN_EXTERNAL_CHANNEL, async (event, raw: unknown) => {
        const frame = event.senderFrame;
        if (!frame || frame.parent !== null || !isWorkspaceUrl(workspace, frame.url)) {
            throw new Error('Only the workspace can open links in the browser');
        }
        if (typeof raw !== 'string' || !isAllowedExternalUrl(workspace, raw)) {
            throw new Error('Only https links or links on this workspace can be opened');
        }
        await shell.openExternal(new URL(raw).toString());
    });
}

function focusMainWindow(): void {
    if (!mainWindow) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
}

function start(): void {
    let workspace: Workspace | null = null;
    let configError: string | null = null;
    try {
        workspace = loadWorkspace();
    } catch (err) {
        if (!(err instanceof WorkspaceConfigError) && !(err instanceof SyntaxError)) throw err;
        configError = err.message;
    }

    Menu.setApplicationMenu(buildMenu());
    restrictPermissions(session.defaultSession, workspace);
    if (workspace) handleOpenExternal(workspace);

    session.defaultSession.on('will-download', (_event, item) => {
        item.setSaveDialogOptions({
            defaultPath: join(app.getPath('downloads'), item.getFilename()),
        });
    });

    const openMainWindow = () => {
        mainWindow = createWindow(workspace, configError);
        mainWindow.on('closed', () => {
            mainWindow = null;
        });
    };
    openMainWindow();
    startUpdater(() => Menu.setApplicationMenu(buildMenu()));

    // macOS keeps the app running with no windows; clicking the dock icon brings one back.
    app.on('activate', () => {
        if (mainWindow) focusMainWindow();
        else openMainWindow();
    });
}

if (!app.requestSingleInstanceLock()) {
    app.quit();
} else {
    app.on('second-instance', focusMainWindow);

    app.on('web-contents-created', (_event, contents) => {
        contents.on('will-attach-webview', (event) => event.preventDefault());
    });

    app.on('window-all-closed', () => {
        if (process.platform !== 'darwin') app.quit();
    });

    app.whenReady().then(start);
}

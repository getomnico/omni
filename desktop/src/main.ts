import { app, BrowserWindow, ipcMain, IpcMainInvokeEvent, Menu, net, session, shell } from 'electron';
import { hostname } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { Account, clearAccount, loadAccount, saveAccount, SecureStorageError } from './account';
import { cloudConfig, CloudConfig } from './cloud';
import {
    DeviceRevokedError,
    exchangeCode,
    requestSession,
    revokeDevice,
    workspaceAsleep,
    workspaceState,
} from './cloud-api';
import { LocalFiles } from './local/service.ts';
import { startLoopbackListener, LoopbackListener } from './loopback';
import { buildMenu, attachContextMenu } from './menu';
import {
    isAllowedExternalUrl,
    isWorkspaceUrl,
    lockNavigation,
    openInSystemBrowser,
} from './navigation';
import { restrictPermissions } from './permissions';
import { startUpdater } from './updater';
import {
    authorizeUrl,
    createPkce,
    createState,
    desktopPlatform,
    readCallback,
    SignInResult,
} from './sign-in';
import { loadWindowState, trackWindowState } from './window-state';
import { loadWorkspace, settingsPath, Workspace, WorkspaceConfigError } from './workspace';

// Chromium net error codes (net/base/net_error_list.h).
const ERR_ABORTED = -3;
const ERR_INTERNET_DISCONNECTED = -106;

const PAGES_DIR = join(__dirname, '..', 'pages');
const OPEN_EXTERNAL_CHANNEL = 'omni:open-external';
const SIGN_IN_TIMEOUT_MS = 5 * 60 * 1000;
const WAKE_POLL_MS = 3000;
// A workspace that sends us back to its login page this soon after we renewed the session there is left alone.
const SESSION_RETRY_MS = 60 * 1000;

let mainWindow: BrowserWindow | null = null;
let localFiles: LocalFiles | null = null;
let windowWorkspace: Workspace | null = null;

// Omni Cloud sign-in. Unused when a workspace address is set by hand.
let cloud: CloudConfig | null = null;
let account: Account | null = null;
let pendingSignIn: LoopbackListener<SignInResult> | null = null;
let lastRenewedAt = 0;
// Bumped by every sign-in, connect and sign-out, so a slower earlier one stops when it notices.
let generation = 0;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function createWindow(workspace: Workspace | null): BrowserWindow {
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

    // The workspace sends a signed-out visitor to its login page. With a device token, open a new session instead.
    win.webContents.on('did-navigate', (_event, url) => {
        const next = loginRedirect(workspace, url);
        if (next !== null && account && Date.now() - lastRenewedAt > SESSION_RETRY_MS) {
            lastRenewedAt = Date.now();
            void openWorkspace(account, generation, next);
        }
    });

    win.webContents.on('render-process-gone', (_event, details) => {
        if (details.reason !== 'clean-exit') win.webContents.reload();
    });
    return win;
}

/** Where a workspace login page would send the user after signing in, or null if url isn't its login page. */
function loginRedirect(workspace: Workspace, raw: string): string | null {
    const url = new URL(raw);
    if (url.origin !== workspace.origin || url.pathname !== '/login') return null;
    const to = url.searchParams.get('redirect_to');
    return to && to.startsWith('/') && !to.startsWith('//') ? to : '/';
}

/** The window for a workspace, or for the app's own pages when workspace is null. Replaces the old one when that changes. */
function windowFor(workspace: Workspace | null): BrowserWindow {
    if (mainWindow && windowWorkspace?.origin === workspace?.origin) return mainWindow;
    const old = mainWindow;
    const win = createWindow(workspace);
    mainWindow = win;
    windowWorkspace = workspace;
    restrictPermissions(session.defaultSession, workspace);
    win.on('closed', () => {
        if (mainWindow === win) mainWindow = null;
    });
    old?.destroy();
    return win;
}

function showPage(win: BrowserWindow, page: string, query: Record<string, string>): void {
    void win.loadFile(join(PAGES_DIR, page), { query });
}

function showSignIn(query: Record<string, string> = {}): void {
    showPage(windowFor(null), 'signin.html', query);
}

function showStatus(query: {
    title: string;
    message?: string;
    spinner?: boolean;
    retry?: boolean;
    signOut?: boolean;
}): void {
    const { title, message, spinner, retry, signOut } = query;
    showPage(windowFor(null), 'status.html', {
        title,
        ...(message ? { message } : {}),
        ...(spinner ? { spinner: '1' } : {}),
        ...(retry ? { retry: '1' } : {}),
        ...(signOut ? { signOut: '1' } : {}),
    });
}

function setMenu(): void {
    Menu.setApplicationMenu(
        buildMenu({
            onSignOut: account ? () => void signOut() : undefined,
            onLocalFolders: account ? () => localFiles?.openSettings() : undefined,
        }),
    );
}

/** Whether an IPC call comes from the workspace's own top-level page, in the window now. */
function isWorkspaceFrame(event: IpcMainInvokeEvent): boolean {
    const workspace = windowWorkspace;
    const frame = event.senderFrame;
    return !!workspace && !!frame && frame.parent === null && isWorkspaceUrl(workspace, frame.url);
}

/**
 * The preload only exposes this to the workspace; checked again here in case a page gets around it.
 * The workspace is the one in the window now, which changes when the user signs in or out.
 */
function handleOpenExternal(): void {
    ipcMain.handle(OPEN_EXTERNAL_CHANNEL, async (event, raw: unknown) => {
        const workspace = windowWorkspace;
        if (!workspace || !isWorkspaceFrame(event)) {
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

async function signIn(): Promise<void> {
    if (!cloud) return;
    pendingSignIn?.close();
    const gen = ++generation;
    const pkce = createPkce();
    const state = createState();
    const { baseDomain, url: cloudUrl } = cloud;

    const listener = await startLoopbackListener(
        (params) => readCallback(params, state, baseDomain),
        SIGN_IN_TIMEOUT_MS,
    );
    pendingSignIn = listener;
    showSignIn({ waiting: '1' });
    try {
        await shell.openExternal(
            authorizeUrl(cloudUrl, {
                redirectUri: listener.redirectUri,
                challenge: pkce.challenge,
                state,
                deviceName: hostname() || 'Omni desktop',
                platform: desktopPlatform(),
            }),
        );
    } catch {
        listener.close();
        showSignIn({ error: "Omni couldn't open your browser." });
        return;
    }

    const result = await listener.result;
    if (pendingSignIn === listener) pendingSignIn = null;
    if (gen !== generation) return;
    if (!result) return showSignIn({ error: 'Sign-in timed out. Try again.' });
    if (!result.ok) return showSignIn({ error: result.error });

    let signedIn: Account;
    try {
        const device = await exchangeCode(result.workspace.origin, result.code, pkce.verifier);
        signedIn = { ...result.workspace, ...device };
        await saveAccount(signedIn);
    } catch (err) {
        if (gen !== generation) return;
        return showSignIn({
            error: err instanceof SecureStorageError ? err.message : 'Sign-in failed. Try again.',
        });
    }
    if (gen !== generation) return;
    account = signedIn;
    setMenu();
    focusMainWindow();
    await connect(signedIn);
}

/** Checks the workspace with Omni Cloud, waits while it wakes, then opens it. */
async function connect(current: Account): Promise<void> {
    if (!cloud) return;
    const gen = ++generation;
    let shown = '';
    const show = (key: string, query: Parameters<typeof showStatus>[0]) => {
        if (shown === key) return;
        shown = key;
        showStatus(query);
    };

    show('connecting', { title: `Opening ${current.slug}`, spinner: true });
    for (;;) {
        let state;
        try {
            state = await workspaceState(cloud.url, current.slug);
        } catch {
            if (gen !== generation) return;
            const offline = !net.isOnline();
            return show('error', {
                title: offline ? "You're offline" : "Can't reach Omni Cloud",
                message: offline
                    ? 'Omni needs an internet connection. Check your connection and try again.'
                    : 'Omni Cloud may be down. Try again in a few minutes.',
                retry: true,
            });
        }
        if (gen !== generation) return;
        if (state.state === 'ready') break;
        if (state.state === 'unavailable') {
            return show('unavailable', {
                title: 'Workspace unavailable',
                message: `${current.slug} isn't available. If you think this is a mistake, contact Omni support.`,
                retry: true,
                signOut: true,
            });
        }
        show('waking', {
            title: 'Waking your workspace',
            message: `${current.slug} went to sleep while nobody was using it. It's starting again, and this window updates on its own.`,
            spinner: true,
        });
        await sleep(WAKE_POLL_MS);
        if (gen !== generation) return;
    }
    await openWorkspace(current, gen, '/');
}

/** Gets a session with the device token, puts it in the window's cookies and loads path in the workspace. */
async function openWorkspace(current: Account, gen: number, path: string): Promise<void> {
    let issued;
    try {
        issued = await requestSession(current.origin, current.deviceToken);
    } catch (err) {
        if (gen !== generation) return;
        if (err instanceof DeviceRevokedError)
            return signedOut({ error: 'This device was signed out. Sign in again.' });
        return showStatus({
            title: "Can't reach your workspace",
            message: `Omni couldn't connect to ${new URL(current.origin).host}.`,
            retry: true,
            signOut: true,
        });
    }
    if (gen !== generation) return;
    await session.defaultSession.cookies.set({
        url: `${current.origin}/`,
        name: issued.cookieName,
        value: issued.token,
        path: '/',
        httpOnly: true,
        secure: current.origin.startsWith('https:'),
        sameSite: 'lax',
        expirationDate: Math.floor(issued.expiresAt.getTime() / 1000),
    });
    // The address was checked against the Cloud domain when this device signed in.
    const workspace: Workspace = { url: new URL(current.origin), origin: current.origin };
    void windowFor(workspace).loadURL(new URL(path, workspace.origin).toString());
    connectLocalFiles(current);
}

/** Opens the device channel for local folders. The workspace was just seen awake. */
function connectLocalFiles(current: Account): void {
    const cloudUrl = cloud?.url;
    if (!localFiles || !cloudUrl) return;
    localFiles.connect({
        origin: current.origin,
        deviceToken: current.deviceToken,
        isAsleep: () => workspaceAsleep(cloudUrl, current.slug),
        onRevoked: () => {
            if (account === current) signedOut({ error: 'This device was signed out. Sign in again.' });
        },
    });
}

function signedOut(query: Record<string, string> = {}): void {
    localFiles?.disconnect();
    clearAccount();
    account = null;
    setMenu();
    showSignIn(query);
}

async function signOut(): Promise<void> {
    if (!account) return;
    const current = account;
    ++generation;
    localFiles?.disconnect();
    let revoked = true;
    try {
        await revokeDevice(current.origin, current.deviceToken);
    } catch {
        revoked = false;
    }
    await session.defaultSession.clearStorageData({ origin: current.origin });
    signedOut(
        revoked
            ? {}
            : {
                  error: "You're signed out here, but Omni couldn't reach your workspace. Remove this device in Settings → Desktop devices.",
              },
    );
}

function handleShellAction(action: string): void {
    if (action === 'sign-in') void signIn();
    else if (action === 'sign-out') void signOut();
    else if (action === 'retry') {
        if (account) void connect(account);
        else showSignIn();
    }
}

async function start(): Promise<void> {
    let workspace: Workspace | null = null;
    let configError: string | null = null;
    try {
        workspace = loadWorkspace();
    } catch (err) {
        if (!(err instanceof WorkspaceConfigError) && !(err instanceof SyntaxError)) throw err;
        configError = err.message;
    }
    if (!workspace && !configError) {
        try {
            cloud = cloudConfig();
        } catch (err) {
            configError = (err as Error).message;
        }
    }

    session.defaultSession.on('will-download', (_event, item) => {
        item.setSaveDialogOptions({
            defaultPath: join(app.getPath('downloads'), item.getFilename()),
        });
    });

    const pagesUrl = pathToFileURL(PAGES_DIR).href + '/';
    ipcMain.on('omni-shell', (event, action: unknown) => {
        if (!event.senderFrame?.url.startsWith(pagesUrl) || typeof action !== 'string') return;
        handleShellAction(action);
    });
    handleOpenExternal();
    localFiles = new LocalFiles(isWorkspaceFrame);

    const openMainWindow = () => {
        if (workspace) {
            // A workspace address set by hand: no sign-in, the workspace's own login applies.
            void windowFor(workspace).loadURL(workspace.url.toString());
        } else if (configError) {
            showPage(windowFor(null), 'setup.html', {
                settingsPath: settingsPath(),
                error: configError,
            });
        } else if (account) {
            void connect(account);
        } else {
            showSignIn();
        }
    };

    account = cloud ? await loadAccount() : null;
    setMenu();
    restrictPermissions(session.defaultSession, workspace);
    openMainWindow();
    startUpdater(setMenu);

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

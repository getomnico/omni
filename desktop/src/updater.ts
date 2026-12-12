import { app, BrowserWindow, dialog, net, shell } from 'electron';
import { autoUpdater } from 'electron-updater';

const RELEASES_API = 'https://api.github.com/repos/getomnico/omni/releases?per_page=30';
const TAG_PREFIX = 'desktop-v';
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;

interface GithubRelease {
    tag_name: string;
    html_url: string;
    draft: boolean;
    prerelease: boolean;
}

export type UpdateState =
    | { kind: 'none' }
    | { kind: 'ready'; version: string }
    | { kind: 'manual'; version: string; url: string };

type Listener = (state: UpdateState) => void;

let state: UpdateState = { kind: 'none' };
let listener: Listener = () => {};

export function getUpdateState(): UpdateState {
    return state;
}

function setState(next: UpdateState): void {
    state = next;
    listener(next);
}

function parseVersion(raw: string): number[] | null {
    const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(raw);
    return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : null;
}

function isNewer(candidate: string, current: string): boolean {
    const a = parseVersion(candidate);
    const b = parseVersion(current);
    if (!a || !b) return false;
    for (let i = 0; i < 3; i++) {
        if (a[i] !== b[i]) return a[i] > b[i];
    }
    return false;
}

function isGithubRelease(value: unknown): value is GithubRelease {
    if (typeof value !== 'object' || value === null) return false;
    const r = value as Record<string, unknown>;
    return (
        typeof r.tag_name === 'string' &&
        typeof r.html_url === 'string' &&
        typeof r.draft === 'boolean' &&
        typeof r.prerelease === 'boolean'
    );
}

/** The newest published desktop release. The repo also carries server releases, so match on the tag prefix. */
async function latestDesktopRelease(): Promise<{ version: string; tag: string; url: string } | null> {
    const response = await net.fetch(RELEASES_API, { headers: { Accept: 'application/vnd.github+json' } });
    if (!response.ok) throw new Error(`GitHub releases request failed with ${response.status}`);
    const body: unknown = await response.json();
    if (!Array.isArray(body)) throw new Error('GitHub releases response was not a list');

    let best: { version: string; tag: string; url: string } | null = null;
    for (const item of body) {
        if (!isGithubRelease(item) || item.draft || item.prerelease) continue;
        if (!item.tag_name.startsWith(TAG_PREFIX)) continue;
        const version = item.tag_name.slice(TAG_PREFIX.length);
        if (!parseVersion(version)) continue;
        if (!best || isNewer(version, best.version)) {
            best = { version, tag: item.tag_name, url: item.html_url };
        }
    }
    return best;
}

/**
 * Testing hook: point the updater at another feed, such as a local server.
 * Plain http is only accepted for loopback hosts.
 */
function feedOverride(): string | null {
    const raw = process.env.OMNI_UPDATE_FEED_URL;
    if (!raw) return null;
    const url = new URL(raw);
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) {
        throw new Error('OMNI_UPDATE_FEED_URL must use https, or http on localhost');
    }
    return url.toString();
}

/** AppImage updates itself. A deb has no updater, so it only learns that a newer release exists. */
function canSelfUpdate(): boolean {
    return process.platform !== 'linux' || Boolean(process.env.APPIMAGE);
}

async function promptRestart(version: string): Promise<void> {
    const parent = BrowserWindow.getFocusedWindow() ?? BrowserWindow.getAllWindows()[0];
    const options = {
        type: 'info' as const,
        message: `Omni ${version} is ready`,
        detail: 'Restart to finish updating. Nothing is lost, and you can also update the next time you quit.',
        buttons: ['Restart to update', 'Later'],
        defaultId: 0,
        cancelId: 1,
    };
    const { response } = parent
        ? await dialog.showMessageBox(parent, options)
        : await dialog.showMessageBox(options);
    if (response === 0) restartToUpdate();
}

export function restartToUpdate(): void {
    autoUpdater.quitAndInstall();
}

export function openReleasePage(): void {
    if (state.kind === 'manual') void shell.openExternal(state.url);
}

async function checkOnce(): Promise<void> {
    if (state.kind === 'ready') return;
    try {
        if (canSelfUpdate()) {
            await autoUpdater.checkForUpdates();
            return;
        }
        const latest = await latestDesktopRelease();
        if (latest && isNewer(latest.version, app.getVersion())) {
            setState({ kind: 'manual', version: latest.version, url: latest.url });
        }
    } catch (err) {
        console.error('Update check failed:', err);
    }
}

/** Checks on launch and every 6 hours. Downloads in the background and never restarts on its own. */
export function startUpdater(onChange: Listener): void {
    listener = onChange;
    const override = feedOverride();
    if (!app.isPackaged && !override) return;

    if (canSelfUpdate()) {
        autoUpdater.autoDownload = true;
        autoUpdater.autoInstallOnAppQuit = true;
        autoUpdater.allowPrerelease = false;
        autoUpdater.on('update-downloaded', (info) => {
            setState({ kind: 'ready', version: info.version });
            void promptRestart(info.version);
        });
        autoUpdater.on('error', (err) => console.error('Updater error:', err));
        autoUpdater.on('update-available', (info) => console.log(`Update ${info.version} found, downloading`));
        autoUpdater.on('update-not-available', () => console.log('No update available'));
    }

    // Resolved before each check so a new desktop release is picked up without relaunching.
    const run = async (): Promise<void> => {
        if (canSelfUpdate()) {
            try {
                const feed = override ?? (await latestDesktopFeed());
                if (feed) autoUpdater.setFeedURL({ provider: 'generic', url: feed });
                else return;
            } catch (err) {
                console.error('Update check failed:', err);
                return;
            }
        }
        await checkOnce();
    };

    void run();
    setInterval(() => void run(), CHECK_INTERVAL_MS).unref();
}

async function latestDesktopFeed(): Promise<string | null> {
    const latest = await latestDesktopRelease();
    if (!latest) return null;
    return `https://github.com/getomnico/omni/releases/download/${latest.tag}`;
}

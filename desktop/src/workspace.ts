import { app } from 'electron';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);

export interface Workspace {
    url: URL;
    origin: string;
}

interface SettingsFile {
    workspaceUrl?: string;
}

export class WorkspaceConfigError extends Error {}

export function settingsPath(): string {
    return join(app.getPath('userData'), 'settings.json');
}

function readSettingsFile(): SettingsFile | null {
    let raw: string;
    try {
        raw = readFileSync(settingsPath(), 'utf8');
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ENOENT') return null;
        throw err;
    }
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        throw new WorkspaceConfigError(`${settingsPath()} must contain a JSON object`);
    }
    const workspaceUrl = (parsed as Record<string, unknown>).workspaceUrl;
    if (workspaceUrl !== undefined && typeof workspaceUrl !== 'string') {
        throw new WorkspaceConfigError(`workspaceUrl in ${settingsPath()} must be a string`);
    }
    return { workspaceUrl };
}

export function isLoopbackHost(hostname: string): boolean {
    return LOOPBACK_HOSTS.has(hostname);
}

export function parseWorkspaceUrl(raw: string): Workspace {
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        throw new WorkspaceConfigError(`Not a valid URL: ${raw}`);
    }
    const allowed =
        url.protocol === 'https:' || (url.protocol === 'http:' && isLoopbackHost(url.hostname));
    if (!allowed) {
        throw new WorkspaceConfigError(
            `Workspace address must use https (http is only allowed for localhost): ${raw}`,
        );
    }
    return { url, origin: url.origin };
}

/** The env var wins over the settings file so a developer can point one run elsewhere. */
export function loadWorkspace(): Workspace | null {
    const fromEnv = process.env.OMNI_WORKSPACE_URL;
    if (fromEnv) return parseWorkspaceUrl(fromEnv);
    const settings = readSettingsFile();
    if (settings?.workspaceUrl) return parseWorkspaceUrl(settings.workspaceUrl);
    return null;
}

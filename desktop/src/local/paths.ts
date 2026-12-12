import { realpath as realpathCallback } from 'node:fs';
import path from 'node:path';

/** A folder the user shared from this device. path is absolute and was resolved when it was added. */
export interface Grant {
    rootId: string;
    path: string;
    label: string;
    readOnly: boolean;
    allowEnvFiles: boolean;
    /** Whether the assistant may ask to run commands here. Never on a read-only folder. */
    allowCommands: boolean;
    /** Command prefixes the user chose to always allow here, such as "npm test". */
    commandPrefixes: string[];
}

/** A refusal or failure the model should see. The message is shown as the tool's error. */
export class ToolError extends Error {}

type PathApi = typeof path.posix;

/** The OS's own realpath, which also gives the real letter case on macOS and Windows. */
export function realpathNative(p: string): Promise<string> {
    return new Promise((resolve, reject) =>
        realpathCallback.native(p, (err, resolved) => (err ? reject(err) : resolve(resolved))),
    );
}

// Compared in lower case, since macOS and Windows file names usually ignore case.
const DENIED_NAMES = new Set([
    '.ssh',
    '.aws',
    '.gnupg',
    '.kube',
    '.azure',
    '.docker',
    '.password-store',
    '.netrc',
    '.git-credentials',
    '.pgpass',
    'keychains',
    '.mozilla',
    'bravesoftware',
    'chromium',
]);

// Folders that are only sensitive in context, such as Chrome's profile folder.
const DENIED_SEQUENCES: string[][] = [
    ['.config', 'gcloud'],
    ['google', 'chrome'],
    ['google', 'chrome beta'],
    ['google', 'chrome canary'],
    ['microsoft', 'edge'],
    ['firefox', 'profiles'],
    ['mozilla', 'firefox'],
    ['library', 'safari'],
    ['library', 'cookies'],
];

const ENV_FILE = /^\.env/i;

/**
 * Why a path is refused, or null when it isn't. segments are the path's parts from the root down;
 * for grants, the whole absolute path.
 */
export function deniedReason(segments: string[], allowEnvFiles: boolean): string | null {
    const lower = segments.map((s) => s.toLowerCase());
    for (const name of lower) {
        if (DENIED_NAMES.has(name)) return `${name} is never shared`;
    }
    for (const seq of DENIED_SEQUENCES) {
        for (let i = 0; i + seq.length <= lower.length; i++) {
            if (seq.every((part, j) => lower[i + j] === part)) {
                return `${seq.join('/')} is never shared`;
            }
        }
    }
    const last = segments[segments.length - 1];
    if (!allowEnvFiles && last !== undefined && ENV_FILE.test(last)) {
        return `${last} files are only shared if you turn that on for this folder`;
    }
    return null;
}

/**
 * Splits a path the model sent into parts below the root. "/" and "\" both separate parts, so
 * Windows-style paths work everywhere. Absolute paths and paths that climb above the root are refused.
 */
export function splitRelative(raw: string): string[] {
    if (raw.includes('\0')) throw new ToolError('Path contains a null byte');
    if (
        raw.startsWith('/') ||
        raw.startsWith('\\') ||
        /^[A-Za-z]:/.test(raw) ||
        path.posix.isAbsolute(raw) ||
        path.win32.isAbsolute(raw)
    ) {
        throw new ToolError('Use a path relative to the shared folder, not an absolute path');
    }
    const parts: string[] = [];
    for (const part of raw.split(/[\\/]+/)) {
        if (part === '' || part === '.') continue;
        if (part === '..') {
            if (parts.length === 0) throw new ToolError('Path is outside the shared folder');
            parts.pop();
            continue;
        }
        parts.push(part);
    }
    return parts;
}

/** Whether target is root or below it. Both must already be resolved. */
export function isInside(root: string, target: string, api: PathApi = path): boolean {
    const rel = api.relative(root, target);
    return rel === '' || (!rel.startsWith('..') && !api.isAbsolute(rel));
}

/** The parts of target below root, for the deny list and for display. */
export function partsBelow(root: string, target: string, api: PathApi = path): string[] {
    const rel = api.relative(root, target);
    return rel === '' ? [] : rel.split(api.sep);
}

function isNotFound(err: unknown): boolean {
    const code = (err as NodeJS.ErrnoException).code;
    return code === 'ENOENT' || code === 'ENOTDIR';
}

export async function realRoot(grant: Grant): Promise<string> {
    try {
        return await realpathNative(grant.path);
    } catch (err) {
        if (isNotFound(err)) throw new ToolError(`The folder ${grant.label} isn't on this computer anymore`);
        throw err;
    }
}

export interface Resolved {
    /** The real path on disk, after following symlinks. */
    abs: string;
    /** The resolved root. */
    root: string;
    /** The path below the root, with "/" separators, as the model should see it. */
    display: string;
}

function display(parts: string[]): string {
    return parts.length === 0 ? '.' : parts.join('/');
}

function checkDenied(parts: string[], grant: Grant, shown: string): void {
    const reason = deniedReason(parts, grant.allowEnvFiles);
    if (reason !== null) throw new ToolError(`Refused ${shown}: ${reason}`);
}

/** Resolves an existing path, following symlinks, and refuses anything that ends up outside the root. */
export async function resolveExisting(grant: Grant, raw: string): Promise<Resolved> {
    const root = await realRoot(grant);
    const parts = splitRelative(raw);
    const shown = display(parts);
    checkDenied(parts, grant, shown);
    let abs: string;
    try {
        abs = await realpathNative(path.join(root, ...parts));
    } catch (err) {
        if (isNotFound(err)) throw new ToolError(`${shown} doesn't exist`);
        throw err;
    }
    if (!isInside(root, abs)) throw new ToolError(`${shown} links to somewhere outside the shared folder`);
    checkDenied(partsBelow(root, abs), grant, shown);
    return { abs, root, display: shown };
}

/**
 * Resolves a path that may not exist yet, for writing. The nearest existing ancestor is resolved
 * and must be inside the root; the missing parts are added below it.
 */
export async function resolveForWrite(grant: Grant, raw: string): Promise<Resolved & { exists: boolean }> {
    const root = await realRoot(grant);
    const parts = splitRelative(raw);
    const shown = display(parts);
    if (parts.length === 0) throw new ToolError('Give a file path, not the folder itself');
    checkDenied(parts, grant, shown);
    for (let i = parts.length; i >= 0; i--) {
        let real: string;
        try {
            real = await realpathNative(path.join(root, ...parts.slice(0, i)));
        } catch (err) {
            if (isNotFound(err)) continue;
            throw err;
        }
        if (!isInside(root, real)) throw new ToolError(`${shown} links to somewhere outside the shared folder`);
        const abs = path.join(real, ...parts.slice(i));
        checkDenied(partsBelow(root, abs), grant, shown);
        return { abs, root, display: shown, exists: i === parts.length };
    }
    throw new ToolError(`The folder ${grant.label} isn't on this computer anymore`);
}

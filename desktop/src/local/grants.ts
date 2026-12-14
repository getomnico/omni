import { randomUUID } from 'node:crypto';
import { readFileSync, realpathSync, renameSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { isValidPrefix } from './command-policy.ts';
import { deniedReason, type Grant } from './paths.ts';
import type { RootAnnouncement } from './protocol.ts';

export const MAX_GRANTS = 50;
export const MAX_COMMAND_PREFIXES = 100;
const MAX_LABEL_CHARS = 200;

interface StoredFile {
    noticeShown: boolean;
    folders: Grant[];
}

export class GrantError extends Error {}

function parseGrant(raw: unknown): Grant | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const { rootId, path: p, label, readOnly, allowEnvFiles, allowCommands, commandPrefixes } = raw as Record<
        string,
        unknown
    >;
    if (
        typeof rootId !== 'string' ||
        typeof p !== 'string' ||
        typeof label !== 'string' ||
        typeof readOnly !== 'boolean' ||
        typeof allowEnvFiles !== 'boolean'
    ) {
        return null;
    }
    // Folders shared before commands existed have neither field; commands stay off for them.
    return {
        rootId,
        path: p,
        label,
        readOnly,
        allowEnvFiles,
        allowCommands: allowCommands === true && !readOnly,
        commandPrefixes: Array.isArray(commandPrefixes)
            ? commandPrefixes.filter((x): x is string => typeof x === 'string' && isValidPrefix(x))
            : [],
    };
}

function load(file: string): StoredFile {
    let raw: string;
    try {
        raw = readFileSync(file, 'utf8');
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ENOENT') return { noticeShown: false, folders: [] };
        throw err;
    }
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const folders = Array.isArray(parsed.folders) ? parsed.folders.map(parseGrant) : [];
    return {
        noticeShown: parsed.noticeShown === true,
        // A grant that doesn't parse is dropped rather than guessed at.
        folders: folders.filter((g): g is Grant => g !== null),
    };
}

export function announce(g: Grant): RootAnnouncement {
    return {
        root_id: g.rootId,
        label: g.label,
        read_only: g.readOnly,
        allow_commands: g.allowCommands,
        command_prefixes: g.allowCommands ? [...g.commandPrefixes] : [],
    };
}

function copy(grant: Grant): Grant {
    return { ...grant, commandPrefixes: [...grant.commandPrefixes] };
}

/** Whether a resolved path is the top of a drive, such as "/" or "C:\". */
function isFilesystemRoot(abs: string): boolean {
    return path.dirname(abs) === abs;
}

/** The folders the user shared, kept in a file in the app's data folder. Absolute paths never leave the device. */
export class GrantStore {
    private state: StoredFile;
    private readonly listeners = new Set<() => void>();

    private readonly file: string;

    constructor(file: string) {
        this.file = file;
        this.state = load(file);
    }

    list(): Grant[] {
        return this.state.folders.map(copy);
    }

    get(rootId: string): Grant | null {
        const found = this.state.folders.find((g) => g.rootId === rootId);
        return found ? copy(found) : null;
    }

    get noticeShown(): boolean {
        return this.state.noticeShown;
    }

    markNoticeShown(): void {
        this.state.noticeShown = true;
        this.save();
    }

    /** What the workspace is told: ids, labels and whether edits are allowed. */
    announcement(): RootAnnouncement[] {
        return this.state.folders.map(announce);
    }

    /** Shares a folder. Sharing one that's already shared returns the existing grant. */
    add(chosen: string): Grant {
        let abs: string;
        try {
            abs = realpathSync.native(chosen);
        } catch {
            throw new GrantError("That folder couldn't be opened.");
        }
        if (!statSync(abs).isDirectory()) throw new GrantError('Choose a folder, not a file.');
        if (isFilesystemRoot(abs)) throw new GrantError("A whole drive can't be shared. Choose a folder on it.");
        const parts = abs.split(path.sep).filter(Boolean);
        const reason = deniedReason(parts, true);
        if (reason !== null) throw new GrantError(`That folder can't be shared: ${reason}.`);
        const existing = this.state.folders.find((g) => g.path === abs);
        if (existing) return copy(existing);
        if (this.state.folders.length >= MAX_GRANTS)
            throw new GrantError(`You can share up to ${MAX_GRANTS} folders. Remove one first.`);

        const grant: Grant = {
            rootId: randomUUID(),
            path: abs,
            label: this.uniqueLabel(path.basename(abs) || abs),
            readOnly: false,
            allowEnvFiles: false,
            allowCommands: false,
            commandPrefixes: [],
        };
        this.state.folders.push(grant);
        this.changed();
        return copy(grant);
    }

    remove(rootId: string): void {
        const before = this.state.folders.length;
        this.state.folders = this.state.folders.filter((g) => g.rootId !== rootId);
        if (this.state.folders.length !== before) this.changed();
    }

    update(rootId: string, change: { readOnly?: boolean; allowEnvFiles?: boolean; allowCommands?: boolean }): void {
        const grant = this.find(rootId);
        if (change.readOnly !== undefined) grant.readOnly = change.readOnly;
        if (change.allowEnvFiles !== undefined) grant.allowEnvFiles = change.allowEnvFiles;
        if (change.allowCommands !== undefined) grant.allowCommands = change.allowCommands;
        // Commands can change any file, so a read-only folder never runs them.
        if (grant.readOnly) grant.allowCommands = false;
        this.changed();
    }

    addCommandPrefix(rootId: string, prefix: string): void {
        const grant = this.find(rootId);
        if (!isValidPrefix(prefix)) throw new GrantError(`"${prefix}" can't be always allowed.`);
        if (grant.commandPrefixes.includes(prefix)) return;
        if (grant.commandPrefixes.length >= MAX_COMMAND_PREFIXES)
            throw new GrantError(`A folder can have up to ${MAX_COMMAND_PREFIXES} always-allowed commands.`);
        grant.commandPrefixes.push(prefix);
        this.changed();
    }

    removeCommandPrefix(rootId: string, prefix: string): void {
        const grant = this.find(rootId);
        const before = grant.commandPrefixes.length;
        grant.commandPrefixes = grant.commandPrefixes.filter((p) => p !== prefix);
        if (grant.commandPrefixes.length !== before) this.changed();
    }

    private find(rootId: string): Grant {
        const grant = this.state.folders.find((g) => g.rootId === rootId);
        if (!grant) throw new GrantError('That folder is no longer shared.');
        return grant;
    }

    onChange(listener: () => void): () => void {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
    }

    private uniqueLabel(base: string): string {
        const short = base.slice(0, MAX_LABEL_CHARS - 5);
        const taken = new Set(this.state.folders.map((g) => g.label));
        if (!taken.has(short)) return short;
        for (let n = 2; ; n++) {
            const label = `${short} (${n})`;
            if (!taken.has(label)) return label;
        }
    }

    private changed(): void {
        this.save();
        for (const listener of this.listeners) listener();
    }

    private save(): void {
        const tmp = `${this.file}.tmp`;
        writeFileSync(tmp, JSON.stringify(this.state, null, 2), { mode: 0o600 });
        renameSync(tmp, this.file);
    }
}

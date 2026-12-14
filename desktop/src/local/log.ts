import { readFileSync, renameSync, writeFileSync } from 'node:fs';
import { type ToolName, TOOL_NAMES } from './protocol.ts';

export const MAX_LOG_ENTRIES = 500;
const SAVE_DELAY_MS = 2000;

export interface ToolLogEntry {
    /** ISO time the call finished. */
    time: string;
    tool: ToolName;
    folder: string;
    /** The path, or for a command the command line. */
    path: string;
    ok: boolean;
    /** Bytes of content or error sent back. */
    resultBytes: number;
    /** For a command, how it was allowed and how it ended. */
    note: string | null;
}

function parseEntry(raw: unknown): ToolLogEntry | null {
    if (typeof raw !== 'object' || raw === null) return null;
    const { time, tool, folder, path, ok, resultBytes, note } = raw as Record<string, unknown>;
    if (
        typeof time !== 'string' ||
        typeof tool !== 'string' ||
        !(TOOL_NAMES as readonly string[]).includes(tool) ||
        typeof folder !== 'string' ||
        typeof path !== 'string' ||
        typeof ok !== 'boolean' ||
        typeof resultBytes !== 'number'
    ) {
        return null;
    }
    return { time, tool: tool as ToolName, folder, path, ok, resultBytes, note: typeof note === 'string' ? note : null };
}

/** The last 500 local tool calls, kept on the device so the user can see what the workspace asked for. */
export class ToolLog {
    private entries: ToolLogEntry[];
    private saveTimer: NodeJS.Timeout | null = null;
    private readonly listeners = new Set<() => void>();

    private readonly file: string;

    constructor(file: string) {
        this.file = file;
        this.entries = ToolLog.load(file);
    }

    private static load(file: string): ToolLogEntry[] {
        try {
            const parsed: unknown = JSON.parse(readFileSync(file, 'utf8'));
            if (!Array.isArray(parsed)) return [];
            return parsed
                .map(parseEntry)
                .filter((e): e is ToolLogEntry => e !== null)
                .slice(-MAX_LOG_ENTRIES);
        } catch {
            return [];
        }
    }

    add(entry: ToolLogEntry): void {
        this.entries.push(entry);
        if (this.entries.length > MAX_LOG_ENTRIES) this.entries.splice(0, this.entries.length - MAX_LOG_ENTRIES);
        this.scheduleSave();
        for (const listener of this.listeners) listener();
    }

    /** Newest first. */
    list(): ToolLogEntry[] {
        return [...this.entries].reverse();
    }

    onChange(listener: () => void): () => void {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
    }

    flush(): void {
        if (this.saveTimer) clearTimeout(this.saveTimer);
        this.saveTimer = null;
        const tmp = `${this.file}.tmp`;
        writeFileSync(tmp, JSON.stringify(this.entries), { mode: 0o600 });
        renameSync(tmp, this.file);
    }

    private scheduleSave(): void {
        if (this.saveTimer) return;
        this.saveTimer = setTimeout(() => this.flush(), SAVE_DELAY_MS);
        this.saveTimer.unref();
    }
}

import { DEFAULT_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS } from './command-runner.ts';

/** The device channel's wire format, shared with the workspace's /api/desktop/channel endpoints. */

export const TOOL_NAMES = [
    'local_list_dir',
    'local_glob',
    'local_grep',
    'local_read_file',
    'local_edit_file',
    'local_write_file',
    'local_run_command',
] as const;

export type ToolName = (typeof TOOL_NAMES)[number];

export const WRITE_TOOLS: ReadonlySet<ToolName> = new Set(['local_edit_file', 'local_write_file']);

export interface ListDirInput {
    path: string;
}
export interface GlobInput {
    pattern: string;
    path: string;
}
export interface GrepInput {
    pattern: string;
    path: string;
    glob: string | null;
    caseInsensitive: boolean;
}
export interface ReadFileInput {
    path: string;
    offset: number;
    limit: number;
}
export interface EditFileInput {
    path: string;
    oldText: string;
    newText: string;
}
export interface WriteFileInput {
    path: string;
    content: string;
}
export interface RunCommandInput {
    command: string;
    timeoutSeconds: number;
}

export type ToolCall =
    | { tool: 'local_list_dir'; input: ListDirInput }
    | { tool: 'local_glob'; input: GlobInput }
    | { tool: 'local_grep'; input: GrepInput }
    | { tool: 'local_read_file'; input: ReadFileInput }
    | { tool: 'local_edit_file'; input: EditFileInput }
    | { tool: 'local_write_file'; input: WriteFileInput }
    | { tool: 'local_run_command'; input: RunCommandInput };

export type FileToolCall = Exclude<ToolCall, { tool: 'local_run_command' }>;

export type ToolRequest = ToolCall & {
    id: string;
    chatId: string;
    rootId: string;
    approvalId: string | null;
};

/**
 * How the app decided about a command. The app asks the user itself, so the workspace only
 * records the answer; it can't approve a command for the app.
 */
export interface CommandDecision {
    decision: 'approved' | 'declined' | 'allowed_by_prefix';
    /** The stored prefix that let the command run without asking. */
    prefix: string | null;
    decided_at: string;
    /** Null when the command didn't run, or was stopped or timed out. */
    exit_code: number | null;
}

export interface ToolResult {
    id: string;
    ok: boolean;
    content: string | null;
    error: string | null;
    /** Set for commands the app decided about; null for file tools and refused commands. */
    command: CommandDecision | null;
}

export type FileToolRequest = ToolRequest & FileToolCall;
export type CommandToolRequest = ToolRequest & { tool: 'local_run_command' };

export interface RootAnnouncement {
    root_id: string;
    label: string;
    read_only: boolean;
    allow_commands: boolean;
}

export const DEFAULT_READ_LIMIT = 2000;
export const MAX_COMMAND_CHARS = 8000;

/** A request the app can't make sense of. Its id, when there is one, still gets an error result. */
export class BadRequestError extends Error {
    readonly id: string | null;

    constructor(message: string, id: string | null) {
        super(message);
        this.id = id;
    }
}

type Fields = Record<string, unknown>;

function asObject(raw: unknown, what: string, id: string | null): Fields {
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw))
        throw new BadRequestError(`${what} must be an object`, id);
    return raw as Fields;
}

class Reader {
    private readonly fields: Fields;
    private readonly id: string | null;

    constructor(fields: Fields, id: string | null) {
        this.fields = fields;
        this.id = id;
    }

    string(name: string): string {
        const value = this.fields[name];
        if (typeof value !== 'string') throw new BadRequestError(`${name} must be a string`, this.id);
        return value;
    }

    optionalString(name: string): string | null {
        const value = this.fields[name];
        if (value === undefined || value === null) return null;
        if (typeof value !== 'string') throw new BadRequestError(`${name} must be a string`, this.id);
        return value;
    }

    path(name = 'path'): string {
        return this.optionalString(name) ?? '.';
    }

    boolean(name: string, fallback: boolean): boolean {
        const value = this.fields[name];
        if (value === undefined || value === null) return fallback;
        if (typeof value !== 'boolean') throw new BadRequestError(`${name} must be true or false`, this.id);
        return value;
    }

    intInRange(name: string, fallback: number, min: number, max: number): number {
        const value = this.fields[name];
        if (value === undefined || value === null) return fallback;
        if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max)
            throw new BadRequestError(`${name} must be a whole number from ${min} to ${max}`, this.id);
        return value;
    }

    positiveInt(name: string, fallback: number): number {
        const value = this.fields[name];
        if (value === undefined || value === null) return fallback;
        if (typeof value !== 'number' || !Number.isInteger(value) || value < 1)
            throw new BadRequestError(`${name} must be a whole number of at least 1`, this.id);
        return value;
    }
}

function parseCall(tool: string, input: Fields, id: string): ToolCall {
    const r = new Reader(input, id);
    switch (tool) {
        case 'local_list_dir':
            return { tool, input: { path: r.path() } };
        case 'local_glob':
            return { tool, input: { pattern: r.string('pattern'), path: r.path() } };
        case 'local_grep':
            return {
                tool,
                input: {
                    pattern: r.string('pattern'),
                    path: r.path(),
                    glob: r.optionalString('glob'),
                    caseInsensitive: r.boolean('case_insensitive', false),
                },
            };
        case 'local_read_file':
            return {
                tool,
                input: {
                    path: r.string('path'),
                    offset: r.positiveInt('offset', 1),
                    limit: r.positiveInt('limit', DEFAULT_READ_LIMIT),
                },
            };
        case 'local_edit_file':
            return {
                tool,
                input: {
                    path: r.string('path'),
                    oldText: r.string('old_text'),
                    newText: r.string('new_text'),
                },
            };
        case 'local_write_file':
            return { tool, input: { path: r.string('path'), content: r.string('content') } };
        case 'local_run_command': {
            const command = r.string('command');
            if (command.trim().length === 0) throw new BadRequestError('command is empty', id);
            if (command.length > MAX_COMMAND_CHARS)
                throw new BadRequestError(`command is over ${MAX_COMMAND_CHARS} characters`, id);
            return {
                tool,
                input: {
                    command,
                    timeoutSeconds: r.intInRange('timeout_seconds', DEFAULT_TIMEOUT_SECONDS, 1, MAX_TIMEOUT_SECONDS),
                },
            };
        }
        default:
            throw new BadRequestError(`Unknown tool: ${tool}`, id);
    }
}

/** Parses the data of a tool_request event. */
export function parseToolRequest(raw: unknown): ToolRequest {
    const fields = asObject(raw, 'Request', null);
    const id = typeof fields.id === 'string' && fields.id.length > 0 ? fields.id : null;
    if (id === null) throw new BadRequestError('Request has no id', null);
    const r = new Reader(fields, id);
    const chatId = r.string('chat_id');
    const rootId = r.string('root_id');
    const tool = r.string('tool');
    const approvalId = r.optionalString('approval_id');
    const call = parseCall(tool, asObject(fields.input, 'input', id), id);
    return { ...call, id, chatId, rootId, approvalId: approvalId === '' ? null : approvalId };
}

/** Parses the data of a tool_cancel event: the workspace stopped waiting for a request. */
export function parseToolCancel(raw: unknown): string {
    const fields = asObject(raw, 'Cancel', null);
    if (typeof fields.id !== 'string' || fields.id.length === 0) throw new BadRequestError('Cancel has no id', null);
    return fields.id;
}

export const RESULT_CAP_BYTES = 256 * 1024;

/** Cuts content to the channel's cap on a UTF-8 character boundary, with a note saying so. */
export function capContent(content: string): string {
    const bytes = Buffer.from(content, 'utf8');
    if (bytes.length <= RESULT_CAP_BYTES) return content;
    const note = `\n\n[Result cut at 256 KB of ${bytes.length} bytes. Ask for less, for example with offset and limit.]`;
    const room = RESULT_CAP_BYTES - Buffer.byteLength(note, 'utf8');
    let end = room;
    // Step back to the start of a UTF-8 character.
    while (end > 0 && (bytes[end] & 0xc0) === 0x80) end--;
    return bytes.subarray(0, end).toString('utf8') + note;
}

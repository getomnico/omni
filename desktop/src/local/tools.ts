import { randomBytes } from 'node:crypto';
import { lstat, mkdir, open, readdir, readFile, rename, rm, stat } from 'node:fs/promises';
import path from 'node:path';
import picomatch from 'picomatch';
import { RE2JS } from 're2js';
import { deniedReason, type Grant, resolveExisting, resolveForWrite, ToolError } from './paths.ts';
import {
    capContent,
    type EditFileInput,
    type FileToolRequest,
    type GlobInput,
    type GrepInput,
    type ListDirInput,
    type ReadFileInput,
    type ToolResult,
    WRITE_TOOLS,
    type WriteFileInput,
} from './protocol.ts';
import { walkFiles, type WalkState } from './walk.ts';

export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const MAX_LIST_ENTRIES = 1000;
export const MAX_GLOB_RESULTS = 500;
export const MAX_GREP_MATCHES = 200;
/** How many files a glob or grep looks at before giving up, so a huge folder can't stall the app. */
export const MAX_WALKED_FILES = 50_000;
const MAX_LINE_CHARS = 2000;
const MAX_GREP_LINE_CHARS = 300;
const BINARY_SNIFF_BYTES = 8000;

/** Looks up a grant by id. Asked again before a write lands, so a folder removed meanwhile is caught. */
export type GrantLookup = (rootId: string) => Grant | null;

export function lookup(getGrant: GrantLookup, rootId: string): Grant {
    const grant = getGrant(rootId);
    if (grant === null) throw new ToolError('That folder is no longer shared from this device');
    return grant;
}

function isBinary(bytes: Buffer): boolean {
    return bytes.subarray(0, BINARY_SNIFF_BYTES).includes(0);
}

function formatSize(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function clip(line: string, max: number): string {
    return line.length > max ? `${line.slice(0, max)}… [line cut]` : line;
}

function joinRel(base: string, name: string): string {
    return base === '.' ? name : `${base}/${name}`;
}

async function listDir(grant: Grant, input: ListDirInput): Promise<string> {
    const { abs, display } = await resolveExisting(grant, input.path);
    if (!(await stat(abs)).isDirectory()) throw new ToolError(`${display} is a file, not a folder`);
    const entries = await readdir(abs, { withFileTypes: true });
    entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    const lines: string[] = [];
    let hidden = 0;
    for (const entry of entries) {
        const rel = joinRel(display, entry.name);
        if (deniedReason(rel.split('/'), grant.allowEnvFiles) !== null) {
            hidden++;
            continue;
        }
        if (lines.length >= MAX_LIST_ENTRIES) break;
        if (entry.isDirectory()) lines.push(`${entry.name}/`);
        else if (entry.isSymbolicLink()) lines.push(`${entry.name} (link)`);
        else if (entry.isFile()) {
            const size = (await lstat(path.join(abs, entry.name))).size;
            lines.push(`${entry.name}  ${formatSize(size)}`);
        }
    }
    const shown = lines.length;
    if (entries.length - hidden > shown) lines.push(`[Showing ${shown} of ${entries.length - hidden} entries.]`);
    if (hidden > 0) lines.push(`[${hidden} entries aren't shared and are left out.]`);
    if (lines.length === 0) return `${display} is empty.`;
    return lines.join('\n');
}

/** Patterns without a "/" match file names anywhere, like "*.ts". */
function globMatcher(pattern: string): (rel: string) => boolean {
    return picomatch(pattern, { dot: true, basename: !pattern.includes('/') });
}

async function startDir(grant: Grant, raw: string): Promise<{ abs: string; root: string; display: string }> {
    const resolved = await resolveExisting(grant, raw);
    if (!(await stat(resolved.abs)).isDirectory()) throw new ToolError(`${resolved.display} is a file, not a folder`);
    return resolved;
}

function walkNote(state: WalkState): string[] {
    return state.truncated
        ? [`[Stopped after looking at ${MAX_WALKED_FILES} files. Narrow the search with path.]`]
        : [];
}

async function glob(grant: Grant, input: GlobInput): Promise<string> {
    const { abs, root, display } = await startDir(grant, input.path);
    const matches = globMatcher(input.pattern);
    const state: WalkState = { truncated: false };
    const found: string[] = [];
    let more = false;
    for await (const file of walkFiles(grant, root, abs, { maxFiles: MAX_WALKED_FILES }, state)) {
        const below = display === '.' ? file.rel : file.rel.slice(display.length + 1);
        if (!matches(below)) continue;
        if (found.length >= MAX_GLOB_RESULTS) {
            more = true;
            break;
        }
        found.push(file.rel);
    }
    if (found.length === 0) return `No files match ${input.pattern}.${walkNote(state).join('')}`;
    const notes = more ? [`[First ${MAX_GLOB_RESULTS} matches. Use a narrower pattern or path.]`] : [];
    return [...found, ...notes, ...walkNote(state)].join('\n');
}

function compileGrep(input: GrepInput): RE2JS {
    try {
        return RE2JS.compile(input.pattern, input.caseInsensitive ? RE2JS.CASE_INSENSITIVE : 0);
    } catch (err) {
        throw new ToolError(`Invalid pattern: ${(err as Error).message}`);
    }
}

async function grep(grant: Grant, input: GrepInput): Promise<string> {
    const regex = compileGrep(input);
    const { abs, root, display } = await startDir(grant, input.path);
    const fileFilter = input.glob === null ? null : globMatcher(input.glob);
    const state: WalkState = { truncated: false };
    const out: string[] = [];
    let more = false;
    let skippedLarge = 0;
    walk: for await (const file of walkFiles(grant, root, abs, { maxFiles: MAX_WALKED_FILES }, state)) {
        const below = display === '.' ? file.rel : file.rel.slice(display.length + 1);
        if (fileFilter !== null && !fileFilter(below)) continue;
        let bytes: Buffer;
        try {
            if ((await stat(file.abs)).size > MAX_FILE_BYTES) {
                skippedLarge++;
                continue;
            }
            bytes = await readFile(file.abs);
        } catch {
            continue;
        }
        if (isBinary(bytes)) continue;
        const lines = bytes.toString('utf8').split(/\r?\n/);
        for (let i = 0; i < lines.length; i++) {
            if (!regex.matcher(lines[i]).find()) continue;
            if (out.length >= MAX_GREP_MATCHES) {
                more = true;
                break walk;
            }
            out.push(`${file.rel}:${i + 1}: ${clip(lines[i], MAX_GREP_LINE_CHARS)}`);
        }
    }
    const notes: string[] = [];
    if (more) notes.push(`[First ${MAX_GREP_MATCHES} matching lines. Narrow the search with path or glob.]`);
    if (skippedLarge > 0) notes.push(`[Skipped ${skippedLarge} files over 10 MB.]`);
    notes.push(...walkNote(state));
    if (out.length === 0) return ['No matches.', ...notes].join('\n');
    return [...out, ...notes].join('\n');
}

async function readTextFile(abs: string, display: string): Promise<{ text: string } | { binary: number }> {
    const info = await stat(abs);
    if (info.isDirectory()) throw new ToolError(`${display} is a folder. Use local_list_dir.`);
    if (info.size > MAX_FILE_BYTES)
        throw new ToolError(`${display} is ${formatSize(info.size)}, over the 10 MB limit`);
    const bytes = await readFile(abs);
    if (isBinary(bytes)) return { binary: bytes.length };
    return { text: bytes.toString('utf8') };
}

async function readFileTool(grant: Grant, input: ReadFileInput): Promise<string> {
    const { abs, display } = await resolveExisting(grant, input.path);
    const read = await readTextFile(abs, display);
    if ('binary' in read) return `${display} is a binary file (${formatSize(read.binary)}). Its contents aren't shown.`;
    if (read.text.length === 0) return `${display} is empty.`;
    const lines = read.text.split(/\r?\n/);
    if (read.text.endsWith('\n')) lines.pop();
    const first = input.offset;
    if (first > lines.length) return `${display} has ${lines.length} lines; offset ${first} is past the end.`;
    const last = Math.min(lines.length, first + input.limit - 1);
    const out: string[] = [];
    for (let n = first; n <= last; n++) out.push(`${n}\t${clip(lines[n - 1], MAX_LINE_CHARS)}`);
    if (first > 1 || last < lines.length) {
        out.push(`[Lines ${first} to ${last} of ${lines.length}. Use offset to read more.]`);
    }
    return out.join('\n');
}

/** Writes through a temporary file in the same folder and renames it over the target. */
export async function writeAtomic(abs: string, content: string, mode: number | null): Promise<void> {
    const dir = path.dirname(abs);
    const tmp = path.join(dir, `.${path.basename(abs)}.omni-${randomBytes(6).toString('hex')}.tmp`);
    try {
        const handle = await open(tmp, 'wx', mode ?? 0o644);
        try {
            await handle.writeFile(content, 'utf8');
            await handle.sync();
        } finally {
            await handle.close();
        }
        await rename(tmp, abs);
    } catch (err) {
        await rm(tmp, { force: true });
        throw err;
    }
}

function countOccurrences(text: string, needle: string): number {
    let count = 0;
    for (let at = text.indexOf(needle); at !== -1; at = text.indexOf(needle, at + needle.length)) count++;
    return count;
}

async function editFile(grant: Grant, input: EditFileInput, recheck: () => Grant): Promise<string> {
    if (input.oldText.length === 0) throw new ToolError('old_text is empty. Use local_write_file to create a file.');
    if (input.oldText === input.newText) throw new ToolError('old_text and new_text are the same');
    const { abs, display } = await resolveExisting(grant, input.path);
    const read = await readTextFile(abs, display);
    if ('binary' in read) throw new ToolError(`${display} is a binary file and can't be edited`);
    const count = countOccurrences(read.text, input.oldText);
    if (count === 0) throw new ToolError(`old_text wasn't found in ${display}`);
    if (count > 1)
        throw new ToolError(`old_text occurs ${count} times in ${display}. Include more surrounding text so it occurs once.`);
    const at = read.text.indexOf(input.oldText);
    const next = read.text.slice(0, at) + input.newText + read.text.slice(at + input.oldText.length);
    const mode = (await stat(abs)).mode & 0o7777;
    recheck();
    await writeAtomic(abs, next, mode);
    return `Edited ${display}.`;
}

async function writeFileTool(grant: Grant, input: WriteFileInput, recheck: () => Grant): Promise<string> {
    if (Buffer.byteLength(input.content, 'utf8') > MAX_FILE_BYTES)
        throw new ToolError('content is over the 10 MB limit');
    const target = await resolveForWrite(grant, input.path);
    let mode: number | null = null;
    if (target.exists) {
        const info = await stat(target.abs);
        if (info.isDirectory()) throw new ToolError(`${target.display} is a folder`);
        mode = info.mode & 0o7777;
    }
    recheck();
    await mkdir(path.dirname(target.abs), { recursive: true });
    await writeAtomic(target.abs, input.content, mode);
    return `${target.exists ? 'Replaced' : 'Created'} ${target.display} (${formatSize(Buffer.byteLength(input.content, 'utf8'))}).`;
}

async function run(request: FileToolRequest, getGrant: GrantLookup): Promise<string> {
    const grant = lookup(getGrant, request.rootId);
    const recheck = () => lookup(getGrant, request.rootId);
    if (WRITE_TOOLS.has(request.tool)) {
        if (grant.readOnly) throw new ToolError(`${grant.label} is shared read-only on this device`);
        if (request.approvalId === null) throw new ToolError('Edits need your approval, and this one has none');
    }
    switch (request.tool) {
        case 'local_list_dir':
            return listDir(grant, request.input);
        case 'local_glob':
            return glob(grant, request.input);
        case 'local_grep':
            return grep(grant, request.input);
        case 'local_read_file':
            return readFileTool(grant, request.input);
        case 'local_edit_file':
            return editFile(grant, request.input, recheck);
        case 'local_write_file':
            return writeFileTool(grant, request.input, recheck);
    }
}

function systemError(err: unknown): string {
    const code = (err as NodeJS.ErrnoException).code;
    if (code === 'EACCES' || code === 'EPERM') return "This device doesn't allow access to that path";
    if (code === 'ENOSPC') return 'The disk is full';
    return `The file operation failed${code ? ` (${code})` : ''}`;
}

/** Runs a request. Refusals and failures come back as an error result, never as a throw. */
export async function execute(request: FileToolRequest, getGrant: GrantLookup): Promise<ToolResult> {
    try {
        const content = capContent(await run(request, getGrant));
        // The folder may have been removed while the tool ran; don't send what it read.
        lookup(getGrant, request.rootId);
        return { id: request.id, ok: true, content, error: null, command: null };
    } catch (err) {
        const error = err instanceof ToolError ? err.message : systemError(err);
        return { id: request.id, ok: false, content: null, error, command: null };
    }
}

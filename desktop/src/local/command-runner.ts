import { type ChildProcess, spawn } from 'node:child_process';
import path from 'node:path';

export const DEFAULT_TIMEOUT_SECONDS = 120;
export const MAX_TIMEOUT_SECONDS = 600;
/** Output kept from the start and from the end of a long run. Both fit in one channel result. */
export const HEAD_BYTES = 96 * 1024;
export const TAIL_BYTES = 96 * 1024;
const KILL_GRACE_MS = 2000;
/** How long to wait for output still in the pipes after the shell exits. */
const DRAIN_MS = 500;

/** Shells that take `-l -c`, so the command sees the PATH the user's login sets up. */
const LOGIN_SHELLS = new Set(['sh', 'bash', 'zsh', 'fish', 'dash', 'ksh']);

/** Variables of the app's own that a command must not inherit. */
const OWN_VARIABLE = /^(ELECTRON_|OMNI_|CHROME_|GOOGLE_API_KEY$|GOOGLE_DEFAULT_CLIENT_)/;
/** Set by an AppImage launcher for the app, not for programs it starts. */
const APPIMAGE_VARIABLES = ['APPIMAGE', 'APPDIR', 'ARGV0', 'OWD'];

export interface ShellCommand {
    file: string;
    args: string[];
    windowsVerbatimArguments: boolean;
}

/** How to run a command line with the user's shell. */
export function shellCommand(
    command: string,
    platform: NodeJS.Platform = process.platform,
    env: NodeJS.ProcessEnv = process.env,
): ShellCommand {
    if (platform === 'win32') {
        // cmd.exe parses the rest of its command line itself, so it gets it unquoted.
        return {
            file: env.ComSpec || 'cmd.exe',
            args: ['/d', '/s', '/c', `"${command}"`],
            windowsVerbatimArguments: true,
        };
    }
    const shell = env.SHELL && path.isAbsolute(env.SHELL) ? env.SHELL : '/bin/sh';
    const login = LOGIN_SHELLS.has(path.basename(shell));
    return { file: shell, args: login ? ['-l', '-c', command] : ['-c', command], windowsVerbatimArguments: false };
}

/** The app's environment without anything of its own, and with prompts for input turned off. */
export function childEnv(env: NodeJS.ProcessEnv = process.env): NodeJS.ProcessEnv {
    const out: NodeJS.ProcessEnv = {};
    for (const [name, value] of Object.entries(env)) {
        if (value === undefined || OWN_VARIABLE.test(name) || APPIMAGE_VARIABLES.includes(name)) continue;
        out[name] = value;
    }
    // Electron renames this on Linux; programs expect the original.
    if (env.ORIGINAL_XDG_CURRENT_DESKTOP !== undefined) {
        out.XDG_CURRENT_DESKTOP = env.ORIGINAL_XDG_CURRENT_DESKTOP;
        delete out.ORIGINAL_XDG_CURRENT_DESKTOP;
    }
    out.GIT_TERMINAL_PROMPT = '0';
    return out;
}

/** Keeps the first and last bytes of a stream of output, and counts what was dropped between them. */
export class OutputCapture {
    private readonly head: Buffer[] = [];
    private headBytes = 0;
    private tail: Buffer[] = [];
    private tailBytes = 0;
    private total = 0;

    private readonly headLimit: number;
    private readonly tailLimit: number;

    constructor(headLimit = HEAD_BYTES, tailLimit = TAIL_BYTES) {
        this.headLimit = headLimit;
        this.tailLimit = tailLimit;
    }

    push(chunk: Buffer): void {
        this.total += chunk.length;
        if (this.headBytes < this.headLimit) {
            const take = chunk.subarray(0, this.headLimit - this.headBytes);
            this.head.push(take);
            this.headBytes += take.length;
            chunk = chunk.subarray(take.length);
        }
        if (chunk.length === 0) return;
        this.tail.push(chunk);
        this.tailBytes += chunk.length;
        while (this.tailBytes - this.tail[0].length >= this.tailLimit) {
            this.tailBytes -= this.tail[0].length;
            this.tail.shift();
        }
    }

    get totalBytes(): number {
        return this.total;
    }

    text(): string {
        const head = Buffer.concat(this.head);
        let tail = Buffer.concat(this.tail);
        if (tail.length > this.tailLimit) tail = tail.subarray(tail.length - this.tailLimit);
        const dropped = this.total - head.length - tail.length;
        if (dropped === 0) return Buffer.concat([head, tail]).toString('utf8');
        const kb = Math.round(dropped / 1024);
        return (
            head.toString('utf8') +
            `\n\n[… ${kb > 0 ? `${kb} KB` : `${dropped} bytes`} of output left out …]\n\n` +
            tail.toString('utf8')
        );
    }
}

export type CommandEnd =
    | { kind: 'exited'; code: number }
    | { kind: 'signal'; signal: string }
    | { kind: 'timed-out' }
    | { kind: 'stopped' }
    | { kind: 'failed-to-start'; message: string };

export interface CommandRun {
    end: CommandEnd;
    output: string;
    outputBytes: number;
    durationMs: number;
}

export interface RunOptions {
    command: string;
    cwd: string;
    timeoutSeconds: number;
    signal: AbortSignal;
    platform?: NodeJS.Platform;
    env?: NodeJS.ProcessEnv;
}

/** Ends the process and everything it started. */
export function killTree(child: ChildProcess, platform: NodeJS.Platform = process.platform): void {
    if (child.pid === undefined) return;
    if (platform === 'win32') {
        spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' }).on(
            'error',
            () => {},
        );
        return;
    }
    const group = -child.pid;
    try {
        process.kill(group, 'SIGTERM');
    } catch {
        return;
    }
    setTimeout(() => {
        try {
            process.kill(group, 'SIGKILL');
        } catch {
            // Already gone.
        }
    }, KILL_GRACE_MS).unref();
}

/**
 * Runs a command line with the user's shell in cwd, without a terminal or input. Anything still
 * running when the shell exits is ended too, so a command can't leave background processes behind.
 */
export function runCommand(options: RunOptions): Promise<CommandRun> {
    const platform = options.platform ?? process.platform;
    const started = Date.now();
    const capture = new OutputCapture();
    const shell = shellCommand(options.command, platform, options.env ?? process.env);

    return new Promise((resolve) => {
        let ending: CommandEnd | null = null;
        let settled = false;
        let child: ChildProcess;

        const finish = (end: CommandEnd) => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            options.signal.removeEventListener('abort', onAbort);
            resolve({ end, output: capture.text(), outputBytes: capture.totalBytes, durationMs: Date.now() - started });
        };

        const stop = (why: 'timed-out' | 'stopped') => {
            if (ending !== null) return;
            ending = { kind: why };
            killTree(child, platform);
        };
        const onAbort = () => stop('stopped');
        const timer = setTimeout(() => stop('timed-out'), options.timeoutSeconds * 1000);

        try {
            child = spawn(shell.file, shell.args, {
                cwd: options.cwd,
                env: childEnv(options.env ?? process.env),
                stdio: ['ignore', 'pipe', 'pipe'],
                // Its own process group on macOS and Linux, so the whole tree can be ended at once.
                detached: platform !== 'win32',
                windowsHide: true,
                windowsVerbatimArguments: shell.windowsVerbatimArguments,
            });
        } catch (err) {
            finish({ kind: 'failed-to-start', message: (err as Error).message });
            return;
        }

        if (options.signal.aborted) stop('stopped');
        else options.signal.addEventListener('abort', onAbort);

        child.stdout?.on('data', (chunk: Buffer) => capture.push(chunk));
        child.stderr?.on('data', (chunk: Buffer) => capture.push(chunk));
        child.on('error', (err) => finish({ kind: 'failed-to-start', message: err.message }));
        child.on('exit', (code, signal) => {
            const end: CommandEnd =
                ending ?? (code !== null ? { kind: 'exited', code } : { kind: 'signal', signal: signal ?? 'unknown' });
            ending = end;
            // Background processes the command started would keep the pipes open.
            killTree(child, platform);
            const drained = setTimeout(() => finish(end), DRAIN_MS);
            child.on('close', () => {
                clearTimeout(drained);
                finish(end);
            });
        });
    });
}

function seconds(ms: number): string {
    return ms < 10_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`;
}

/** What the model is told about a run. */
export function describeRun(run: CommandRun, timeoutSeconds: number): string {
    const body = run.output.length > 0 ? run.output.replace(/\s+$/, '') : '(no output)';
    let status: string;
    switch (run.end.kind) {
        case 'exited':
            status = `Exit code ${run.end.code}`;
            break;
        case 'signal':
            status = `Ended by signal ${run.end.signal}`;
            break;
        case 'timed-out':
            status = `Stopped after ${timeoutSeconds} seconds because it took too long`;
            break;
        case 'stopped':
            status = 'Stopped by the user';
            break;
        case 'failed-to-start':
            status = `Couldn't start the shell: ${run.end.message}`;
            break;
    }
    return `${body}\n\n[${status}, after ${seconds(run.durationMs)}.]`;
}

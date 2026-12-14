import {
    BadRequestError,
    parseToolCancel,
    parseToolRequest,
    type RootAnnouncement,
    type ToolRequest,
    type ToolResult,
} from './protocol.ts';

const MIN_BACKOFF_MS = 1000;
const MAX_BACKOFF_MS = 60_000;
/** A connection that stayed up this long counts as healthy, and the next failure starts the backoff over. */
const HEALTHY_MS = 60_000;
/** The workspace sends a ping every 25 seconds; this much silence means the stream is dead. */
const IDLE_TIMEOUT_MS = 70_000;
const ASLEEP_POLL_MS = 2 * 60_000;
/** A workspace without the channel endpoints yet; check rarely. */
const UNSUPPORTED_RETRY_MS = 15 * 60_000;
const RESULT_ATTEMPTS = 3;

export type FetchFn = (url: string, init: RequestInit) => Promise<Response>;

export interface ChannelOptions {
    origin: string;
    deviceToken: string;
    fetch: FetchFn;
    roots: () => RootAnnouncement[];
    handle: (request: ToolRequest) => Promise<ToolResult>;
    /** The workspace stopped waiting for a request, for example because the user pressed Stop. */
    cancel: (requestId: string) => void;
    /**
     * Whether the workspace is asleep. Asked before every reconnect, so the app never wakes a
     * workspace just to reconnect. Must not wake it itself.
     */
    isAsleep: () => Promise<boolean>;
    /** The device was revoked. The channel has stopped. */
    onRevoked: () => void;
    onConnectedChange?: (connected: boolean) => void;
    log?: (message: string) => void;
}

type Outcome = 'revoked' | 'replaced' | 'unsupported' | 'failed' | 'stopped';

interface SseEvent {
    event: string;
    data: string;
}

/** Splits a server-sent event stream into events. Comments (pings) only count as activity. */
export class SseParser {
    private buffer = '';
    private event = '';
    private data: string[] = [];

    private readonly onEvent: (event: SseEvent) => void;

    constructor(onEvent: (event: SseEvent) => void) {
        this.onEvent = onEvent;
    }

    push(chunk: string): void {
        this.buffer += chunk;
        for (;;) {
            const newline = this.buffer.indexOf('\n');
            if (newline === -1) return;
            let line = this.buffer.slice(0, newline);
            this.buffer = this.buffer.slice(newline + 1);
            if (line.endsWith('\r')) line = line.slice(0, -1);
            this.line(line);
        }
    }

    private line(line: string): void {
        if (line === '') {
            if (this.data.length > 0) this.onEvent({ event: this.event || 'message', data: this.data.join('\n') });
            this.event = '';
            this.data = [];
            return;
        }
        if (line.startsWith(':')) return;
        const colon = line.indexOf(':');
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? '' : line.slice(colon + 1);
        if (value.startsWith(' ')) value = value.slice(1);
        if (field === 'event') this.event = value;
        else if (field === 'data') this.data.push(value);
    }
}

/**
 * The device channel: a server-sent event stream from the workspace that carries tool requests,
 * opened with the device token. Results go back by POST. Reconnects with backoff while running.
 */
export class DeviceChannel {
    private running = false;
    private connectedFlag = false;
    private abort: AbortController | null = null;
    private wake: (() => void) | null = null;
    /** Set when the app has just seen the workspace awake, so the next reconnect needn't ask. */
    private knownAwake = false;
    private readonly log: (message: string) => void;

    private readonly options: ChannelOptions;

    constructor(options: ChannelOptions) {
        this.options = options;
        this.log = options.log ?? (() => {});
    }

    get isConnected(): boolean {
        return this.connectedFlag;
    }

    private set connected(value: boolean) {
        if (value === this.connectedFlag) return;
        this.connectedFlag = value;
        this.options.onConnectedChange?.(value);
    }

    private get connected(): boolean {
        return this.connectedFlag;
    }

    start(): void {
        if (this.running) return;
        this.running = true;
        void this.loop();
    }

    stop(): void {
        this.running = false;
        this.connected = false;
        this.abort?.abort();
        this.wake?.();
    }

    /** Skips the wait before the next reconnect, for when the user just opened the workspace. */
    nudge(): void {
        this.knownAwake = true;
        this.wake?.();
    }

    /** Tells the workspace about changed folders, if connected. Otherwise they're sent on the next connect. */
    rootsChanged(): void {
        if (this.connected) void this.sendRoots();
    }

    private async loop(): Promise<void> {
        let failures = 0;
        let first = true;
        while (this.running) {
            if (!first) {
                const backoff = Math.min(MAX_BACKOFF_MS, MIN_BACKOFF_MS * 2 ** Math.min(failures, 10));
                await this.pause(backoff / 2 + Math.random() * (backoff / 2));
                if (!this.running) return;
                const awake = this.knownAwake;
                this.knownAwake = false;
                if (!awake && (await this.asleep())) {
                    await this.pause(ASLEEP_POLL_MS);
                    continue;
                }
            }
            first = false;
            const startedAt = Date.now();
            const outcome = await this.connectOnce();
            this.connected = false;
            if (outcome === 'stopped') return;
            if (outcome === 'revoked') {
                this.running = false;
                this.options.onRevoked();
                return;
            }
            if (outcome === 'replaced') {
                this.log('Another connection for this device took over; stopping');
                this.running = false;
                return;
            }
            if (outcome === 'unsupported') {
                await this.pause(UNSUPPORTED_RETRY_MS);
                continue;
            }
            failures = Date.now() - startedAt > HEALTHY_MS ? 0 : failures + 1;
        }
    }

    private async asleep(): Promise<boolean> {
        try {
            return await this.options.isAsleep();
        } catch {
            // Can't tell; treat as asleep so a failing check never leads to a wake.
            return true;
        }
    }

    private pause(ms: number): Promise<void> {
        return new Promise((resolve) => {
            const timer = setTimeout(done, ms);
            const self = this;
            function done() {
                clearTimeout(timer);
                if (self.wake === done) self.wake = null;
                resolve();
            }
            this.wake = done;
        });
    }

    private headers(extra: Record<string, string> = {}): Record<string, string> {
        return { authorization: `Bearer ${this.options.deviceToken}`, ...extra };
    }

    private async connectOnce(): Promise<Outcome> {
        const abort = new AbortController();
        this.abort = abort;
        let idle: NodeJS.Timeout | null = null;
        // Set by an event that ends the connection, such as close.
        let ending: Outcome | null = null;
        const touch = () => {
            if (idle) clearTimeout(idle);
            idle = setTimeout(() => abort.abort(), IDLE_TIMEOUT_MS);
        };
        try {
            touch();
            const res = await this.options.fetch(`${this.options.origin}/api/desktop/channel`, {
                headers: this.headers({ accept: 'text/event-stream' }),
                signal: abort.signal,
                cache: 'no-store',
                credentials: 'omit',
            });
            if (res.status === 401 || res.status === 403) return 'revoked';
            if (res.status === 404) return 'unsupported';
            const type = res.headers.get('content-type') ?? '';
            if (!res.ok || !type.startsWith('text/event-stream') || !res.body) {
                this.log(`Channel refused (${res.status} ${type})`);
                return 'failed';
            }
            const parser = new SseParser((event) => {
                const next = this.onEvent(event);
                if (next !== null && ending === null) {
                    ending = next;
                    abort.abort();
                }
            });
            const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
            for (;;) {
                const { done, value } = await reader.read();
                if (done) break;
                touch();
                parser.push(value);
            }
            if (!this.running) return 'stopped';
            return ending ?? 'failed';
        } catch (err) {
            if (!this.running) return 'stopped';
            if (ending !== null) return ending;
            if (!abort.signal.aborted) this.log(`Channel dropped: ${(err as Error).message}`);
            return 'failed';
        } finally {
            if (idle) clearTimeout(idle);
            if (this.abort === abort) this.abort = null;
        }
    }

    /** Returns an outcome when the event ends the connection. */
    private onEvent(event: SseEvent): Outcome | null {
        switch (event.event) {
            case 'ready':
                this.connected = true;
                void this.sendRoots();
                return null;
            case 'tool_request':
                void this.runRequest(event.data);
                return null;
            case 'tool_cancel':
                this.cancelRequest(event.data);
                return null;
            case 'close': {
                const reason = parseCloseReason(event.data);
                if (reason === 'revoked') return 'revoked';
                if (reason === 'replaced') return 'replaced';
                return 'failed';
            }
            default:
                return null;
        }
    }

    private async runRequest(data: string): Promise<void> {
        let request: ToolRequest;
        try {
            request = parseToolRequest(JSON.parse(data));
        } catch (err) {
            const id = err instanceof BadRequestError ? err.id : null;
            const message = err instanceof Error ? err.message : 'Bad request';
            this.log(`Bad tool request: ${message}`);
            if (id !== null) await this.sendResult({ id, ok: false, content: null, error: message, command: null });
            return;
        }
        await this.sendResult(await this.options.handle(request));
    }

    private cancelRequest(data: string): void {
        try {
            this.options.cancel(parseToolCancel(JSON.parse(data)));
        } catch (err) {
            this.log(`Bad cancel: ${(err as Error).message}`);
        }
    }

    private async sendResult(result: ToolResult): Promise<void> {
        for (let attempt = 1; attempt <= RESULT_ATTEMPTS; attempt++) {
            try {
                const res = await this.options.fetch(`${this.options.origin}/api/desktop/channel/results`, {
                    method: 'POST',
                    headers: this.headers({ 'content-type': 'application/json' }),
                    body: JSON.stringify(result),
                    credentials: 'omit',
                });
                // 404: the workspace gave up waiting or the id isn't ours. 409: already answered.
                if (res.ok || res.status === 404 || res.status === 409) return;
                if (res.status === 401 || res.status === 403) return;
                if (res.status < 500) {
                    this.log(`Result ${result.id} refused (${res.status})`);
                    return;
                }
            } catch (err) {
                this.log(`Result ${result.id} not sent: ${(err as Error).message}`);
            }
            await new Promise((resolve) => setTimeout(resolve, 500 * attempt));
        }
    }

    private async sendRoots(): Promise<void> {
        try {
            const res = await this.options.fetch(`${this.options.origin}/api/desktop/channel/roots`, {
                method: 'PUT',
                headers: this.headers({ 'content-type': 'application/json' }),
                body: JSON.stringify({ roots: this.options.roots() }),
                credentials: 'omit',
            });
            if (!res.ok) this.log(`Folders not sent (${res.status})`);
        } catch (err) {
            this.log(`Folders not sent: ${(err as Error).message}`);
        }
    }
}

function parseCloseReason(data: string): string | null {
    try {
        const parsed: unknown = JSON.parse(data);
        if (typeof parsed === 'object' && parsed !== null) {
            const reason = (parsed as Record<string, unknown>).reason;
            return typeof reason === 'string' ? reason : null;
        }
    } catch {
        // Fall through.
    }
    return null;
}

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { DeviceChannel, SseParser } from '../src/local/channel.ts';
import type { ToolResult } from '../src/local/protocol.ts';

const TOKEN = 'device-token';

interface FakeWorkspace {
    origin: string;
    streams: ServerResponse[];
    results: unknown[];
    roots: unknown[];
    connects: number;
    /** Status for the next channel requests; 200 opens a stream. */
    status: number;
    waitFor: (check: () => boolean) => Promise<void>;
    close: () => Promise<void>;
}

function body(req: IncomingMessage): Promise<unknown> {
    return new Promise((resolve) => {
        let raw = '';
        req.on('data', (c) => (raw += c));
        req.on('end', () => resolve(JSON.parse(raw)));
    });
}

async function fakeWorkspace(): Promise<FakeWorkspace> {
    const state = { streams: [] as ServerResponse[], results: [] as unknown[], roots: [] as unknown[], connects: 0, status: 200 };
    const server = createServer(async (req, res) => {
        if (req.headers.authorization !== `Bearer ${TOKEN}`) {
            res.writeHead(401).end();
            return;
        }
        if (req.method === 'GET' && req.url === '/api/desktop/channel') {
            state.connects++;
            if (state.status !== 200) {
                res.writeHead(state.status).end();
                return;
            }
            res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
            res.write(': ping\n\n');
            res.write('event: ready\ndata: {"device_id":"dev-1"}\n\n');
            state.streams.push(res);
            return;
        }
        if (req.method === 'POST' && req.url === '/api/desktop/channel/results') {
            state.results.push(await body(req));
            res.writeHead(202).end();
            return;
        }
        if (req.method === 'PUT' && req.url === '/api/desktop/channel/roots') {
            state.roots.push(await body(req));
            res.writeHead(204).end();
            return;
        }
        res.writeHead(404).end();
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const { port } = server.address() as AddressInfo;
    return {
        origin: `http://127.0.0.1:${port}`,
        get streams() {
            return state.streams;
        },
        results: state.results,
        roots: state.roots,
        get connects() {
            return state.connects;
        },
        get status() {
            return state.status;
        },
        set status(value: number) {
            state.status = value;
        },
        waitFor: async (check) => {
            const deadline = Date.now() + 5000;
            while (!check()) {
                if (Date.now() > deadline) throw new Error('timed out');
                await new Promise((r) => setTimeout(r, 10));
            }
        },
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections();
                server.close(() => resolve());
            }),
    };
}

function channel(ws: FakeWorkspace, overrides: Partial<ConstructorParameters<typeof DeviceChannel>[0]> = {}) {
    return new DeviceChannel({
        origin: ws.origin,
        deviceToken: TOKEN,
        fetch: (url, init) => fetch(url, init),
        roots: () => [{ root_id: 'r1', label: 'project', read_only: false, allow_commands: false, command_prefixes: [] }],
        handle: async (request): Promise<ToolResult> => ({
            id: request.id,
            ok: true,
            content: `ran ${request.tool} on ${request.input.path}`,
            error: null,
        }),
        cancel: () => {},
        isAsleep: async () => false,
        onRevoked: () => {},
        ...overrides,
    });
}

test('SSE parser handles chunks split anywhere, CRLF and comments', () => {
    const events: { event: string; data: string }[] = [];
    const parser = new SseParser((e) => events.push(e));
    const stream = ': ping\r\n\r\nevent: tool_request\r\ndata: {"a":\r\ndata: 1}\r\n\r\ndata: plain\n\n';
    for (const ch of stream) parser.push(ch);
    assert.deepEqual(events, [
        { event: 'tool_request', data: '{"a":\n1}' },
        { event: 'message', data: 'plain' },
    ]);
});

test('sends folders after ready, runs requests and posts results', async () => {
    const ws = await fakeWorkspace();
    const ch = channel(ws);
    try {
        ch.start();
        await ws.waitFor(() => ws.roots.length === 1 && ch.isConnected);
        assert.deepEqual(ws.roots[0], {
            roots: [{ root_id: 'r1', label: 'project', read_only: false, allow_commands: false, command_prefixes: [] }],
        });

        const request = { id: 'q1', chat_id: 'c1', root_id: 'r1', tool: 'local_read_file', input: { path: 'README.md' }, approval_id: null };
        ws.streams[0].write(`event: tool_request\ndata: ${JSON.stringify(request)}\n\n`);
        ws.streams[0].write(`event: tool_request\ndata: {"id":"q2","chat_id":"c1","root_id":"r1","tool":"format_disk","input":{}}\n\n`);
        await ws.waitFor(() => ws.results.length === 2);
        const byId = Object.fromEntries((ws.results as ToolResult[]).map((r) => [r.id, r]));
        assert.deepEqual(byId.q1, { id: 'q1', ok: true, content: 'ran local_read_file on README.md', error: null });
        assert.equal(byId.q2.ok, false);
        assert.match(byId.q2.error!, /Unknown tool/);

        ch.rootsChanged();
        await ws.waitFor(() => ws.roots.length === 2);
    } finally {
        ch.stop();
        await ws.close();
    }
});

test('tool_cancel events reach the app, and bad ones are dropped', async () => {
    const ws = await fakeWorkspace();
    const cancelled: string[] = [];
    const ch = channel(ws, { cancel: (id) => cancelled.push(id) });
    try {
        ch.start();
        await ws.waitFor(() => ch.isConnected);
        ws.streams[0].write('event: tool_cancel\ndata: {"id":""}\n\n');
        ws.streams[0].write('event: tool_cancel\ndata: {"id":"q7"}\n\n');
        await ws.waitFor(() => cancelled.length === 1);
        assert.deepEqual(cancelled, ['q7']);
        assert.ok(ch.isConnected);
    } finally {
        ch.stop();
        await ws.close();
    }
});

test('a revoked device stops and reports it', async () => {
    const ws = await fakeWorkspace();
    let revoked = 0;
    const ch = channel(ws, { deviceToken: 'wrong', onRevoked: () => revoked++ });
    try {
        ch.start();
        await ws.waitFor(() => revoked === 1);
        assert.equal(ws.connects, 0);
    } finally {
        ch.stop();
        await ws.close();
    }
});

test('close events: revoked reports, replaced stops without reconnecting', async () => {
    const ws = await fakeWorkspace();
    let revoked = 0;
    const ch = channel(ws, { onRevoked: () => revoked++ });
    try {
        ch.start();
        await ws.waitFor(() => ch.isConnected);
        ws.streams[0].write('event: close\ndata: {"reason":"replaced"}\n\n');
        await ws.waitFor(() => !ch.isConnected);
        await new Promise((r) => setTimeout(r, 1500));
        assert.equal(ws.connects, 1);
        assert.equal(revoked, 0);

        const second = channel(ws, { onRevoked: () => revoked++ });
        second.start();
        await ws.waitFor(() => ws.connects === 2 && second.isConnected);
        ws.streams[1].write('event: close\ndata: {"reason":"revoked"}\n\n');
        await ws.waitFor(() => revoked === 1);
        second.stop();
    } finally {
        ch.stop();
        await ws.close();
    }
});

test('reconnects after a drop, but not while the workspace is asleep', async () => {
    const ws = await fakeWorkspace();
    let asleep = true;
    let asked = 0;
    const ch = channel(ws, {
        isAsleep: async () => {
            asked++;
            return asleep;
        },
    });
    try {
        ch.start();
        await ws.waitFor(() => ch.isConnected);
        assert.equal(asked, 0, 'the first connect follows the app opening the workspace');

        ws.streams[0].end();
        await ws.waitFor(() => asked === 1);
        await new Promise((r) => setTimeout(r, 200));
        assert.equal(ws.connects, 1, 'no reconnect to a sleeping workspace');

        // The user opens the workspace, which wakes it; the app nudges the channel.
        asleep = false;
        ch.nudge();
        await ws.waitFor(() => ws.connects === 2 && ch.isConnected);
        assert.equal(asked, 1);
    } finally {
        ch.stop();
        await ws.close();
    }
});

test('server errors back off and retry', async () => {
    const ws = await fakeWorkspace();
    ws.status = 502;
    const ch = channel(ws);
    try {
        ch.start();
        await ws.waitFor(() => ws.connects === 1);
        ws.status = 200;
        await ws.waitFor(() => ch.isConnected);
        assert.equal(ws.connects, 2);
    } finally {
        ch.stop();
        await ws.close();
    }
});

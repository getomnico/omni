import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { RedisContainer, type StartedRedisContainer } from '@testcontainers/redis'
import { createClient } from 'redis'
import type { RequestEvent } from '@sveltejs/kit'
import { sha256 } from '@oslojs/crypto/sha2'
import { encodeHexLowerCase } from '@oslojs/encoding'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { ulid } from 'ulid'
import { startTestDb, stopTestDb, getTestDb, createTestUser } from './db/test-setup'
import * as schema from './db/schema'

let redis: ReturnType<typeof createClient>

// Repositories capture `db` when their module loads, before the test database exists.
vi.mock('$lib/server/db', () => ({
    db: new Proxy({}, { get: (_target, prop) => Reflect.get(getTestDb(), prop) }),
}))
vi.mock('$lib/server/redis', () => ({ getRedisClient: async () => redis }))

const { handleDesktopDeviceAuth, revokeDesktopDevice } = await import('./desktop')
const { deviceRepository } = await import('./db/devices')
const { runFolderFromQuery } = await import('./runFolder')
const channelRoute = await import('../../routes/api/desktop/channel/+server')
const resultsRoute = await import('../../routes/api/desktop/channel/results/+server')
const rootsRoute = await import('../../routes/api/desktop/channel/roots/+server')
const foldersRoute = await import('../../routes/api/local-folders/+server')
const pickRoute = await import('../../routes/api/desktop/folders/pick/+server')
const keys = await import('./desktopChannel')

let db: PostgresJsDatabase<typeof schema>
let redisContainer: StartedRedisContainer
let userId: string
let clientAddress = 0

beforeAll(async () => {
    ;[db, redisContainer] = await Promise.all([
        startTestDb(),
        new RedisContainer('redis:7').start(),
    ])
    redis = createClient({ url: redisContainer.getConnectionUrl() })
    await redis.connect()
})

afterAll(async () => {
    await redis.quit()
    await redisContainer.stop()
    await stopTestDb()
})

beforeEach(async () => {
    userId = await createTestUser(db)
    clientAddress += 1
})

interface TestDevice {
    id: string
    token: string
}

async function createDevice(owner = userId): Promise<TestDevice> {
    const token = `omnid_${ulid()}${ulid()}`
    const hash = encodeHexLowerCase(sha256(new TextEncoder().encode(token)))
    const device = await deviceRepository.create(owner, 'Test laptop', 'linux', hash)
    return { id: device.id, token }
}

function deviceEvent(
    device: TestDevice,
    path: string,
    method: string,
    body?: unknown,
): RequestEvent {
    const url = new URL(`http://localhost${path}`)
    return {
        url,
        route: { id: path },
        params: {},
        request: new Request(url, {
            method,
            headers: {
                authorization: `Bearer ${device.token}`,
                'content-type': 'application/json',
            },
            body: body === undefined ? undefined : JSON.stringify(body),
        }),
        locals: {},
        getClientAddress: () => `10.1.0.${clientAddress}`,
    } as unknown as RequestEvent
}

function sessionEvent(
    path: string,
    method: string,
    params: Record<string, string>,
    body?: unknown,
): RequestEvent {
    const url = new URL(`http://localhost${path}`)
    return {
        url,
        params,
        request: new Request(url, {
            method,
            headers: { 'content-type': 'application/json' },
            body: body === undefined ? undefined : JSON.stringify(body),
        }),
        locals: {
            user: { id: userId },
            logger: {
                child: () => ({ info: () => {}, error: () => {} }),
            },
        },
    } as unknown as RequestEvent
}

type Handler = (event: RequestEvent) => Promise<Response> | Response

function asDevice(
    device: TestDevice,
    path: string,
    method: string,
    handler: Handler,
    body?: unknown,
) {
    return handleDesktopDeviceAuth({
        event: deviceEvent(device, path, method, body),
        resolve: (event) => handler(event),
    })
}

interface SseEvent {
    event: string
    data: unknown
}

class ChannelReader {
    private buffer = ''
    private decoder = new TextDecoder()

    constructor(private reader: ReadableStreamDefaultReader<Uint8Array>) {}

    /** The next event, skipping heartbeat comments; null when the stream ends. */
    async next(): Promise<SseEvent | null> {
        for (;;) {
            const end = this.buffer.indexOf('\n\n')
            if (end >= 0) {
                const frame = this.buffer.slice(0, end)
                this.buffer = this.buffer.slice(end + 2)
                if (frame.startsWith(':')) continue
                const event = /^event: (.*)$/m.exec(frame)?.[1]
                const data = /^data: (.*)$/m.exec(frame)?.[1]
                if (!event || data === undefined) throw new Error(`Bad frame ${frame}`)
                return { event, data: JSON.parse(data) }
            }
            const { value, done } = await this.reader.read()
            if (done) return null
            this.buffer += this.decoder.decode(value, { stream: true })
        }
    }

    async cancel() {
        await this.reader.cancel()
    }
}

async function openChannel(device: TestDevice): Promise<ChannelReader> {
    const response = await asDevice(
        device,
        '/api/desktop/channel',
        'GET',
        channelRoute.GET as Handler,
    )
    expect(response.status).toBe(200)
    expect(response.headers.get('content-type')).toBe('text/event-stream')
    const reader = new ChannelReader(response.body!.getReader())
    expect(await reader.next()).toEqual({ event: 'ready', data: { device_id: device.id } })
    return reader
}

/** Plays the AI service: registers a request for the device and publishes it. */
async function sendRequest(deviceId: string, tool = 'local_read_file') {
    const request = {
        id: crypto.randomUUID(),
        chat_id: 'chat-1',
        tool,
        root_id: 'root-1',
        input: { path: 'todo.md' },
    }
    await redis.setEx(keys.requestDeviceKey(request.id), 75, deviceId)
    const receivers = await redis.publish(
        keys.deviceChannelKey(deviceId),
        JSON.stringify({ type: 'tool_request', request }),
    )
    return { request, receivers }
}

function postResult(device: TestDevice, body: unknown) {
    return asDevice(
        device,
        '/api/desktop/channel/results',
        'POST',
        resultsRoute.POST as Handler,
        body,
    )
}

function putRoots(device: TestDevice, roots: unknown[]) {
    return asDevice(device, '/api/desktop/channel/roots', 'PUT', rootsRoute.PUT as Handler, {
        roots,
    })
}

describe('device channel', () => {
    it('relays a request to the device and its result back', async () => {
        const device = await createDevice()
        const channel = await openChannel(device)

        const { request, receivers } = await sendRequest(device.id)
        expect(receivers).toBe(1)
        expect(await channel.next()).toEqual({ event: 'tool_request', data: request })

        const result = { id: request.id, ok: true, content: '1\thello', error: null, command: null }
        expect((await postResult(device, result)).status).toBe(202)
        const popped = await redis.blPop(keys.requestResultKey(request.id), 1)
        expect(JSON.parse(popped!.element)).toEqual(result)

        expect((await postResult(device, result)).status).toBe(409)
        await channel.cancel()
    })

    it("relays the app's decision about a command and turns away malformed ones", async () => {
        const device = await createDevice()
        const { request } = await sendRequest(device.id)
        const command = {
            decision: 'allowed_by_prefix',
            prefix: 'npm test',
            decided_at: '2026-12-14T10:00:00.000Z',
            exit_code: 1,
        }
        const result = { id: request.id, ok: true, content: 'failed', error: null }
        for (const bad of [
            { ...command, decision: 'maybe' },
            { ...command, prefix: null },
            { ...command, decision: 'approved' },
            { ...command, decided_at: 'yesterday' },
            { ...command, exit_code: 1.5 },
        ]) {
            expect((await postResult(device, { ...result, command: bad })).status).toBe(400)
        }
        expect((await postResult(device, { ...result, command })).status).toBe(202)
        const popped = await redis.blPop(keys.requestResultKey(request.id), 1)
        expect(JSON.parse(popped!.element)).toEqual({ ...result, command })
    })

    it('relays a cancel to the device', async () => {
        const device = await createDevice()
        const channel = await openChannel(device)
        await redis.publish(
            keys.deviceChannelKey(device.id),
            JSON.stringify({ type: 'tool_cancel', request_id: 'req-1' }),
        )
        expect(await channel.next()).toEqual({ event: 'tool_cancel', data: { id: 'req-1' } })
        await channel.cancel()
    })

    it('turns away results from another device or for unknown requests', async () => {
        const device = await createDevice()
        const other = await createDevice()
        const { request } = await sendRequest(device.id)

        const result = { id: request.id, ok: true, content: 'x', error: null }
        expect((await postResult(other, result)).status).toBe(404)
        expect((await postResult(device, { ...result, id: 'nope' })).status).toBe(404)
        expect(
            (await postResult(device, { id: request.id, ok: false, content: null, error: null }))
                .status,
        ).toBe(400)
        expect((await postResult(device, result)).status).toBe(202)
    })

    it('rejects results over the size cap', async () => {
        const device = await createDevice()
        const { request } = await sendRequest(device.id)
        const content = 'x'.repeat(keys.MAX_RESULT_BODY_BYTES)
        const response = await postResult(device, {
            id: request.id,
            ok: true,
            content,
            error: null,
        })
        expect(response.status).toBe(413)
    })

    it('does not rate limit a working device', async () => {
        const device = await createDevice()
        for (let i = 0; i < 40; i++) {
            const { request } = await sendRequest(device.id)
            const response = await postResult(device, {
                id: request.id,
                ok: true,
                content: 'ok',
                error: null,
            })
            expect(response.status).toBe(202)
        }
    })

    it('closes the older stream when the device opens another', async () => {
        const device = await createDevice()
        const first = await openChannel(device)
        const second = await openChannel(device)

        expect(await first.next()).toEqual({ event: 'close', data: { reason: 'replaced' } })
        expect(await first.next()).toBeNull()

        const { request, receivers } = await sendRequest(device.id)
        expect(receivers).toBe(1)
        expect(await second.next()).toEqual({ event: 'tool_request', data: request })
        expect(await redis.get(keys.deviceConnectionKey(device.id))).not.toBeNull()
        await second.cancel()
    })

    it('closes the stream when the device is revoked', async () => {
        const device = await createDevice()
        const channel = await openChannel(device)

        await revokeDesktopDevice(device.id, userId)

        expect(await channel.next()).toEqual({ event: 'close', data: { reason: 'revoked' } })
        expect(await channel.next()).toBeNull()
        const response = await asDevice(
            device,
            '/api/desktop/channel',
            'GET',
            channelRoute.GET as Handler,
        )
        expect(response.status).toBe(401)
    })

    it('tracks the roots of a connected device and forgets them when it disconnects', async () => {
        const device = await createDevice()
        expect(await keys.getDeviceRoots(device.id)).toBeNull()

        const channel = await openChannel(device)
        expect(await keys.getDeviceRoots(device.id)).toEqual([])
        const response = await putRoots(device, [
            {
                root_id: 'root-1',
                label: 'notes',
                read_only: false,
                allow_commands: false,
            },
        ])
        expect(response.status).toBe(204)
        expect(await keys.getDeviceRoots(device.id)).toEqual([
            {
                rootId: 'root-1',
                label: 'notes',
                readOnly: false,
                allowCommands: false,
            },
        ])

        await putRoots(device, [
            {
                root_id: 'root-1',
                label: 'notes',
                read_only: false,
                allow_commands: true,
            },
            {
                root_id: 'root-2',
                label: 'docs',
                read_only: true,
                allow_commands: true,
            },
        ])
        expect(await keys.getDeviceRoots(device.id)).toEqual([
            {
                rootId: 'root-1',
                label: 'notes',
                readOnly: false,
                allowCommands: true,
            },
            {
                rootId: 'root-2',
                label: 'docs',
                readOnly: true,
                allowCommands: false,
            },
        ])

        await channel.cancel()
        expect(await keys.getDeviceRoots(device.id)).toBeNull()
        expect((await sendRequest(device.id)).receivers).toBe(0)
    })

    it('validates roots', async () => {
        const device = await createDevice()
        const bad = [
            [
                {
                    root_id: '',
                    label: 'x',
                    read_only: false,
                    allow_commands: false,
                },
            ],
            [{ root_id: 'a', label: 'x' }],
            [{ root_id: 'a', label: 'x', read_only: false }],
            [{ root_id: 'a', label: 'x', read_only: false, allow_commands: 'yes' }],
            [
                {
                    root_id: 'a',
                    label: 'x',
                    read_only: false,
                    allow_commands: false,
                },
                {
                    root_id: 'a',
                    label: 'y',
                    read_only: false,
                    allow_commands: false,
                },
            ],
        ]
        for (const roots of bad) {
            expect((await putRoots(device, roots)).status).toBe(400)
        }
    })
})

describe('chat folders', () => {
    it('lists the folders a connected device shares', async () => {
        const device = await createDevice()
        const channel = await openChannel(device)
        await putRoots(device, [
            {
                root_id: 'root-1',
                label: 'notes',
                read_only: false,
                allow_commands: false,
            },
        ])

        const listed = await foldersRoute.GET(
            sessionEvent('/api/local-folders', 'GET', {}) as never,
        )
        expect(await listed.json()).toMatchObject({
            devices: [{ deviceId: device.id, roots: [{ rootId: 'root-1', label: 'notes' }] }],
        })
        await channel.cancel()
    })

    it("takes a run's folder only from the app's own session", () => {
        const query = (entries: Record<string, string>) => new URLSearchParams(entries)

        expect(runFolderFromQuery(query({}), null)).toEqual({ ok: true, folder: null })
        expect(runFolderFromQuery(query({ deviceId: 'dev-1', rootId: 'root-1' }), 'dev-1')).toEqual(
            { ok: true, folder: { deviceId: 'dev-1', rootId: 'root-1' } },
        )
        // A browser session, or the app on another device, can't name this device's folders.
        expect(runFolderFromQuery(query({ deviceId: 'dev-1', rootId: 'root-1' }), null).ok).toBe(
            false,
        )
        expect(runFolderFromQuery(query({ deviceId: 'dev-1', rootId: 'root-1' }), 'dev-2').ok).toBe(
            false,
        )
        expect(runFolderFromQuery(query({ rootId: 'root-1' }), 'dev-1').ok).toBe(false)
    })
})

describe('folder picker', () => {
    it('asks the app over the channel and returns the folder it shared', async () => {
        const device = await createDevice()
        const channel = await openChannel(device)
        const pending = pickRoute.POST(
            sessionEvent('/api/desktop/folders/pick', 'POST', {}, { deviceId: device.id }) as never,
        )
        const asked = await channel.next()
        expect(asked?.event).toBe('pick_folder')
        const id = (asked?.data as { id: string }).id
        const folder = { root_id: 'r1', label: 'notes', read_only: false, allow_commands: false }
        const posted = await postResult(device, {
            id,
            ok: true,
            content: JSON.stringify(folder),
            error: null,
        })
        expect(posted.status).toBe(202)
        const response = await pending
        expect(response.status).toBe(200)
        expect(await response.json()).toEqual({
            folder: { root_id: 'r1', label: 'notes', read_only: false },
        })
        await channel.cancel()
    })

    it("refuses another user's device and a device that isn't connected", async () => {
        const other = await createDevice(await createTestUser(db))
        const refused = await pickRoute.POST(
            sessionEvent('/api/desktop/folders/pick', 'POST', {}, { deviceId: other.id }) as never,
        )
        expect(refused.status).toBe(404)
        const mine = await createDevice()
        const offline = await pickRoute.POST(
            sessionEvent('/api/desktop/folders/pick', 'POST', {}, { deviceId: mine.id }) as never,
        )
        expect(offline.status).toBe(409)
    })
})

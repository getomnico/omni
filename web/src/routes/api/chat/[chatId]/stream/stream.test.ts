import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$env/dynamic/private', () => ({ env: { AI_SERVICE_URL: 'http://omni-ai.test' } }))

vi.mock('$lib/server/db/chats.js', () => ({
    chatRepository: {
        get: vi.fn(async () => ({
            id: 'chat-1',
            userId: 'user-1',
            agentId: null,
            title: 'Existing title',
        })),
    },
    chatMessageRepository: {},
}))

vi.mock('$lib/server/db/agents.js', () => ({ getAgent: vi.fn() }))

vi.mock('$lib/server/oauth/connectorOAuth.js', () => ({ isProviderConfigured: vi.fn() }))

const { GET } = await import('./+server')

const messageStartEvent =
    'id: 1-0\nevent: message\ndata: {"type":"message_start","message":{"id":"msg-1","role":"assistant","content":[]}}\n\n'

function testLogger() {
    const logger = {
        debug: vi.fn(),
        info: vi.fn(),
        warn: vi.fn(),
        error: vi.fn(),
        child: () => logger,
    }
    return logger
}

function upstreamBody(onPull: (controller: ReadableStreamDefaultController<Uint8Array>) => void) {
    let pulls = 0
    return new ReadableStream<Uint8Array>({
        pull(controller) {
            pulls += 1
            if (pulls === 1) {
                controller.enqueue(new TextEncoder().encode(messageStartEvent))
                return
            }
            onPull(controller)
        },
    })
}

async function proxyStream(body: ReadableStream<Uint8Array>): Promise<string> {
    vi.stubGlobal(
        'fetch',
        vi.fn(
            async () =>
                new Response(body, {
                    status: 200,
                    headers: { 'Content-Type': 'text/event-stream' },
                }),
        ),
    )
    const response = await GET({
        params: { chatId: 'chat-1' },
        locals: { user: { id: 'user-1', role: 'member' }, logger: testLogger() },
        cookies: { get: () => undefined },
        request: new Request('http://localhost/api/chat/chat-1/stream'),
        url: new URL('http://localhost/api/chat/chat-1/stream'),
    } as unknown as Parameters<typeof GET>[0])
    return response.text()
}

async function openWithFolder(sessionDeviceId: string | null) {
    const fetchMock = vi.fn(
        async () =>
            new Response(
                upstreamBody((controller) => controller.close()),
                {
                    status: 200,
                    headers: { 'Content-Type': 'text/event-stream' },
                },
            ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const url = new URL('http://localhost/api/chat/chat-1/stream?deviceId=dev-1&rootId=root-1')
    const response = await GET({
        params: { chatId: 'chat-1' },
        locals: {
            user: { id: 'user-1', role: 'member' },
            session: { deviceId: sessionDeviceId },
            logger: testLogger(),
        },
        cookies: { get: () => undefined },
        request: new Request(url),
        url,
    } as unknown as Parameters<typeof GET>[0])
    return { text: await response.text(), fetchMock }
}

describe('GET /api/chat/[chatId]/stream', () => {
    afterEach(() => {
        vi.unstubAllGlobals()
    })

    it("passes the app's folder for the chat on to omni-ai", async () => {
        const { fetchMock } = await openWithFolder('dev-1')

        const [aiUrl] = fetchMock.mock.calls[0] as unknown as [string]
        const query = new URL(aiUrl).searchParams
        expect(query.get('local_device_id')).toBe('dev-1')
        expect(query.get('local_root_id')).toBe('root-1')
    })

    it("refuses a folder named by a session that isn't that device's app", async () => {
        const { text, fetchMock } = await openWithFolder(null)

        expect(fetchMock).not.toHaveBeenCalled()
        expect(text).toContain('event: stream_error')
    })

    it('forwards events and closes when omni-ai ends the stream', async () => {
        const text = await proxyStream(upstreamBody((controller) => controller.close()))

        expect(text).toBe(messageStartEvent)
    })

    it('closes without a terminal error when the omni-ai connection breaks', async () => {
        // The run keeps going in omni-ai's buffer, so the browser must see a
        // dropped connection it reconnects from, not a failed generation.
        const text = await proxyStream(
            upstreamBody((controller) => controller.error(new TypeError('terminated'))),
        )

        expect(text).toBe(messageStartEvent)
        expect(text).not.toContain('stream_error')
    })

    it('redacts search highlights but keeps the fields the chat renders sources from', async () => {
        const toolResult = {
            type: 'tool_result',
            tool_use_id: 'toolu_1',
            content: [
                {
                    type: 'search_result',
                    title: 'Quarterly numbers',
                    source: 'imap:Work / INBOX / 2026-01-15 / Quarterly numbers',
                    source_type: 'imap',
                    document_id: 'DOC_MAIL',
                    date: '2026-01-15T09:00:00+00:00',
                    content_type: 'email_thread',
                    content: [{ type: 'text', text: 'Revenue grew.' }],
                },
            ],
        }
        const text = await proxyStream(
            upstreamBody((controller) => {
                controller.enqueue(
                    new TextEncoder().encode(
                        `id: 2-0\nevent: message\ndata: ${JSON.stringify(toolResult)}\n\n`,
                    ),
                )
                controller.close()
            }),
        )

        const forwarded = text
            .slice(messageStartEvent.length)
            .match(/^id: 2-0\nevent: message\ndata: (.*)\n\n$/)
        expect(forwarded).not.toBeNull()
        expect(JSON.parse(forwarded![1]).content).toEqual([
            {
                type: 'search_result',
                title: 'Quarterly numbers',
                source: 'imap:Work / INBOX / 2026-01-15 / Quarterly numbers',
                source_type: 'imap',
                document_id: 'DOC_MAIL',
                date: '2026-01-15T09:00:00+00:00',
                content_type: 'email_thread',
                content: [],
            },
        ])
    })
})

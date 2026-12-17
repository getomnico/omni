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

describe('GET /api/chat/[chatId]/stream', () => {
    afterEach(() => {
        vi.unstubAllGlobals()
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
})

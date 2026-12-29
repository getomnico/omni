import { afterEach, beforeEach, expect, it, vi } from 'vitest'

vi.mock('$env/dynamic/private', () => ({ env: { AI_SERVICE_URL: 'http://omni-ai.test' } }))
vi.mock('$lib/server/limits.js', () => ({ enforceLimit: vi.fn(async () => null), LIMITS: {} }))
vi.mock('$lib/server/db/agents.js', () => ({ getAgent: vi.fn() }))
vi.mock('$lib/server/db/chats', () => ({
    chatRepository: { get: vi.fn(async () => ({ id: 'chat-1', userId: 'user-1' })) },
    chatMessageRepository: {
        getLastMessageInActivePath: vi.fn(async () => null),
        create: vi.fn(async () => ({ id: 'message-1' })),
    },
}))

const { POST } = await import('./+server')
const { chatMessageRepository } = await import('$lib/server/db/chats')

const UPLOAD_ID = '01KC3XJ8Q2M4N5P6R7S8T9V0WZ'

// Only the request's own fetch can call Omni's routes by path.
const requestFetch = vi.fn(async (path: string) =>
    path === `/api/uploads/${UPLOAD_ID}`
        ? Response.json({ id: UPLOAD_ID })
        : new Response(null, { status: 404 }),
)

async function sendWithAttachment(uploadId: string): Promise<Response> {
    const logger = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() }
    return POST({
        params: { chatId: 'chat-1' },
        request: new Request('http://localhost/api/chat/chat-1/messages', {
            method: 'POST',
            body: JSON.stringify({ content: 'Read this', attachmentIds: [uploadId] }),
        }),
        fetch: requestFetch,
        locals: { user: { id: 'user-1', role: 'member' }, logger: { child: () => logger } },
    } as unknown as Parameters<typeof POST>[0])
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string) => {
            new URL(url)
            return Response.json({ status: 'inactive' })
        }),
    )
})
afterEach(() => vi.unstubAllGlobals())

it('saves a message with an attachment', async () => {
    const response = await sendWithAttachment(UPLOAD_ID)

    expect(response.status).toBe(200)
    expect(chatMessageRepository.create).toHaveBeenCalledWith(
        'chat-1',
        {
            role: 'user',
            content: [
                { type: 'document', source: { type: 'omni_upload', upload_id: UPLOAD_ID } },
                { type: 'text', text: 'Read this' },
            ],
        },
        undefined,
        expect.any(String),
    )
})

it("refuses an attachment the user can't open", async () => {
    const response = await sendWithAttachment('01KC3XJ8Q2M4N5P6R7S8T9V0WY')

    expect(response.status).toBe(404)
    expect(chatMessageRepository.create).not.toHaveBeenCalled()
})

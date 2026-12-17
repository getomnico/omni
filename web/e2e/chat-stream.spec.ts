import { expect, test, type Page } from '@playwright/test'
import crypto from 'node:crypto'
import { readFile, unlink, writeFile } from 'node:fs/promises'
import postgres from 'postgres'
import { createClient } from 'redis'
import { ulid } from 'ulid'

const dbConfig = {
    host: process.env.DATABASE_HOST ?? 'localhost',
    port: Number(process.env.DATABASE_PORT ?? '5432'),
    database: process.env.DATABASE_NAME ?? 'omni_dev',
    username: process.env.DATABASE_USERNAME ?? 'omni_dev',
    password: process.env.DATABASE_PASSWORD ?? 'omni_dev_password',
}

const redisUrl = process.env.REDIS_URL ?? 'redis://localhost:6379'
const authSessionCookieName = process.env.SESSION_COOKIE_NAME ?? 'auth-session'
const capturedSeedChatPath = process.env.OMNI_CAPTURE_SEED_CHAT_PATH
const capturedExpectedText = process.env.OMNI_CAPTURE_EXPECT_TEXT
const capturedSubmitText = process.env.OMNI_CAPTURE_SUBMIT_TEXT

const streamedMarkdown = `Here are the tools I have available to call right now:\n\n### Search & Retrieval\n- **\`search(query, limit, document_id?)\`** — Search indexed documents\n- **\`read_document(document_id)\`** — Read a document`
const branchedTemplateFixture = new URL(
    './fixtures/chat-01KT1M7YAYQBDP6Z46FAY7G42H.json',
    import.meta.url,
)
const capturedSearchesTemplateFixture = new URL(
    './fixtures/chat-captured-searches-seed.json',
    import.meta.url,
)
const citationRenderingTemplateFixture = new URL(
    './fixtures/citation-rendering-chat.json',
    import.meta.url,
)
const replayFixtureCookieName = 'omni-chat-stream-replay-fixture'

type SeededChat = {
    userId: string
    chatId: string
    userMessageId: string
    sessionToken: string
    sessionKey: string
}

type TemplateChatMessage = {
    id: string
    parentId: string | null
    messageSeqNum: number
    message: unknown
    contentText: string | null
    createdAt: string
}

type InterruptedToolRepairRow = {
    id: string
    parent_id: string | null
    message_seq_num: number
    message: unknown
}

type InterruptedToolResultMessage = {
    role: 'user'
    content: Array<{
        type: 'tool_result'
        tool_use_id: string
        is_error: boolean
        content: Array<{ type: 'text'; text: string }>
    }>
}

type TextUserMessage = {
    role: 'user'
    content: string
}

type SeededCitationChat = SeededChat & {
    assistantMessageId: string
    citationFreeAssistantMessageId: string
}

function sseMessage(data: unknown): string {
    return `event: message\ndata: ${JSON.stringify(data)}\n\n`
}

function assistantStart(): string {
    return sseMessage({
        type: 'message_start',
        message: {
            id: `msg_${ulid()}`,
            type: 'message',
            role: 'assistant',
            content: [],
            model: 'playwright-model',
            stop_reason: null,
            stop_sequence: null,
            usage: { input_tokens: 1, output_tokens: 1 },
        },
    })
}

function assistantSearchToolEvents(index: number, toolUseId: string, query: string): string[] {
    return [
        sseMessage({
            type: 'content_block_start',
            index,
            content_block: {
                type: 'tool_use',
                id: toolUseId,
                name: 'search',
                input: {},
            },
        }),
        sseMessage({
            type: 'content_block_delta',
            index,
            delta: {
                type: 'input_json_delta',
                partial_json: JSON.stringify({ query, limit: 10 }),
            },
        }),
        sseMessage({ type: 'content_block_stop', index }),
        sseMessage({ type: 'message_stop' }),
        `event: message_id\ndata: ${ulid()}\n\n`,
    ]
}

function searchToolResultBlock(toolUseId: string) {
    return {
        type: 'tool_result',
        tool_use_id: toolUseId,
        content: [
            {
                type: 'search_result',
                title: 'Synthetic search result',
                source: `synthetic://documents/${toolUseId}`,
                source_type: 'slack',
                content: [],
            },
        ],
        is_error: false,
    }
}

function searchToolResult(toolUseId: string): string {
    return sseMessage(searchToolResultBlock(toolUseId))
}

function finalAssistantTextSse(text: string): string {
    return [
        assistantStart(),
        sseMessage({
            type: 'content_block_start',
            index: 0,
            content_block: { type: 'text', text: '' },
        }),
        sseMessage({ type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text } }),
        sseMessage({ type: 'content_block_stop', index: 0 }),
        sseMessage({ type: 'message_stop' }),
        `event: message_id\ndata: ${ulid()}\n\n`,
    ].join('')
}

/**
 * One agent round: narration text, a search tool call, the persisted assistant
 * row id, the tool result (flushed by the next message_id), and an optional
 * pause that opens a deterministic waiting-indicator window in the UI.
 */
function agentRoundSse(round: number, narration: string, query: string, gapMs: number): string[] {
    const toolUseId = `toolu_long_run_${round}`
    const toolIndex = narration ? 1 : 0
    return [
        assistantStart(),
        ...(narration
            ? [
                  sseMessage({
                      type: 'content_block_start',
                      index: 0,
                      content_block: { type: 'text', text: '' },
                  }),
                  sseMessage({
                      type: 'content_block_delta',
                      index: 0,
                      delta: { type: 'text_delta', text: narration },
                  }),
                  sseMessage({ type: 'content_block_stop', index: 0 }),
              ]
            : []),
        ...assistantSearchToolEvents(toolIndex, toolUseId, query),
        searchToolResult(toolUseId),
        `event: message_id\ndata: ${ulid()}\n\n`,
        gapMs > 0 ? `event: test_sleep\ndata: ${gapMs}\n\n` : '',
    ]
}

function longAgentRunSse(gapMs = 8000): string {
    return [
        ...agentRoundSse(
            1,
            'First, I will search for background context.',
            'round one query',
            gapMs,
        ),
        ...agentRoundSse(
            2,
            'The first results look relevant; searching for details.',
            'round two query',
            gapMs,
        ),
        ...agentRoundSse(
            3,
            'Let me narrow this down with one more search.',
            'round three query',
            0,
        ),
        ...agentRoundSse(4, 'One more pass over the remaining sources.', 'round four query', 0),
        ...agentRoundSse(5, 'Almost there, checking the final detail.', 'round five query', 0),
        ...agentRoundSse(6, '', 'round six query', gapMs),
        finalAssistantTextSse('Synthetic final answer after six rounds.'),
        'event: end_of_stream\ndata: {}\n\n',
    ].join('')
}

function thinkingBlockEvents(index: number): string[] {
    return [
        sseMessage({
            type: 'content_block_start',
            index,
            content_block: { type: 'thinking', thinking: '', signature: '' },
        }),
        sseMessage({
            type: 'content_block_delta',
            index,
            delta: { type: 'thinking_delta', thinking: 'Deciding which searches to run next.' },
        }),
        sseMessage({
            type: 'content_block_delta',
            index,
            delta: { type: 'signature_delta', signature: 'synthetic-signature' },
        }),
        sseMessage({ type: 'content_block_stop', index }),
    ]
}

function searchToolUseEvents(index: number, toolUseId: string, query: string): string[] {
    const input = JSON.stringify({ query, limit: 10 })
    const split = Math.floor(input.length / 2)
    return [
        sseMessage({
            type: 'content_block_start',
            index,
            content_block: { type: 'tool_use', id: toolUseId, name: 'search', input: {} },
        }),
        sseMessage({
            type: 'content_block_delta',
            index,
            delta: { type: 'input_json_delta', partial_json: input.slice(0, split) },
        }),
        sseMessage({
            type: 'content_block_delta',
            index,
            delta: { type: 'input_json_delta', partial_json: input.slice(split) },
        }),
        sseMessage({ type: 'content_block_stop', index }),
    ]
}

function messageStopEvents(stopReason: 'tool_use' | 'end_turn'): string[] {
    return [
        sseMessage({
            type: 'message_delta',
            delta: { stop_reason: stopReason, stop_sequence: null },
            usage: { output_tokens: 1 },
        }),
        sseMessage({ type: 'message_stop' }),
    ]
}

/**
 * A model round shaped like extended-thinking output: the thinking block takes
 * provider index 0, so the two search calls stream at indexes 1 and 2. omni-ai
 * forwards tool results with the persisted tool-result row id attached.
 */
function thinkingSearchRoundSse(round: number): string[] {
    const toolResultMessageId = ulid()
    const toolUseIds = [`toolu_thinking_${round}_a`, `toolu_thinking_${round}_b`]
    return [
        assistantStart(),
        ...thinkingBlockEvents(0),
        ...searchToolUseEvents(1, toolUseIds[0], `round ${round} first query`),
        ...searchToolUseEvents(2, toolUseIds[1], `round ${round} second query`),
        ...messageStopEvents('tool_use'),
        ...toolUseIds.map((toolUseId) =>
            sseMessage({ ...searchToolResultBlock(toolUseId), message_id: toolResultMessageId }),
        ),
    ]
}

function thinkingAgentRunSse(finalAnswer: string): string {
    return [
        ...thinkingSearchRoundSse(1),
        ...thinkingSearchRoundSse(2),
        assistantStart(),
        ...thinkingBlockEvents(0),
        sseMessage({
            type: 'content_block_start',
            index: 1,
            content_block: { type: 'text', text: '' },
        }),
        sseMessage({
            type: 'content_block_delta',
            index: 1,
            delta: { type: 'text_delta', text: finalAnswer },
        }),
        sseMessage({ type: 'content_block_stop', index: 1 }),
        ...messageStopEvents('end_turn'),
        `event: end_of_stream\ndata: ${JSON.stringify({ reason: 'completed' })}\n\n`,
    ].join('')
}

function writeFileToolSse(): string {
    const toolUseId = `toolu_write_file_${ulid()}`

    return [
        assistantStart(),
        sseMessage({
            type: 'content_block_start',
            index: 0,
            content_block: {
                type: 'tool_use',
                id: toolUseId,
                name: 'write_file',
                input: {},
            },
        }),
        sseMessage({
            type: 'content_block_delta',
            index: 0,
            delta: {
                type: 'input_json_delta',
                partial_json: JSON.stringify({ path: 'result.py', content: 'print(42)' }),
            },
        }),
        sseMessage({ type: 'content_block_stop', index: 0 }),
        sseMessage({ type: 'message_stop' }),
        `event: message_id\ndata: ${ulid()}\n\n`,
        'event: test_sleep\ndata: 2000\n\n',
    ].join('')
}

function nestedMarkdownSse(): string {
    const chunks = [
        '*   **High-Quality Feedback Loops**\n    *   The Hacker News audience is',
        ' notoriously technical and detail-oriented. You will often receive constructive feedback.',
    ]

    return [
        assistantStart(),
        sseMessage({
            type: 'content_block_start',
            index: 0,
            content_block: { type: 'text', text: '' },
        }),
        ...chunks.flatMap((text, index) => [
            sseMessage({
                type: 'content_block_delta',
                index: 0,
                delta: { type: 'text_delta', text },
            }),
            ...(index < chunks.length - 1 ? ['event: test_sleep\ndata: 1000\n\n'] : []),
        ]),
        sseMessage({ type: 'content_block_stop', index: 0 }),
        sseMessage({ type: 'message_stop' }),
        `event: message_id\ndata: ${ulid()}\n\n`,
        'event: end_of_stream\ndata: {}\n\n',
    ].join('')
}

type ApprovalPauseFixture = {
    approvalId: string
    toolCallId: string
    toolName: string
    toolInput: Record<string, unknown>
}

function approvalRequiredSse({
    approvalId,
    toolCallId,
    toolName,
    toolInput,
}: ApprovalPauseFixture): string {
    return `event: approval_required\ndata: ${JSON.stringify({
        approval_id: approvalId,
        tool_name: toolName,
        tool_input: toolInput,
        tool_call_id: toolCallId,
    })}\n\n`
}

function approvalPauseSse(fixture: ApprovalPauseFixture): string {
    const assistantMessage = {
        role: 'assistant',
        content: [
            {
                type: 'tool_use',
                id: fixture.toolCallId,
                name: fixture.toolName,
                input: fixture.toolInput,
            },
        ],
    }

    return [
        assistantStart(),
        sseMessage({
            type: 'content_block_start',
            index: 0,
            content_block: {
                type: 'tool_use',
                id: fixture.toolCallId,
                name: fixture.toolName,
                input: {},
            },
        }),
        sseMessage({
            type: 'content_block_delta',
            index: 0,
            delta: {
                type: 'input_json_delta',
                partial_json: JSON.stringify(fixture.toolInput),
            },
        }),
        sseMessage({ type: 'content_block_stop', index: 0 }),
        sseMessage({ type: 'message_stop' }),
        `event: save_message\ndata: ${JSON.stringify(assistantMessage)}\n\n`,
        approvalRequiredSse(fixture),
        'event: end_of_stream\ndata: Approval required\n\n',
    ].join('')
}

function delayedMessageIdFollowUpSse(): string {
    const firstToolUseId = 'toolu_delayed_message_id_first'
    const secondToolUseId = 'toolu_delayed_message_id_second'
    const secondAssistantStart = assistantStart()

    return [
        assistantStart(),
        ...assistantSearchToolEvents(
            0,
            firstToolUseId,
            'synthetic recent project status in:team-channel',
        ),
        searchToolResult(firstToolUseId),
        // Reproduce the production ordering that exposed stale second-assistant
        // stream handling: the next assistant response can begin before the
        // previous tool-result save id reaches the browser.
        secondAssistantStart,
        `event: message_id\ndata: ${ulid()}\n\n`,
        ...assistantSearchToolEvents(
            0,
            secondToolUseId,
            'synthetic stakeholder update in:team-channel',
        ),
        searchToolResult(secondToolUseId),
        `event: message_id\ndata: ${ulid()}\n\n`,
        finalAssistantTextSse(
            '## Synthetic Project Summary (Updated with Recent Information)\n\nThe final answer includes both recent status and stakeholder context.',
        ),
        'event: end_of_stream\ndata: {}\n\n',
    ].join('')
}

function mockedChatSse(finalMessageId: string): string {
    return [
        sseMessage({
            type: 'message_start',
            message: {
                id: 'msg_playwright_mock',
                type: 'message',
                role: 'assistant',
                content: [],
                model: 'playwright-model',
                stop_reason: null,
                stop_sequence: null,
                usage: { input_tokens: 1, output_tokens: 1 },
            },
        }),
        `event: message_id\ndata: ${finalMessageId}\n\n`,
        sseMessage({
            type: 'content_block_start',
            index: 0,
            content_block: { type: 'text', text: '' },
        }),
        sseMessage({
            type: 'content_block_delta',
            index: 0,
            delta: { type: 'text_delta', text: streamedMarkdown.slice(0, 80) },
        }),
        sseMessage({
            type: 'content_block_delta',
            index: 0,
            delta: { type: 'text_delta', text: streamedMarkdown.slice(80) },
        }),
        'event: end_of_stream\ndata: {}\n\n',
    ].join('')
}

async function seedChat(): Promise<SeededChat> {
    const sql = postgres(dbConfig)
    const suffix = crypto.randomUUID()
    const userId = ulid()
    const chatId = ulid()
    const userMessageId = ulid()
    const sessionToken = `playwright-session-${suffix}`
    const sessionId = crypto.createHash('sha256').update(sessionToken).digest('hex')
    const sessionKey = `session:${sessionId}`

    await sql.begin(async (tx) => {
        await tx`
            INSERT INTO users (id, email, role, is_active, auth_method, must_change_password)
            VALUES (${userId}, ${`${userId}@example.test`}, 'admin', true, 'magic_link', false)
        `
        await tx`
            INSERT INTO chats (id, user_id, title, is_starred, is_deleted)
            VALUES (${chatId}, ${userId}, 'Playwright streaming chat', false, false)
        `
        await tx`
            INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
            VALUES (
                ${userMessageId},
                ${chatId},
                NULL,
                1,
                ${tx.json({ role: 'user', content: 'What tools can you use?' })},
                'What tools can you use?'
            )
        `
    })
    await sql.end()

    const redis = createClient({ url: redisUrl })
    await redis.connect()
    await redis.setEx(
        sessionKey,
        60 * 10,
        JSON.stringify({ id: sessionId, userId, expiresAt: new Date(Date.now() + 60 * 10 * 1000) }),
    )
    await redis.disconnect()

    return { userId, chatId, userMessageId, sessionToken, sessionKey }
}

async function seedInterruptedToolCallChat(): Promise<
    SeededChat & { assistantMessageId: string; toolUseId: string }
> {
    const seeded = await seedChat()
    const sql = postgres(dbConfig)
    const assistantMessageId = ulid()
    const toolUseId = `toolu_interrupted_${ulid()}`

    await sql`
        INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
        VALUES (
            ${assistantMessageId},
            ${seeded.chatId},
            ${seeded.userMessageId},
            2,
            ${sql.json({
                role: 'assistant',
                content: [
                    {
                        type: 'tool_use',
                        id: toolUseId,
                        name: 'search',
                        input: { query: 'interrupted tool call', limit: 10 },
                    },
                ],
            })},
            NULL
        )
    `
    await sql.end()

    return { ...seeded, assistantMessageId, toolUseId }
}

async function seedChatFromTemplateFixture(
    fixturePath: URL | string = branchedTemplateFixture,
): Promise<SeededChat> {
    const sql = postgres(dbConfig)
    const suffix = crypto.randomUUID()
    const userId = ulid()
    const chatId = ulid()
    const sessionToken = `playwright-session-${suffix}`
    const sessionId = crypto.createHash('sha256').update(sessionToken).digest('hex')
    const sessionKey = `session:${sessionId}`
    const templateMessages = JSON.parse(
        await readFile(fixturePath, 'utf8'),
    ) as TemplateChatMessage[]
    const idMap = new Map(templateMessages.map((message) => [message.id, ulid()]))
    const userMessageId = idMap.get(templateMessages[0].id)!

    await sql.begin(async (tx) => {
        await tx`
            INSERT INTO users (id, email, role, is_active, auth_method, must_change_password)
            VALUES (${userId}, ${`${userId}@example.test`}, 'admin', true, 'magic_link', false)
        `
        await tx`
            INSERT INTO chats (id, user_id, title, is_starred, is_deleted)
            VALUES (${chatId}, ${userId}, 'Playwright branched streaming chat', false, false)
        `

        for (const message of templateMessages) {
            await tx`
                INSERT INTO chat_messages (
                    id,
                    chat_id,
                    parent_id,
                    message_seq_num,
                    message,
                    content_text,
                    created_at
                )
                VALUES (
                    ${idMap.get(message.id)!},
                    ${chatId},
                    ${message.parentId ? idMap.get(message.parentId)! : null},
                    ${message.messageSeqNum},
                    ${tx.json(message.message)},
                    ${message.contentText},
                    ${new Date(message.createdAt)}
                )
            `
        }
    })
    await sql.end()

    const redis = createClient({ url: redisUrl })
    await redis.connect()
    await redis.setEx(
        sessionKey,
        60 * 10,
        JSON.stringify({ id: sessionId, userId, expiresAt: new Date(Date.now() + 60 * 10 * 1000) }),
    )
    await redis.disconnect()

    return { userId, chatId, userMessageId, sessionToken, sessionKey }
}

async function seedCitationRenderingChat(): Promise<SeededCitationChat> {
    const seeded = await seedChatFromTemplateFixture(citationRenderingTemplateFixture)
    const sql = postgres(dbConfig)
    const [assistantMessage] = await sql<{ id: string }[]>`
        SELECT id FROM chat_messages
        WHERE chat_id = ${seeded.chatId} AND message_seq_num = 2
    `
    const [citationFreeMessage] = await sql<{ id: string }[]>`
        SELECT id FROM chat_messages
        WHERE chat_id = ${seeded.chatId} AND message_seq_num = 4
    `
    await sql.end()

    return {
        ...seeded,
        assistantMessageId: assistantMessage.id,
        citationFreeAssistantMessageId: citationFreeMessage.id,
    }
}

async function countMessagesContaining(
    chatId: string,
    role: 'user' | 'assistant',
    text: string,
): Promise<number> {
    const sql = postgres(dbConfig)
    const [row] = await sql<{ count: number }[]>`
        SELECT COUNT(*)::int AS count
        FROM chat_messages
        WHERE chat_id = ${chatId}
          AND message->>'role' = ${role}
          AND message::text LIKE ${`%${text}%`}
    `
    await sql.end()

    return row.count
}

async function cleanupChat(seeded: SeededChat | null): Promise<void> {
    if (!seeded) return

    const redis = createClient({ url: redisUrl })
    await redis.connect()
    await redis.del(
        seeded.sessionKey,
        `chat:runlock:${seeded.chatId}`,
        `chat:stream:${seeded.chatId}`,
        `chat:cancel:${seeded.chatId}`,
        `chat:steering:${seeded.chatId}`,
        `chat:steering-dedupe:${seeded.chatId}`,
    )
    await redis.disconnect()

    const sql = postgres(dbConfig)
    await sql.begin(async (tx) => {
        await tx`DELETE FROM chat_messages WHERE chat_id = ${seeded.chatId}`
        await tx`DELETE FROM chats WHERE id = ${seeded.chatId}`
        await tx`DELETE FROM users WHERE id = ${seeded.userId}`
    })
    await sql.end()
}

async function authenticate(page: Page, seeded: SeededChat): Promise<void> {
    await page.context().addCookies([
        {
            name: authSessionCookieName,
            value: seeded.sessionToken,
            domain: 'localhost',
            path: '/',
            httpOnly: true,
            sameSite: 'Lax',
            expires: Math.floor(Date.now() / 1000) + 60 * 10,
        },
    ])
}

/** Matches the chat's stream endpoint whatever resume offset its query carries. */
function chatStreamUrl(chatId: string): (url: URL) => boolean {
    return (url) => url.pathname === `/api/chat/${chatId}/stream`
}

const sseResponseHeaders = {
    'content-type': 'text/event-stream',
    'cache-control': 'no-cache',
    connection: 'keep-alive',
}

async function fulfillStreamStatus(
    page: Page,
    chatId: string,
    status: { running: boolean; pendingSteering?: boolean },
): Promise<void> {
    await page.route(`**/api/chat/${chatId}/stream/status`, async (route) => {
        await route.fulfill({
            status: 200,
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({
                active: status.running,
                running: status.running,
                resumable: status.running,
                pendingApproval: false,
                pendingOAuth: false,
                pendingSteering: status.pendingSteering ?? false,
            }),
        })
    })
}

async function insertAssistantMessage(
    chatId: string,
    messageId: string,
    parentId: string,
    text: string,
): Promise<void> {
    const sql = postgres(dbConfig)
    await sql`
        INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
        VALUES (
            ${messageId},
            ${chatId},
            ${parentId},
            2,
            ${sql.json({ role: 'assistant', content: [{ type: 'text', text }] })},
            ${text}
        )
    `
    await sql.end()
}

async function selectReplayFixture(page: Page, fixtureName: string): Promise<void> {
    await page.context().addCookies([
        {
            name: replayFixtureCookieName,
            value: fixtureName,
            domain: 'localhost',
            path: '/',
            httpOnly: true,
            sameSite: 'Lax',
            expires: Math.floor(Date.now() / 1000) + 60 * 10,
        },
    ])
}

test('chat page renders streamed assistant markdown from the SSE stream endpoint', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })

        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: {
                    'content-type': 'text/event-stream',
                    'cache-control': 'no-cache',
                    connection: 'keep-alive',
                },
                body: mockedChatSse(ulid()),
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)

        await expect(page.getByText('What tools can you use?')).toBeVisible()
        await page.getByRole('main').getByRole('textbox').fill('Please stream the tool list')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Please stream the tool list')).toBeVisible()
        await expect(
            page.getByText('Here are the tools I have available to call right now:'),
        ).toBeVisible()
        await expect(page.getByRole('heading', { name: 'Search & Retrieval' })).toBeVisible()
        await expect(page.getByText('search(query, limit, document_id?)')).toBeVisible()
        await expect(page.getByText('Read a document')).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('output-limit stream errors retain partial text and reconcile persisted tool state', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    const failedAssistantId = ulid()
    const expectedError =
        'The response reached the model’s output limit and was cut short. Ask it to continue or request a shorter answer.'
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        let streamRequests = 0
        let persistedMessageRefreshes = 0
        let failedMessageSeqNum: number | null = null
        let lastPostedUserMessageId = seeded.userMessageId
        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            if (route.request().method() !== 'POST') {
                if (streamRequests > 0) {
                    persistedMessageRefreshes += 1
                    return route.fulfill({ status: 503, body: 'Unexpected post-stream reload' })
                }
                return route.fallback()
            }

            const userMessageId = ulid()
            const requestBody = route.request().postDataJSON() as {
                content: string
                parentId?: string
            }
            const sql = postgres(dbConfig)
            await sql.begin(async (tx) => {
                const [sequence] = await tx<{ next_seq: number }[]>`
                    SELECT COALESCE(MAX(message_seq_num), 0)::int + 1 AS next_seq
                    FROM chat_messages
                    WHERE chat_id = ${seeded!.chatId}
                `
                await tx`
                    INSERT INTO chat_messages (
                        id, chat_id, parent_id, message_seq_num, message, content_text
                    ) VALUES (
                        ${userMessageId},
                        ${seeded!.chatId},
                        ${requestBody.parentId ?? null},
                        ${sequence.next_seq},
                        ${tx.json({ role: 'user', content: requestBody.content })},
                        ${requestBody.content}
                    )
                `
            })
            await sql.end()
            lastPostedUserMessageId = userMessageId
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: userMessageId }),
            })
        })
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            streamRequests += 1
            if (streamRequests > 1) {
                await route.fulfill({
                    status: 200,
                    headers: { 'content-type': 'text/event-stream' },
                    body: `${finalAssistantTextSse('Follow-up works.')}event: end_of_stream\ndata: {}\n\n`,
                })
                return
            }

            const sql = postgres(dbConfig)
            await sql.begin(async (tx) => {
                const [sequence] = await tx<{ next_seq: number }[]>`
                    SELECT COALESCE(MAX(message_seq_num), 0)::int + 1 AS next_seq
                    FROM chat_messages
                    WHERE chat_id = ${seeded!.chatId}
                `
                failedMessageSeqNum = sequence.next_seq
                await tx`
                    INSERT INTO chat_messages (
                        id, chat_id, parent_id, message_seq_num, message, content_text, error
                    ) VALUES (
                        ${failedAssistantId},
                        ${seeded!.chatId},
                        ${lastPostedUserMessageId},
                        ${sequence.next_seq},
                        ${tx.json({
                            role: 'assistant',
                            content: [{ type: 'text', text: 'Partial answer before truncation.' }],
                        })},
                        'Partial answer before truncation.',
                        ${tx.json({ message: expectedError })}
                    )
                `
            })
            await sql.end()

            const events = [
                sseMessage({
                    type: 'message_start',
                    message: {
                        id: failedAssistantId,
                        type: 'message',
                        role: 'assistant',
                        content: [],
                        model: 'playwright-model',
                        stop_reason: null,
                        stop_sequence: null,
                        usage: { input_tokens: 1, output_tokens: 1 },
                    },
                }),
                sseMessage({
                    type: 'content_block_start',
                    index: 0,
                    content_block: { type: 'text', text: '' },
                }),
                sseMessage({
                    type: 'content_block_delta',
                    index: 0,
                    delta: { type: 'text_delta', text: 'Partial answer before truncation.' },
                }),
                sseMessage({
                    type: 'content_block_start',
                    index: 1,
                    content_block: {
                        type: 'tool_use',
                        id: 'toolu_truncated_args',
                        name: 'search',
                        input: {},
                    },
                }),
                sseMessage({
                    type: 'content_block_delta',
                    index: 1,
                    delta: { type: 'input_json_delta', partial_json: '{"query":"cut' },
                }),
                `event: message_finalized\ndata: ${JSON.stringify({
                    id: failedAssistantId,
                    chat_id: seeded!.chatId,
                    parent_id: lastPostedUserMessageId,
                    message_seq_num: failedMessageSeqNum,
                    message: {
                        role: 'assistant',
                        content: [{ type: 'text', text: 'Partial answer before truncation.' }],
                    },
                    content_text: 'Partial answer before truncation.',
                    error: { message: expectedError },
                    created_at: new Date().toISOString(),
                })}\n\n`,
                `event: stream_error\ndata: ${JSON.stringify({ message: expectedError })}\n\n`,
            ].join('')
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'text/event-stream' },
                body: events,
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await expect(page.getByText('What tools can you use?')).toBeVisible()
        await page.getByRole('main').getByRole('textbox').fill('Generate a long answer')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Partial answer before truncation.')).toBeVisible()
        await expect(page.getByText(expectedError)).toBeVisible()
        await expect(page.getByText('Searching: missing query')).toHaveCount(0)
        expect(persistedMessageRefreshes).toBe(0)
        await expect(page.getByText(expectedError)).toBeVisible()
        await expect(page.locator('button[aria-label="Stop response"]')).toHaveCount(0)

        const input = page.getByRole('main').getByRole('textbox')
        await expect(input).toBeEnabled()
        await input.fill('Continue the answer')
        await page.keyboard.press('Enter')
        await expect(page.getByText('Follow-up works.')).toBeVisible()

        await page.reload()
        await expect(page.getByText('Partial answer before truncation.')).toBeVisible()
        await expect(page.getByText(expectedError)).toBeVisible()
        await expect(page.getByText('Searching: missing query')).toHaveCount(0)
    } finally {
        await cleanupChat(seeded)
    }
})

test('finalized assistant errors without message_start upsert the persisted bubble', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    const finalizedAssistantId = ulid()
    const expectedError = 'The provider failed before starting a response.'
    const fallbackError = 'The stream failed before a message could be persisted.'
    let lastPostedUserMessageId: string | null = null
    let streamRequests = 0
    let postStreamMessageGets = 0

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            if (route.request().method() !== 'POST') {
                if (streamRequests > 0) {
                    postStreamMessageGets += 1
                    return route.fulfill({ status: 503, body: 'Unexpected chat reload' })
                }
                return route.fallback()
            }

            const requestBody = route.request().postDataJSON() as {
                content: string
                parentId?: string
            }
            const messageId = ulid()
            const sql = postgres(dbConfig)
            await sql.begin(async (tx) => {
                const [sequence] = await tx<{ next_seq: number }[]>`
                    SELECT COALESCE(MAX(message_seq_num), 0)::int + 1 AS next_seq
                    FROM chat_messages
                    WHERE chat_id = ${seeded!.chatId}
                `
                await tx`
                    INSERT INTO chat_messages (
                        id, chat_id, parent_id, message_seq_num, message, content_text
                    ) VALUES (
                        ${messageId},
                        ${seeded!.chatId},
                        ${requestBody.parentId ?? seeded!.userMessageId},
                        ${sequence.next_seq},
                        ${tx.json({ role: 'user', content: requestBody.content })},
                        ${requestBody.content}
                    )
                `
            })
            await sql.end()
            lastPostedUserMessageId = messageId
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId }),
            })
        })
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            streamRequests += 1
            if (streamRequests > 1) {
                await route.fulfill({
                    status: 200,
                    headers: { 'content-type': 'text/event-stream' },
                    body: `event: stream_error\ndata: ${JSON.stringify({ message: fallbackError })}\n\n`,
                })
                return
            }

            const sql = postgres(dbConfig)
            let messageSeqNum = 0
            await sql.begin(async (tx) => {
                const [sequence] = await tx<{ next_seq: number }[]>`
                    SELECT COALESCE(MAX(message_seq_num), 0)::int + 1 AS next_seq
                    FROM chat_messages
                    WHERE chat_id = ${seeded!.chatId}
                `
                messageSeqNum = sequence.next_seq
                await tx`
                    INSERT INTO chat_messages (
                        id, chat_id, parent_id, message_seq_num, message, content_text, error
                    ) VALUES (
                        ${finalizedAssistantId},
                        ${seeded!.chatId},
                        ${lastPostedUserMessageId},
                        ${sequence.next_seq},
                        ${tx.json({
                            role: 'assistant',
                            content: [{ type: 'text', text: 'Persisted answer before failure.' }],
                        })},
                        'Persisted answer before failure.',
                        ${tx.json({ message: expectedError })}
                    )
                `
            })
            await sql.end()

            const finalizedEvent = `event: message_finalized\ndata: ${JSON.stringify({
                id: finalizedAssistantId,
                chat_id: seeded!.chatId,
                parent_id: lastPostedUserMessageId,
                message_seq_num: messageSeqNum,
                message: {
                    role: 'assistant',
                    content: [{ type: 'text', text: 'Persisted answer before failure.' }],
                },
                content_text: 'Persisted answer before failure.',
                error: { message: expectedError },
                created_at: '2026-01-01T00:00:00+00:00',
            })}\n\n`
            const streamErrorEvent = `event: stream_error\ndata: ${JSON.stringify({ message: expectedError })}\n\n`
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'text/event-stream' },
                body: finalizedEvent + streamErrorEvent,
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start a response')
        await page.keyboard.press('Enter')

        const finalizedBubble = page.getByTestId(`chat-message-${finalizedAssistantId}`)
        await expect(finalizedBubble.getByText('Persisted answer before failure.')).toBeVisible()
        await expect(finalizedBubble.getByText(expectedError)).toBeVisible()
        await expect(page.getByRole('main').getByRole('textbox')).toBeEnabled()
        expect(postStreamMessageGets).toBe(0)

        await page.reload()
        const reloadedBubble = page.getByTestId(`chat-message-${finalizedAssistantId}`)
        await expect(reloadedBubble.getByText('Persisted answer before failure.')).toBeVisible()
        await expect(reloadedBubble.getByText(expectedError)).toBeVisible()

        await page.getByRole('main').getByRole('textbox').fill('Try again')
        await page.keyboard.press('Enter')
        await expect(page.getByText(fallbackError)).toBeVisible()
        await expect(page.getByRole('main').getByRole('textbox')).toBeEnabled()
        expect(postStreamMessageGets).toBe(0)
    } finally {
        await cleanupChat(seeded)
    }
})

test('streaming write-file calls remain visible while they are running', async ({ page }) => {
    let seeded: SeededChat | null = null
    const fixtureName = `write-file-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)
        await writeFile(fixturePath, writeFileToolSse())

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Write a file')
        await page.keyboard.press('Enter')

        await expect(page.getByRole('button', { name: 'Writing' })).toBeVisible()
        await expect
            .poll(async () =>
                page
                    .getByTestId('chat-content')
                    .evaluate((element) =>
                        Number.parseFloat(getComputedStyle(element).paddingBottom),
                    ),
            )
            .toBeGreaterThan(0)
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('long agent runs fold older steps and show a waiting indicator between rounds', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    const fixtureName = `long-agent-run-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)
        await writeFile(fixturePath, longAgentRunSse())

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Run the long agent journey')
        await page.keyboard.press('Enter')

        // Once six rounds have completed, only the three latest steps stay
        // expanded; the older finished rows fold into "3 previous steps".
        const stepsTrigger = page.getByRole('button', { name: /3 previous steps/ })
        await expect(stepsTrigger).toBeVisible({ timeout: 20_000 })
        await expect(
            page.getByRole('button', { name: /Searched: round one query/ }),
        ).not.toBeVisible()
        await expect(
            page.getByRole('button', { name: /Searched: round three query/ }),
        ).not.toBeVisible()
        await expect(page.getByRole('button', { name: /Searched: round four query/ })).toBeVisible()
        await expect(page.getByRole('button', { name: /Searched: round six query/ })).toBeVisible()

        // In the gap after the last tool result, the shine/rotating-verb
        // indicator keeps the chat from looking frozen.
        await expect(page.getByTestId('thinking-indicator')).toBeVisible()

        // Expanding reveals the folded rows.
        await stepsTrigger.click()
        await expect(page.getByRole('button', { name: /Searched: round one query/ })).toBeVisible()

        // Once the final response completes, the timeline collapses into the
        // existing "Worked for X seconds" section instead.
        await expect(page.getByText('Synthetic final answer after six rounds.')).toBeVisible({
            timeout: 20_000,
        })
        const workedButton = page.getByRole('button', { name: /Worked for/ }).last()
        await expect(workedButton).toBeVisible({ timeout: 20_000 })
        await expect(page.getByRole('button', { name: /previous steps/ })).toHaveCount(0)
        await expect(page.getByTestId('thinking-indicator')).toHaveCount(0)
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('thinking blocks ahead of streamed tool calls keep the run rendering to its final answer', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    const fixtureName = `thinking-agent-run-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)
    const finalAnswer = 'Synthetic answer after two thinking rounds.'
    const pageErrors: Error[] = []
    page.on('pageerror', (pageError) => pageErrors.push(pageError))

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)
        await writeFile(fixturePath, thinkingAgentRunSse(finalAnswer))

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Search with extended thinking')
        await page.keyboard.press('Enter')

        await expect(page.getByText(finalAnswer)).toBeVisible({ timeout: 20_000 })
        const workedButton = page.getByRole('button', { name: /Worked for/ }).last()
        await expect(workedButton).toBeVisible()
        await workedButton.click()

        await expect(page.getByRole('button', { name: /Ran 4 searches/ })).toBeVisible()
        await expect(page.getByText(/missing query/i)).toHaveCount(0)
        expect(pageErrors).toEqual([])
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('chat preserves nested streamed Markdown nodes', async ({ page }) => {
    let seeded: SeededChat | null = null
    const fixtureName = `nested-markdown-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)
        await writeFile(fixturePath, nestedMarkdownSse())

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Stream nested Markdown')
        await page.keyboard.press('Enter')

        const nestedItem = page
            .locator('[data-testid^="chat-message-"]')
            .filter({ hasText: 'High-Quality Feedback Loops' })
            .last()
            .locator('ul ul > li')
        await expect(nestedItem).toContainText('The Hacker News audience is')
        await nestedItem.evaluate((item) => {
            const list = item.parentElement
            const text = item.querySelector<HTMLElement>('[data-omni-markdown-kind="text"]')
            const chunk = text?.firstElementChild
            if (!list || !text || !chunk) throw new Error('Nested Markdown nodes were not rendered')
            if (text.children.length !== 1) {
                throw new Error('The second Markdown chunk arrived before references were captured')
            }
            ;(
                window as Window & { nestedMarkdownRefs?: Record<string, Element> }
            ).nestedMarkdownRefs = {
                list,
                item,
                text,
                chunk,
            }
        })

        await expect(nestedItem).toContainText('notoriously technical')
        const result = await nestedItem.evaluate((item) => {
            const refs = (
                window as Window & {
                    nestedMarkdownRefs: Record<string, Element>
                }
            ).nestedMarkdownRefs
            const list = item.parentElement
            const text = item.querySelector<HTMLElement>('[data-omni-markdown-kind="text"]')
            const chunks = text ? Array.from(text.children) : []
            return {
                listPreserved: list === refs.list,
                itemPreserved: item === refs.item,
                textPreserved: text === refs.text,
                firstChunkPreserved: chunks[0] === refs.chunk,
                suffixFades: chunks[1]?.classList.contains('omni-streaming-chunk') ?? false,
            }
        })
        expect(result).toEqual({
            listPreserved: true,
            itemPreserved: true,
            textPreserved: true,
            firstChunkPreserved: true,
            suffixFades: true,
        })
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('chat renders citation chips and Sources drawer', async ({ page }) => {
    let seeded: SeededCitationChat | null = null
    try {
        seeded = await seedCitationRenderingChat()
        await authenticate(page, seeded)
        await page.setViewportSize({ width: 1280, height: 360 })

        await page.goto(`/chat/${seeded.chatId}`)

        const message = page.getByTestId(`chat-message-${seeded.assistantMessageId}`)
        await expect(message.getByText('A cited answer')).toBeVisible()
        await expect(message.getByText('It should stay inline')).toBeVisible()
        await expect(message.getByText('A cited bullet')).toBeVisible()
        await expect(message.getByText('A text-only bullet')).toBeVisible()

        // --- Inline chip labels appear ---
        await expect(message.getByText('Citation source', { exact: true }).first()).toBeVisible()
        await expect(message.getByText('Bullet citation source', { exact: true })).toBeVisible()
        await expect(message.getByText('Web Source Example', { exact: true })).toBeVisible()
        await expect(
            message.getByText('Google Doc Research', { exact: true }).first(),
        ).toBeVisible()
        await expect(message.getByText('Academic Paper', { exact: true })).toBeVisible()
        await expect(message.getByText('Web Search Title', { exact: true })).toBeVisible()
        await expect(message.getByText('Another Doc', { exact: true })).toBeVisible()

        // --- Paragraph/list structure preserved ---
        await expect
            .poll(async () =>
                message
                    .locator('p')
                    .first()
                    .evaluate((p) => p.textContent?.replace(/\s+/g, ' ').trim()),
            )
            .toBe('A cited answer Citation source. It should stay inline.')

        await expect
            .poll(async () =>
                message
                    .locator('li')
                    .nth(0)
                    .evaluate((li) => li.textContent?.replace(/\s+/g, ' ').trim()),
            )
            .toBe('A cited bullet Bullet citation source should also stay inline.')

        await expect
            .poll(async () =>
                message
                    .locator('li')
                    .nth(1)
                    .evaluate((li) => li.textContent?.replace(/\s+/g, ' ').trim()),
            )
            .toBe('A text-only bullet should also stay inline too.')

        await expect
            .poll(async () => message.evaluate((el) => (el.textContent ?? '').replace(/\s+/g, ' ')))
            .not.toMatch(/\[\d+\]/)

        // --- Navigable source link semantics ---
        const webLinkChip = message.locator('a[href="https://example.com/cited-web-page"]').first()
        await expect(webLinkChip).toBeVisible()
        await expect(webLinkChip).toHaveAttribute('target', '_blank')
        await expect(webLinkChip.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noreferrer/,
        )
        await expect(webLinkChip.evaluate((el) => el.relList?.toString() ?? '')).toMatch(/noopener/)
        await expect(webLinkChip).not.toHaveAttribute('role', 'button')
        await expect(message.getByRole('link', { name: 'Web Source Example' })).toBeVisible()

        // Non-navigable source is a button with role="button"
        const buttonChips = message.locator('button')
        const citationBtn = buttonChips.filter({ hasText: 'Citation source' }).first()
        await expect(citationBtn).toBeVisible()
        await expect(citationBtn).toHaveAttribute('type', 'button')
        await expect(citationBtn).toHaveAttribute('role', 'button')
        await expect(buttonChips.filter({ hasText: 'Web Source Example' })).toHaveCount(0)

        // Long title truncation
        const longChip = message
            .locator('button, a')
            .filter({ hasText: 'A Very Long Document Title' })
            .first()
        await expect(longChip).toBeVisible()
        const trunc = await longChip.evaluate((el) => {
            const span = el.querySelector('span.truncate')
            if (!span) return { truncated: false }
            return {
                truncated: span.scrollWidth > span.clientWidth,
                overflow: getComputedStyle(span).overflow,
                textOverflow: getComputedStyle(span).textOverflow,
            }
        })
        expect(trunc.truncated).toBe(true)
        expect(trunc.overflow).toBe('hidden')
        expect(trunc.textOverflow).toBe('ellipsis')

        // --- Two Google Doc chips (different excerpts from same doc index 6) ---
        const googleDocChips = buttonChips.filter({ hasText: 'Google Doc Research' })
        await expect(googleDocChips).toHaveCount(2)

        // First Google Doc chip hover shows its own snippet
        const hc = page.locator('[data-slot="hover-card-content"]:visible')
        const googleFirst = googleDocChips.first()
        await googleFirst.hover()
        await expect(hc.getByText('Google Doc Research key finding excerpt')).toBeVisible({
            timeout: 2000,
        })
        await expect(hc.getByText('Files', { exact: true })).toBeVisible()
        await expect(hc.getByText('Document excerpt')).toBeVisible()

        // Second Google Doc chip hover shows different snippet
        const googleSecond = googleDocChips.nth(1)
        await googleSecond.hover()
        await expect(hc.getByText('Second Google Doc excerpt in same source')).toBeVisible({
            timeout: 2000,
        })
        await expect(hc.getByText('Document excerpt')).toBeVisible()

        // Academic Paper hover shows Pages label in hover content
        const pageChip = message.getByRole('button', { name: 'Academic Paper', exact: true })
        await pageChip.hover()
        await expect(hc.getByText('Academic paper methodology section')).toBeVisible({
            timeout: 2000,
        })
        await expect(hc.getByText('Pages 3–5')).toBeVisible()

        // Another Doc (exact match — not "Another Document") hover
        const blockChip = message.getByRole('button', { name: 'Another Doc', exact: true })
        await blockChip.hover()
        await expect(hc.getByText('Content block excerpt text')).toBeVisible({ timeout: 2000 })
        await expect(hc.getByText('Document excerpt')).toBeVisible()

        // --- Web search result chip ---
        const webSearchChip = message
            .locator('a[href="https://web-search.example.com/result"]')
            .first()
        await expect(webSearchChip).toBeVisible()
        await expect(webSearchChip).toHaveAttribute('target', '_blank')
        await expect(webSearchChip.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noreferrer/,
        )
        await expect(webSearchChip.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noopener/,
        )
        await webSearchChip.hover()
        await expect(hc.getByText('Web search result excerpt')).toBeVisible({ timeout: 2000 })
        await expect(hc.getByText('Web', { exact: true })).toBeVisible()

        // --- Sources row: five chips, the rest behind "+4 more" ---
        const sourcesButton = message.getByRole('button', { name: /\+4 more/i })
        await expect(sourcesButton).toBeVisible()

        // --- Open drawer ---
        await sourcesButton.click()
        const drawer = page.locator('[data-slot="drawer-content"]')
        await expect(drawer).toBeVisible()

        await expect
            .poll(async () => {
                const box = await drawer.evaluate((el) => {
                    const r = el.getBoundingClientRect()
                    return { right: r.right, windowWidth: window.innerWidth }
                })
                return box.right
            })
            .toBeCloseTo(1280, 0)

        const drawerHeight = await drawer.evaluate((el) => el.getBoundingClientRect().height)
        expect(drawerHeight).toBeGreaterThan(300)

        await expect(drawer.getByRole('heading', { name: /sources/i })).toBeVisible()

        // Ordered deduped sources (fixture encounter order)
        const expectedTitles = [
            'Citation source',
            'Bullet citation source',
            'A Very Long Document Title That Should Visually Truncate When Displayed as an Inline Chip in the Chat Interface to Keep the Layout Clean',
            'Web Source Example',
            'Another Document',
            'Google Doc Research',
            'Academic Paper',
            'Web Search Title',
            'Another Doc',
        ]
        const titleElements = drawer.locator('[data-testid="drawer-source-title"]')
        await expect(titleElements).toHaveText(expectedTitles)

        await expect(drawer.getByText('Citation source', { exact: true })).toHaveCount(1)
        await expect(drawer.getByText('Duplicate: Citation source', { exact: true })).toHaveCount(0)

        await expect(titleElements.first()).toHaveTag('p')

        // Location labels: Document excerpt appears twice (char+block), Pages 3–5
        await expect(drawer.getByText('Document excerpt')).toHaveCount(2)
        await expect(drawer.getByText('Pages 3–5')).toHaveCount(1)

        // Scope location labels to their source cards
        const googleDocDrawerCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]').filter({
                hasText: /^Google Doc Research$/,
            }),
        })
        await expect(googleDocDrawerCard.getByText('Document excerpt')).toHaveCount(1)

        const anotherDocDrawerCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]').filter({
                hasText: /^Another Doc$/,
            }),
        })
        await expect(anotherDocDrawerCard.getByText('Document excerpt')).toHaveCount(1)

        const academicDrawerCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]').filter({
                hasText: /^Academic Paper$/,
            }),
        })
        await expect(academicDrawerCard.getByText('Pages 3–5')).toHaveCount(1)

        // Google Doc Research collapsed to one drawer entry
        await expect(drawer.getByText('Google Doc Research')).toHaveCount(1)

        // Scrollable
        const scrollContainer = drawer.locator('.overflow-y-auto')
        await expect(scrollContainer).toBeAttached()
        const scrollable = await scrollContainer.evaluate((el) => {
            return { scrollHeight: el.scrollHeight, clientHeight: el.clientHeight }
        })
        expect(scrollable.scrollHeight).toBeGreaterThan(scrollable.clientHeight)
        await scrollContainer.evaluate((el) => {
            el.scrollTop = 100
        })
        expect(await scrollContainer.evaluate((el) => el.scrollTop)).toBeGreaterThan(0)

        // Web drawer card — anchor with href, target, rel
        const webDrawerCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]', {
                hasText: 'Web Source Example',
            }),
        })
        await expect(webDrawerCard).toHaveTag('a')
        await expect(webDrawerCard).toHaveAttribute('href', 'https://example.com/cited-web-page')
        await expect(webDrawerCard).toHaveAttribute('target', '_blank')
        await expect(webDrawerCard.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noopener/,
        )

        // Non-http drawer source card is a div
        const nonHttpCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]', {
                hasText: 'Bullet citation source',
            }),
        })
        await expect(nonHttpCard).toHaveTag('div')

        // Web Search card — anchor with href, target
        const webSearchCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]').filter({
                hasText: /^Web Search Title$/,
            }),
        })
        await expect(webSearchCard).toHaveTag('a')
        await expect(webSearchCard).toHaveAttribute('href', 'https://web-search.example.com/result')
        await expect(webSearchCard).toHaveAttribute('target', '_blank')
        await expect(webSearchCard.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noreferrer/,
        )
        await expect(webSearchCard.evaluate((el) => el.relList?.toString() ?? '')).toMatch(
            /noopener/,
        )

        // Document drawer card is a div
        const docCard = drawer.locator('[data-testid="drawer-source"]').filter({
            has: page.locator('[data-testid="drawer-source-title"]').filter({
                hasText: /^Google Doc Research$/,
            }),
        })
        await expect(docCard).toHaveTag('div')

        // Close via Escape
        const triggerButtonText = await sourcesButton.textContent()
        await page.keyboard.press('Escape')
        await expect(drawer).not.toBeVisible()
        const focusedAfterEscape = await page.evaluate(() => document.activeElement?.textContent)
        expect(focusedAfterEscape).toContain(triggerButtonText?.trim())

        // Re-open and close via close button
        await page.getByRole('button', { name: /\+4 more/i }).click()
        await expect(drawer).toBeVisible()
        await drawer.locator('button').filter({ hasText: /close/i }).click()
        await expect(drawer).not.toBeVisible()
        const focusedAfterCloseBtn = await page.evaluate(() => document.activeElement?.textContent)
        expect(focusedAfterCloseBtn).toContain(triggerButtonText?.trim())

        // Re-open and close via overlay click
        await page.getByRole('button', { name: /\+4 more/i }).click()
        await expect(drawer).toBeVisible()
        const overlay = page.locator('[data-slot="drawer-overlay"]')
        await expect(overlay).toBeVisible()
        await overlay.click({ position: { x: 10, y: 10 } })
        await expect(drawer).not.toBeVisible()
        await expect(sourcesButton).toBeFocused()

        // --- Citation-free assistant message has no Sources trigger ---
        const noCitationMessage = page.getByTestId(
            `chat-message-${seeded.citationFreeAssistantMessageId}`,
        )
        await expect(
            noCitationMessage.getByText('Here is an answer with no citations at all.'),
        ).toBeVisible()
        await expect(noCitationMessage.getByRole('button', { name: /source/i })).toHaveCount(0)
    } finally {
        await cleanupChat(seeded)
    }
})

test('branched chat groups tool calls and collapses completed work', async ({ page }) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChatFromTemplateFixture()
        await authenticate(page, seeded)

        // Use the real messages and stream endpoints here. Playwright config points
        // the stream endpoint at the recorded SSE fixture for this regression flow.
        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Replay the failing stream')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Replay the failing stream')).toBeVisible()
        // Once the first tool block arrives it replaces the standalone thinking indicator.
        await expect(
            page.getByRole('button', { name: /Searching|Searched|Running|Ran/ }).first(),
        ).toBeVisible()

        await expect(page.getByRole('button', { name: /earlier steps?/ })).toHaveCount(0)
        const workedButton = page.getByRole('button', { name: /Worked for/ }).last()
        await expect(workedButton).toBeVisible({ timeout: 10_000 })
        await expect(
            page.getByText('The document appears to be in a binary format.', { exact: false }),
        ).toBeVisible()

        // The three searches emitted by the first model iteration become one row,
        // and their individual queries/results are available on expansion.
        await workedButton.click()
        await expect(page.getByRole('button', { name: /Read: Nepanagar/ })).toBeVisible()
        const groupedSearchButton = page.getByRole('button', { name: /Ran 3 searches/ })
        await expect(groupedSearchButton).toBeVisible()
        await groupedSearchButton.click()
        await expect(page.getByText('Nepanagar NEPA mill township')).toBeVisible()
        await expect(
            page.getByText('National Environment Protection Authority', { exact: true }),
        ).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('branched chat keeps the second streamed assistant response on delayed tool-result id', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChatFromTemplateFixture()
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })

        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: {
                    'content-type': 'text/event-stream',
                    'cache-control': 'no-cache',
                    connection: 'keep-alive',
                },
                body: delayedMessageIdFollowUpSse(),
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page
            .getByRole('main')
            .getByRole('textbox')
            .fill(
                'ok great, can you do just one or two more searches to gather the most current information',
            )
        await page.keyboard.press('Enter')

        const workedButton = page.getByRole('button', { name: /Worked for/ }).last()
        await expect(workedButton).toBeVisible()
        await workedButton.click()
        await expect(
            page.getByRole('button', {
                name: /Searched: synthetic recent project status in:team-channel/,
            }),
        ).toBeVisible()
        await expect(
            page.getByRole('button', {
                name: /Searched: synthetic stakeholder update in:team-channel/,
            }),
        ).toBeVisible()
        await expect(
            page.getByRole('heading', {
                name: 'Synthetic Project Summary (Updated with Recent Information)',
            }),
        ).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat reconnects after a dropped stream connection', async ({ page }) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })
        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: false,
                    running: false,
                    resumable: false,
                    pendingApproval: false,
                    pendingOAuth: false,
                }),
            })
        })

        let streamRequests = 0
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            streamRequests += 1
            if (streamRequests === 1) {
                await route.abort('failed')
                return
            }
            await route.fulfill({
                status: 200,
                headers: {
                    'content-type': 'text/event-stream',
                    'cache-control': 'no-cache',
                    connection: 'keep-alive',
                },
                body: `${finalAssistantTextSse('Recovered after reconnecting to the active stream.')}
event: end_of_stream
data: {}

`,
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start a stream that drops')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Start a stream that drops')).toBeVisible()
        await expect(
            page.getByText('Recovered after reconnecting to the active stream.'),
        ).toBeVisible({
            timeout: 10_000,
        })
        expect(streamRequests).toBeGreaterThanOrEqual(2)
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat resumes the run from its start when a connection drops before any event id', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        const chatId = seeded.chatId
        await authenticate(page, seeded)
        await fulfillStreamStatus(page, chatId, { running: false })
        await page.route(`**/api/chat/${chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })

        const streamQueries: string[] = []
        await page.route(chatStreamUrl(chatId), async (route) => {
            streamQueries.push(new URL(route.request().url()).search)
            if (streamQueries.length === 1) {
                // The run started, but only an id-less heartbeat arrived before the drop.
                await route.fulfill({
                    status: 200,
                    headers: sseResponseHeaders,
                    body: 'event: heartbeat\ndata: {}\n\n',
                })
                return
            }
            await route.fulfill({
                status: 200,
                headers: sseResponseHeaders,
                body: `${finalAssistantTextSse('Replayed from the start of the run.')}event: end_of_stream\ndata: {}\n\n`,
            })
        })

        await page.goto(`/chat/${chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start a run that drops early')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Replayed from the start of the run.')).toBeVisible({
            timeout: 10_000,
        })
        expect(streamQueries).toEqual(['', '?last_event_id=0'])
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat shows the saved answer when a dropped run can no longer be resumed', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        const chatId = seeded.chatId
        const userMessageId = seeded.userMessageId
        const assistantMessageId = ulid()
        const partialText = 'Partial answer before the connection dropped.'
        const savedText = 'Complete answer saved while the browser was away.'
        await authenticate(page, seeded)
        await fulfillStreamStatus(page, chatId, { running: true })

        const streamQueries: string[] = []
        await page.route(chatStreamUrl(chatId), async (route) => {
            streamQueries.push(new URL(route.request().url()).search)
            if (streamQueries.length === 1) {
                await route.fulfill({
                    status: 200,
                    headers: sseResponseHeaders,
                    body: [
                        `id: 1-0\n${sseMessage({
                            type: 'message_start',
                            message: {
                                id: assistantMessageId,
                                type: 'message',
                                role: 'assistant',
                                content: [],
                                model: 'playwright-model',
                                stop_reason: null,
                                stop_sequence: null,
                                usage: { input_tokens: 1, output_tokens: 1 },
                            },
                        })}`,
                        `id: 1-1\n${sseMessage({
                            type: 'content_block_start',
                            index: 0,
                            content_block: { type: 'text', text: '' },
                        })}`,
                        `id: 1-2\n${sseMessage({
                            type: 'content_block_delta',
                            index: 0,
                            delta: { type: 'text_delta', text: partialText },
                        })}`,
                    ].join(''),
                })
                return
            }
            // The run finished and its buffer expired before the browser came back.
            await insertAssistantMessage(chatId, assistantMessageId, userMessageId, savedText)
            await route.fulfill({
                status: 200,
                headers: sseResponseHeaders,
                body: 'event: not_resumable\ndata: \n\n',
            })
        })

        await page.goto(`/chat/${chatId}`)

        await expect(page.getByText(savedText)).toBeVisible({ timeout: 15_000 })
        await expect(page.getByText(partialText)).toHaveCount(0)
        await expect(page.locator('button[aria-label="Stop response"]')).toHaveCount(0)
        expect(streamQueries).toEqual(['?last_event_id=0', '?last_event_id=1-2'])
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat shows the saved answer instead of an error when the run had already finished', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        const chatId = seeded.chatId
        const userMessageId = seeded.userMessageId
        const savedText = 'Answer a queued follow-up run already saved.'
        await authenticate(page, seeded)
        // A queued follow-up looks pending, so the page asks omni-ai to answer;
        // by then the run has consumed it and saved its reply.
        await fulfillStreamStatus(page, chatId, { running: false, pendingSteering: true })

        await page.route(chatStreamUrl(chatId), async (route) => {
            await insertAssistantMessage(chatId, ulid(), userMessageId, savedText)
            await route.fulfill({
                status: 200,
                headers: sseResponseHeaders,
                body: `event: end_of_stream\ndata: ${JSON.stringify({
                    reason: 'no_new_message',
                    message: 'No new user message to process.',
                })}\n\n`,
            })
        })

        await page.goto(`/chat/${chatId}`)

        await expect(page.getByText(savedText)).toBeVisible({ timeout: 10_000 })
        await expect(page.getByText('Failed to generate response. Please try again.')).toHaveCount(
            0,
        )
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat inserts failed tool result before a user reply after interrupted tool call', async ({
    page,
}) => {
    let seeded: (SeededChat & { assistantMessageId: string; toolUseId: string }) | null = null
    try {
        seeded = await seedInterruptedToolCallChat()
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: false,
                    running: false,
                    resumable: false,
                    pendingApproval: false,
                    pendingOAuth: false,
                }),
            })
        })
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: {
                    'content-type': 'text/event-stream',
                    'cache-control': 'no-cache',
                    connection: 'keep-alive',
                },
                body: 'event: end_of_stream\ndata: Stream ended\n\n',
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Please continue after failure')
        await page.keyboard.press('Enter')
        // The composer still holds the text until the send succeeds, so the
        // rows are awaited rather than the text.
        const chatId = seeded.chatId
        const sql = postgres(dbConfig)
        let rows: InterruptedToolRepairRow[] = []
        try {
            await expect
                .poll(async () => {
                    rows = await sql<InterruptedToolRepairRow[]>`
                        SELECT id, parent_id, message_seq_num, message
                        FROM chat_messages
                        WHERE chat_id = ${chatId}
                        ORDER BY message_seq_num
                    `
                    return rows.length
                })
                .toBe(4)
        } finally {
            await sql.end()
        }

        const repairMessage = rows[2]
        const followUpMessage = rows[3]
        const repairPayload = repairMessage.message as InterruptedToolResultMessage
        const followUpPayload = followUpMessage.message as TextUserMessage

        expect(repairMessage.parent_id).toBe(seeded.assistantMessageId)
        expect(repairPayload.role).toBe('user')
        expect(repairPayload.content).toEqual([
            expect.objectContaining({
                type: 'tool_result',
                tool_use_id: seeded.toolUseId,
                is_error: true,
            }),
        ])
        expect(repairPayload.content[0].content[0].text).toContain(
            'previous response was interrupted',
        )
        expect(followUpMessage.parent_id).toBe(repairMessage.id)
        expect(followUpPayload).toEqual({
            role: 'user',
            content: 'Please continue after failure',
        })
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat keeps prior messages visible when reloaded during an active stream', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    const fixtureName = `reload-active-stream-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)
    try {
        seeded = await seedChat()
        const historicAssistantId = ulid()
        const sql = postgres(dbConfig)
        await sql`
            INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
            VALUES (
                ${historicAssistantId},
                ${seeded.chatId},
                ${seeded.userMessageId},
                2,
                ${sql.json({
                    role: 'assistant',
                    content: [{ type: 'text', text: 'Historical assistant answer before reload.' }],
                })},
                'Historical assistant answer before reload.'
            )
        `
        await sql.end()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)

        await writeFile(
            fixturePath,
            `${finalAssistantTextSse('Recovered assistant response after reload.')}${Array.from(
                { length: 500 },
                () => 'event: heartbeat\ndata: {}\n\n',
            ).join('')}event: end_of_stream\ndata: Stream ended\n\n`,
        )

        let streamActive = false
        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: streamActive,
                    running: streamActive,
                    resumable: false,
                    pendingApproval: false,
                    pendingOAuth: false,
                }),
            })
        })

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            const requestBody = (await route.request().postDataJSON()) as {
                content: string
                parentId?: string
            }
            const messageId = ulid()
            const sql = postgres(dbConfig)
            await sql`
                INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
                VALUES (
                    ${messageId},
                    ${seeded.chatId},
                    ${requestBody.parentId ?? null},
                    3,
                    ${sql.json({ role: 'user', content: requestBody.content })},
                    ${requestBody.content}
                )
            `
            await sql.end()
            streamActive = true
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId }),
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await expect(page.getByText('What tools can you use?')).toBeVisible()
        await expect(page.getByText('Historical assistant answer before reload.')).toBeVisible()

        const textbox = page.getByRole('main').getByRole('textbox')
        await textbox.fill('Reload this stream mid-flight')
        await page.keyboard.press('Enter')
        await expect(page.getByText('Reload this stream mid-flight')).toBeVisible()
        await expect(page.getByText('Recovered assistant response after reload.')).toBeVisible()

        await page.reload({ waitUntil: 'domcontentloaded' })
        await expect(page.getByText('Recovered assistant response after reload.')).toBeVisible()

        await expect(page.getByText('What tools can you use?')).toBeVisible()
        await expect(page.getByText('Historical assistant answer before reload.')).toBeVisible()
        await expect(page.getByText('Reload this stream mid-flight')).toBeVisible()
        await expect(page.locator('button[aria-label="Stop response"]')).toBeVisible()

        streamActive = false
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('chat keeps compaction indicator visible after reload during compaction', async ({ page }) => {
    let seeded: SeededChat | null = null
    const fixtureName = `reload-compaction-stream-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)

    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)
        await writeFile(
            fixturePath,
            ['event: compaction_start\ndata: {}\n\n', 'event: test_sleep\ndata: 15000\n\n'].join(
                '',
            ),
        )

        let streamActive = false
        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: streamActive,
                    running: streamActive,
                    resumable: false,
                    pendingApproval: false,
                    pendingOAuth: false,
                }),
            })
        })

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            const requestBody = (await route.request().postDataJSON()) as {
                content: string
                parentId?: string
            }
            const messageId = ulid()
            const sql = postgres(dbConfig)
            await sql`
                INSERT INTO chat_messages (id, chat_id, parent_id, message_seq_num, message, content_text)
                VALUES (
                    ${messageId},
                    ${seeded!.chatId},
                    ${requestBody.parentId ?? null},
                    2,
                    ${sql.json({ role: 'user', content: requestBody.content })},
                    ${requestBody.content}
                )
            `
            await sql.end()
            streamActive = true
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId }),
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Reload during compaction')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Reload during compaction')).toBeVisible()
        await expect(page.getByText('Summarizing conversation...')).toBeVisible()

        await page.reload({ waitUntil: 'domcontentloaded' })

        await expect(page.getByText('What tools can you use?')).toBeVisible()
        await expect(page.getByText('Reload during compaction')).toBeVisible()
        await expect(page.getByText('Summarizing conversation...')).toBeVisible()
        await expect(page.locator('button[aria-label="Stop response"]')).toBeVisible()
        streamActive = false
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('approval card can be approved after reload', async ({ page }) => {
    let seeded: SeededChat | null = null
    const fixtureName = `approval-reload-${ulid()}.sse`
    const fixturePath = new URL(`./fixtures/${fixtureName}`, import.meta.url)
    const approvalFixture: ApprovalPauseFixture = {
        approvalId: ulid(),
        toolCallId: `call_${ulid()}`,
        toolName: 'google_drive__google_workspace_call',
        toolInput: {
            service: 'sheets',
            resource: 'spreadsheets.values',
            method: 'update',
            params: { spreadsheetId: 'spreadsheet-1', range: 'Sheet1!A1:B2' },
            body: {
                values: [
                    ['Asset', 'Risk'],
                    ['Debt', 'Low'],
                ],
            },
        },
    }

    try {
        seeded = await seedChatFromTemplateFixture()
        const sql = postgres(dbConfig)
        await sql`
            INSERT INTO tool_approvals (id, chat_id, user_id, tool_name, tool_input)
            VALUES (
                ${approvalFixture.approvalId},
                ${seeded.chatId},
                ${seeded.userId},
                ${approvalFixture.toolName},
                ${sql.json(approvalFixture.toolInput)}
            )
        `
        await sql.end()
        await authenticate(page, seeded)
        await selectReplayFixture(page, fixtureName)

        await writeFile(fixturePath, approvalPauseSse(approvalFixture))

        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: true,
                    running: false,
                    resumable: false,
                    pendingApproval: true,
                    pendingOAuth: false,
                }),
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Trigger an approval')
        await page.keyboard.press('Enter')

        await expect(page.getByTestId('tool-approval')).toBeVisible()
        await expect(page.getByRole('button', { name: 'Approve', exact: true })).toBeVisible()

        await writeFile(
            fixturePath,
            [
                approvalRequiredSse(approvalFixture),
                'event: end_of_stream\ndata: Approval required\n\n',
            ].join(''),
        )
        await page.reload({ waitUntil: 'domcontentloaded' })

        await expect(page.getByTestId('tool-approval')).toBeVisible()
        const approveButton = page.getByRole('button', { name: 'Approve', exact: true })
        await expect(approveButton).toBeVisible()

        await writeFile(
            fixturePath,
            `${finalAssistantTextSse('Approved action completed after reload.')}event: end_of_stream\ndata: {}\n\n`,
        )
        await Promise.all([
            page.waitForResponse(
                (response) =>
                    response.url().includes(`/api/chat/${seeded!.chatId}/approve`) &&
                    response.status() === 200,
            ),
            approveButton.click(),
        ])

        await expect(page.getByTestId('tool-approval')).toHaveCount(0)
    } finally {
        await unlink(fixturePath).catch(() => undefined)
        await cleanupChat(seeded)
    }
})

test('chat reconnects instead of sending a new message while a response is active', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        let statusRequests = 0
        await page.route(`**/api/chat/${seeded.chatId}/stream/status`, async (route) => {
            statusRequests += 1
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    active: statusRequests > 1,
                    running: statusRequests > 1,
                    resumable: false,
                    pendingApproval: false,
                    pendingOAuth: false,
                }),
            })
        })

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 409,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    error: 'A response is still in progress for this chat.',
                    streamActive: true,
                }),
            })
        })

        await page.route(chatStreamUrl(seeded.chatId), async (route) => {
            await route.fulfill({
                status: 200,
                headers: {
                    'content-type': 'text/event-stream',
                    'cache-control': 'no-cache',
                    connection: 'keep-alive',
                },
                body: `${finalAssistantTextSse('Continued the prior response after reconnect.')}
event: end_of_stream
data: {}

`,
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await expect.poll(() => statusRequests).toBe(1)

        const textbox = page.getByRole('main').getByRole('textbox')
        await textbox.fill('Do not send this while the prior response is active')
        await page.keyboard.press('Enter')

        await expect(
            page.getByText('The previous response is still in progress. Reconnecting to it now.'),
        ).toBeVisible()
        await expect(textbox).toContainText('Do not send this while the prior response is active')
        await expect(page.getByText('Continued the prior response after reconnect.')).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat renders a sanitized captured stream with incrementally replayed markdown', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChatFromTemplateFixture(capturedSearchesTemplateFixture)
        await authenticate(page, seeded)
        await selectReplayFixture(page, 'captured-searches-stream.sse')

        await page.goto(`/chat/${seeded.chatId}`)
        await page
            .getByRole('main')
            .getByRole('textbox')
            .fill('Replay the synthetic stale markdown stream')
        await page.keyboard.press('Enter')

        await expect(
            page.getByText("The searches aren't returning additional details"),
        ).toBeVisible({ timeout: 30_000 })
        await expect(page.getByText('organizational challenges at SyntheticCo/Acme')).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('chat renders a captured stream from a seeded chat fixture', async ({ page }) => {
    test.skip(
        !capturedSeedChatPath ||
            !capturedExpectedText ||
            !capturedSubmitText ||
            !process.env.OMNI_TEST_CHAT_STREAM_REPLAY_PATH,
        'Set OMNI_CAPTURE_SEED_CHAT_PATH, OMNI_CAPTURE_SUBMIT_TEXT, OMNI_CAPTURE_EXPECT_TEXT, and OMNI_TEST_CHAT_STREAM_REPLAY_PATH to run this capture replay test.',
    )

    let seeded: SeededChat | null = null
    try {
        seeded = await seedChatFromTemplateFixture(capturedSeedChatPath!)
        await authenticate(page, seeded)

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill(capturedSubmitText!)
        await page.keyboard.press('Enter')

        await expect(page.getByText(capturedExpectedText!)).toBeVisible({ timeout: 30_000 })
    } finally {
        await cleanupChat(seeded)
    }
})

test('messages submitted during an active run render as queued', async ({ page }) => {
    let seeded: SeededChat | null = null
    const redis = createClient({ url: redisUrl })
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await page.goto(`/chat/${seeded.chatId}`)

        await redis.connect()
        await redis.set(`chat:runlock:${seeded.chatId}`, 'open')

        const textbox = page.getByRole('main').getByRole('textbox')
        await textbox.fill('Queued while the response is running')
        await page.keyboard.press('Enter')

        const queuedMessage = page.getByTestId(/^queued-chat-message-/)
        await expect(queuedMessage).toBeVisible()
        await expect(queuedMessage).toContainText('Queued')
        await expect(page.getByText('Queued while the response is running')).toBeVisible()
    } finally {
        if (redis.isOpen) await redis.disconnect()
        await cleanupChat(seeded)
    }
})

test('Escape stops a streaming response', async ({ page }) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, 'cancel-partial-stream.sse')

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start a response to stop')
        await page.keyboard.press('Enter')
        await expect(page.getByText('Partial answer before stop.')).toBeVisible()

        const stopButton = page.locator('button[aria-label="Stop response"]')
        await expect(stopButton).toBeVisible()
        await page.keyboard.press('Escape')
        await expect(stopButton).not.toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('stopping a partial assistant stream allows a follow-up message to be submitted', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, 'cancel-partial-stream.sse')

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start the partial stream')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Start the partial stream')).toBeVisible()
        await expect(page.getByText('Partial answer before stop.')).toBeVisible()

        const stopButton = page.locator('button[aria-label="Stop response"]')
        await expect(stopButton).toBeVisible()
        await stopButton.click()
        await expect(stopButton).not.toBeVisible()

        const textbox = page.getByRole('main').getByRole('textbox')
        await textbox.fill('Follow-up after stop')
        await page.keyboard.press('Enter')

        await expect
            .poll(() => countMessagesContaining(seeded!.chatId, 'user', 'Follow-up after stop'), {
                message: 'follow-up user message should be persisted after stopping',
            })
            .toBe(1)
    } finally {
        await cleanupChat(seeded)
    }
})

test('stopping a partial assistant stream persists the partial content across reload', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)
        await selectReplayFixture(page, 'cancel-partial-stream.sse')

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('Start a persisted partial stream')
        await page.keyboard.press('Enter')

        await expect(page.getByText('Partial answer before stop.')).toBeVisible()

        const stopButton = page.locator('button[aria-label="Stop response"]')
        await expect(stopButton).toBeVisible()
        await stopButton.click()
        await expect(stopButton).not.toBeVisible()

        await expect
            .poll(
                () =>
                    countMessagesContaining(
                        seeded!.chatId,
                        'assistant',
                        'Partial answer before stop.',
                    ),
                { message: 'partial assistant content should be persisted to chat_messages' },
            )
            .toBe(1)

        await page.reload()
        await expect(page.getByText('Partial answer before stop.')).toBeVisible()
    } finally {
        await cleanupChat(seeded)
    }
})

test('stop button during streaming resets state so the input is ready for a new message', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    try {
        seeded = await seedChat()
        await authenticate(page, seeded)

        let messagePosts = 0
        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            messagePosts += 1
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })

        let resolveFirstStream!: () => void
        const firstStreamUnblocked = new Promise<void>((resolve) => {
            resolveFirstStream = resolve
        })
        let streamRequests = 0
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            streamRequests += 1
            if (streamRequests === 1) {
                await firstStreamUnblocked
                await route.fulfill({
                    status: 200,
                    headers: { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' },
                    body: 'event: end_of_stream\ndata: Stream stopped\n\n',
                })
                return
            }
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' },
                body: `${finalAssistantTextSse('Follow-up response after stop.')}
event: end_of_stream
data: Stream ended

`,
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('What tools can you use?')
        await page.keyboard.press('Enter')

        // Stop button (rounded-full) appears while the stream is pending
        const stopButton = page.locator('button[aria-label="Stop response"]')
        await expect(stopButton).toBeVisible()
        await stopButton.click()
        resolveFirstStream()

        // After stopping, the stop button is gone, no empty-response error is shown,
        // and the next message is submitted instead of being treated as an active stream.
        await expect(stopButton).not.toBeVisible()
        await expect(
            page.getByText('Failed to generate response. Please try again.'),
        ).not.toBeVisible()
        const textbox = page.getByRole('main').getByRole('textbox')
        await textbox.fill('Follow-up question')
        await expect(page.locator('.omni-composer-send')).not.toBeDisabled()
        await page.keyboard.press('Enter')

        await expect(page.getByText('Follow-up response after stop.')).toBeVisible()
        expect(messagePosts).toBe(2)
    } finally {
        await cleanupChat(seeded)
    }
})

test('navigating to a different chat while streaming cleans up the stream state', async ({
    page,
}) => {
    let seeded: SeededChat | null = null
    let chat2Id: string | null = null
    const sql = postgres(dbConfig)
    try {
        seeded = await seedChat()
        chat2Id = ulid()
        await sql`
            INSERT INTO chats (id, user_id, title, is_starred, is_deleted)
            VALUES (${chat2Id}, ${seeded.userId}, 'Playwright second chat', false, false)
        `
        await authenticate(page, seeded)

        await page.route(`**/api/chat/${seeded.chatId}/messages`, async (route) => {
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ messageId: ulid() }),
            })
        })

        let resolveStream!: () => void
        const streamUnblocked = new Promise<void>((resolve) => {
            resolveStream = resolve
        })
        await page.route(`**/api/chat/${seeded.chatId}/stream`, async (route) => {
            await streamUnblocked
            await route.fulfill({
                status: 200,
                headers: { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' },
                body: '',
            })
        })

        await page.goto(`/chat/${seeded.chatId}`)
        await page.getByRole('main').getByRole('textbox').fill('What tools can you use?')
        await page.keyboard.press('Enter')

        // Streaming is active on chat 1
        await expect(page.locator('button[aria-label="Stop response"]')).toBeVisible()

        // Navigate to chat 2 while streaming is in progress
        await page.goto(`/chat/${chat2Id}`)
        resolveStream()

        // Chat 2 must not inherit the streaming state from chat 1
        await expect(page.locator('button[aria-label="Stop response"]')).not.toBeVisible()
        await expect(page.getByRole('main').getByRole('textbox')).toBeEditable()
    } finally {
        await sql`DELETE FROM chats WHERE id = ${chat2Id}`.catch(() => {})
        await sql.end()
        await cleanupChat(seeded)
    }
})

// Runs the chat, approval and document routes against Postgres and checks what a listener receives.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'
import type { OmniEvents } from './events'
import type { OmniServerExtension } from './types'

const { extensions } = vi.hoisted(() => ({ extensions: [] as OmniServerExtension[] }))

vi.mock('./registry', () => ({ serverExtensions: extensions }))
vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/limits', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    enforceLimit: vi.fn(async () => null),
}))

const MARKER = 'SECRET-content-9c1e'
const NAMES = ['chat.created', 'chat.deleted', 'document.opened', 'toolApproval.decided'] as const
type Name = (typeof NAMES)[number]

const emitted: { name: Name; payload: OmniEvents[Name] }[] = []

const capture: OmniServerExtension = {
    id: 'capture',
    onAwaited: Object.fromEntries(
        NAMES.map((name) => [
            name,
            (payload: OmniEvents[Name]) => {
                emitted.push({ name, payload })
            },
        ]),
    ),
}

const owner = { id: ulid(), email: 'owner@example.com', role: 'user', isActive: true }
const other = { id: ulid(), email: 'other@example.com', role: 'user', isActive: true }
const actor = { type: 'user', id: owner.id, email: owner.email }

// Stands in for the searcher.
let searcher: () => Response = () => Response.json({ results: [] })

function found(sourceType: string): () => Response {
    return () =>
        Response.json({
            results: [
                {
                    document: {
                        id: 'doc-1',
                        source_id: 'source-1',
                        title: MARKER,
                        url: `https://mail.test/${MARKER}`,
                        content_type: 'text/plain',
                    },
                    highlights: [MARKER],
                    match_type: 'full_content',
                    source_type: sourceType,
                },
            ],
        })
}

interface EventOptions {
    json?: unknown
    params?: Record<string, string>
    user?: typeof owner
    allowedSources?: string[]
}

/** A request event with only what the handlers under test read. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function request(options: EventOptions = {}): any {
    const url = new URL('http://omni.test/x')
    const logger = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() }
    return {
        request: new Request(url, {
            method: 'POST',
            body: JSON.stringify(options.json ?? {}),
            headers: { 'content-type': 'application/json' },
        }),
        url,
        params: options.params ?? {},
        locals: {
            user: options.user ?? owner,
            requestId: 'req-1',
            apiKeyAllowedSources: options.allowedSources,
            logger: { child: () => logger },
        },
        getClientAddress: () => '10.0.0.1',
        fetch: async () => searcher(),
    }
}

async function emittedBy(run: () => unknown) {
    emitted.length = 0
    try {
        await run()
    } catch (error) {
        if (!(typeof error === 'object' && error !== null && 'status' in error)) throw error
    }
    expect(JSON.stringify(emitted)).not.toContain(MARKER)
    return [...emitted]
}

async function insertAgent(userId: string) {
    const [agent] = await getTestDb()
        .insert(schema.agents)
        .values({
            id: ulid(),
            userId,
            name: MARKER,
            instructions: MARKER,
            scheduleType: 'interval',
            scheduleValue: '60',
        })
        .returning()
    return agent
}

beforeAll(async () => {
    await startTestDb()
    await getTestDb()
        .insert(schema.user)
        .values([owner, other].map(({ id, email }) => ({ id, email, passwordHash: 'x' })))
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(() => {
    extensions.length = 0
    extensions.push(capture)
})

describe('chats', () => {
    it('reports a chat once when it is created and once when it is deleted', async () => {
        const { POST } = await import('../../../routes/api/chat/+server')
        const { DELETE } = await import('../../../routes/api/chat/[chatId]/+server')

        let chatId = ''
        const created = await emittedBy(async () => {
            chatId = (await (await POST(request())).json()).chatId
        })
        expect(created).toMatchObject([
            {
                name: 'chat.created',
                payload: { actor, ip: '10.0.0.1', chatId, projectId: null, agentId: null },
            },
        ])

        const params = { chatId }
        expect(await emittedBy(() => DELETE(request({ params, user: other })))).toEqual([])
        expect(await emittedBy(() => DELETE(request({ params })))).toMatchObject([
            { name: 'chat.deleted', payload: { actor, chatId } },
        ])
        expect(await emittedBy(() => DELETE(request({ params })))).toEqual([])
        expect(await emittedBy(() => DELETE(request({ params: { chatId: ulid() } })))).toEqual([])
    })

    it('reports a chat started with an agent, and nothing when access is refused', async () => {
        const { POST } = await import('../../../routes/api/agents/[agentId]/chat/+server')
        const agent = await insertAgent(owner.id)
        const params = { agentId: agent.id }

        expect(await emittedBy(() => POST(request({ params })))).toMatchObject([
            { name: 'chat.created', payload: { agentId: agent.id, projectId: null } },
        ])
        expect(await emittedBy(() => POST(request({ params, user: other })))).toEqual([])
    })
})

describe('documents', () => {
    const params = { id: 'doc-1' }

    it.each([
        ['preview', () => import('../../../routes/api/documents/[id]/+server')],
        ['api', () => import('../../../routes/api/v1/documents/[id]/+server')],
    ])('reports a document opened through %s only on success', async (via, load) => {
        const { GET } = await load()
        const open = (options: EventOptions = {}) =>
            emittedBy(() => GET(request({ params, ...options }) as never))

        searcher = found('gmail')
        expect(await open()).toMatchObject([
            {
                name: 'document.opened',
                payload: {
                    actor,
                    documentId: 'doc-1',
                    sourceId: 'source-1',
                    sourceType: 'gmail',
                    via,
                },
            },
        ])
        expect(await open({ allowedSources: ['slack'] })).toEqual([])
        searcher = () => new Response(null, { status: 500 })
        expect(await open()).toEqual([])
        searcher = () => Response.json({ results: [] })
        expect(await open()).toEqual([])
    })
})

describe('tool approvals', () => {
    async function seed(calls: { toolName: string; approvalType?: string; subagent?: boolean }[]) {
        const { chatMessageRepository, chatRepository } = await import('$lib/server/db/chats')
        const chat = await chatRepository.create(owner.id)
        const toolCallIds = calls.map(() => `toolu_${ulid()}`)
        await chatMessageRepository.create(chat.id, {
            role: 'assistant',
            content: calls.map((call, i) => ({
                type: 'tool_use',
                id: toolCallIds[i],
                name: call.toolName,
                input: { secret: MARKER },
            })),
        })
        const approvals = []
        for (const [i, call] of calls.entries()) {
            let agentRunId: string | null = null
            if (call.subagent) {
                agentRunId = ulid()
                // `instructions` is not in the Drizzle schema, and sub-agent rows require it.
                await getTestDb().execute(sql`
                    INSERT INTO agent_runs
                        (id, chat_id, tool_call_id, task_index, title, instructions, status,
                         trigger_type)
                    VALUES (${agentRunId}, ${chat.id}, ${toolCallIds[i]}, 0, ${MARKER}, ${MARKER},
                            'waiting_for_approval', 'subagent')
                `)
            }
            const [approval] = await getTestDb()
                .insert(schema.toolApprovals)
                .values({
                    id: ulid(),
                    chatId: chat.id,
                    userId: owner.id,
                    toolName: call.toolName,
                    toolInput: { secret: MARKER, source_id: MARKER, source_type: MARKER },
                    approvalType: call.approvalType ?? 'approval',
                    toolCallId: agentRunId ? `inner_${ulid()}` : toolCallIds[i],
                    sourceId: MARKER,
                    sourceType: MARKER,
                    agentRunId,
                })
                .returning()
            approvals.push(approval)
        }
        return { chatId: chat.id, approvals }
    }

    async function decide(chatId: string, json: object, user = owner) {
        const { POST } = await import('../../../routes/api/chat/[chatId]/approve/+server')
        return emittedBy(() => POST(request({ params: { chatId }, json, user })))
    }

    it.each(['approved', 'denied'] as const)('reports each %s call once', async (decision) => {
        const { chatId, approvals } = await seed([
            { toolName: 'gmail__send' },
            { toolName: 'gmail__archive' },
        ])
        const json = { approvalIds: approvals.map((a) => a.id), decision }

        expect(await decide(chatId, json, other)).toEqual([])
        const events = await decide(chatId, json)
        expect(events.map((e) => e.payload)).toMatchObject(
            approvals.map((approval) => ({
                actor,
                chatId,
                approvalId: approval.id,
                toolName: approval.toolName,
                decision,
                subagentRunId: null,
            })),
        )
        expect(await decide(chatId, json)).toEqual([])
    })

    it('reports a decision that changes, and nothing for a resend', async () => {
        const { chatId, approvals } = await seed([{ toolName: 'gmail__send', subagent: true }])
        const approvalId = approvals[0].id
        const decisions = async (decision: 'approved' | 'denied') =>
            (await decide(chatId, { approvalId, decision })).map((e) =>
                'decision' in e.payload ? e.payload.decision : null,
            )

        expect(await decisions('approved')).toEqual(['approved'])
        expect(await decisions('approved')).toEqual([])
        expect(await decisions('denied')).toEqual(['denied'])
        expect(await decisions('denied')).toEqual([])
    })

    it('names the sub-agent that asked, and ignores questions and sign-ins', async () => {
        const subagent = await seed([{ toolName: 'gmail__send', subagent: true }])
        expect(
            await decide(subagent.chatId, {
                approvalId: subagent.approvals[0].id,
                decision: 'approved',
            }),
        ).toMatchObject([{ payload: { subagentRunId: subagent.approvals[0].agentRunId } }])

        const question = await seed([{ toolName: 'ask_user_question' }])
        const answered = await decide(question.chatId, {
            approvalId: question.approvals[0].id,
            decision: 'denied',
        })
        expect(answered).toEqual([])

        const signIn = await seed([{ toolName: 'gmail__send', approvalType: 'oauth' }])
        const connected = await decide(signIn.chatId, {
            approvalId: signIn.approvals[0].id,
            decision: 'approved',
        })
        expect(connected).toEqual([])
    })
})

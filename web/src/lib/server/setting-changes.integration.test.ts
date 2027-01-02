// Settings changes proposed in chat, from the card to what is saved, against Postgres.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'
import type { SettingChangeCard } from '$lib/types/setting-change'

vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/limits', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    enforceLimit: vi.fn(async () => null),
}))
const { serviceFetch } = vi.hoisted(() => ({ serviceFetch: vi.fn() }))
vi.mock('$lib/server/service-secret', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    serviceFetch,
}))

type TestUser = { id: string; email: string; role: string; apiKeyId?: string }
const admin: TestUser = { id: ulid(), email: 'admin@example.com', role: 'admin' }
const member: TestUser = { id: ulid(), email: 'member@example.com', role: 'user' }

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function request(user: TestUser, params: Record<string, string>, json?: unknown): any {
    const logger = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() }
    const locals = {
        user: { ...user, configuration: {} },
        logger: { ...logger, child: () => logger },
    }
    const event = {
        params,
        locals,
        request: new Request('http://omni.test/x', {
            method: 'POST',
            body: JSON.stringify(json ?? {}),
        }),
        getClientAddress: () => '10.0.0.1',
        fetch: async (path: string, init: RequestInit) => route(event, path, init),
    }
    return event
}

/** Answers the app's own requests, as SvelteKit's `event.fetch` does. */
async function route(event: object, path: string, init: RequestInit): Promise<Response> {
    const [, sourceId, action] = /^\/api\/sources\/([^/]+)(?:\/(\w+))?$/.exec(path) ?? []
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const next: any = {
        ...event,
        params: { sourceId },
        request: new Request(`http://omni.test${path}`, init),
    }
    try {
        if (path === '/api/user/settings') {
            return await (await import('../../routes/api/user/settings/+server')).POST(next)
        }
        if (action === 'start') {
            const { POST } = await import('../../routes/api/sources/[sourceId]/start/+server')
            return await POST(next)
        }
        if (action === 'sync') {
            const { POST } = await import('../../routes/api/sources/[sourceId]/sync/+server')
            return await POST(next)
        }
        return await (await import('../../routes/api/sources/[sourceId]/+server')).PATCH(next)
    } catch (error) {
        const { status, body } = error as { status: number; body: unknown }
        return Response.json(body, { status })
    }
}

async function propose(user: TestUser, toolInput: Record<string, unknown>) {
    const { chatMessageRepository, chatRepository } = await import('$lib/server/db/chats')
    const chat = await chatRepository.create(user.id)
    const toolCallId = `toolu_${ulid()}`
    await chatMessageRepository.create(chat.id, {
        role: 'assistant',
        content: [{ type: 'tool_use', id: toolCallId, name: 'change_setting', input: toolInput }],
    })
    const { toolApprovalRepository } = await import('$lib/server/db/tool-approvals')
    const approval = await toolApprovalRepository.create(
        chat.id,
        user.id,
        'change_setting',
        toolInput,
        { toolCallId },
    )
    return { chatId: chat.id, approvalId: approval.id }
}
type Proposal = Awaited<ReturnType<typeof propose>>

async function preview(user: TestUser, proposal: Proposal) {
    const { GET } =
        await import('../../routes/api/chat/[chatId]/approvals/[approvalId]/setting-change/+server')
    return (await GET(request(user, proposal))).json() as Promise<{
        card?: SettingChangeCard
        problem?: string
    }>
}

async function decide(user: TestUser, proposal: Proposal, body: Record<string, unknown>) {
    const { POST } = await import('../../routes/api/chat/[chatId]/approve/+server')
    const response = await POST(
        request(
            user,
            { chatId: proposal.chatId },
            { approvalId: proposal.approvalId, decision: 'approved', ...body },
        ),
    )
    return response.status
}

async function stored(proposal: Proposal) {
    const [row] = await getTestDb()
        .select()
        .from(schema.toolApprovals)
        .where(eq(schema.toolApprovals.id, proposal.approvalId))
    return { status: row.status, answer: row.answer }
}

async function addSource(values: Partial<typeof schema.sources.$inferInsert> = {}) {
    const [source] = await getTestDb()
        .insert(schema.sources)
        .values({
            id: ulid(),
            name: 'Team Notion',
            sourceType: 'notion',
            createdBy: admin.id,
            scope: 'org',
            isActive: true,
            syncIntervalSeconds: 3600,
            ...values,
        })
        .returning()
    return source.id
}

async function readSource(id: string) {
    const [source] = await getTestDb()
        .select()
        .from(schema.sources)
        .where(eq(schema.sources.id, id))
    return source
}

async function readTimezone(user: TestUser) {
    return (await import('$lib/server/db/userConfiguration')).getUserTimezone(user.id)
}

beforeAll(async () => {
    await startTestDb()
    await getTestDb()
        .insert(schema.user)
        .values([admin, member].map((user) => ({ ...user, passwordHash: 'x' })))
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    await getTestDb().delete(schema.configuration)
    serviceFetch.mockReset()
    serviceFetch.mockImplementation(async () => Response.json({ sync_run_id: 'run-1' }))
})

describe('deciding a settings change', () => {
    const berlin = { setting: 'time_zone', value: 'Europe/Berlin' }

    it('saves what the card said, once', async () => {
        const proposal = await propose(member, berlin)
        const { card } = await preview(member, proposal)
        expect(card).toEqual({
            action: 'change your time zone',
            from: 'Not set (UTC)',
            to: 'Europe/Berlin',
            note: null,
        })

        const statuses = await Promise.all([1, 2, 3].map(() => decide(member, proposal, { card })))

        expect(statuses.toSorted()).toEqual([200, 409, 409])
        expect(await readTimezone(member)).toBe('Europe/Berlin')
        expect(await stored(proposal)).toEqual({
            status: 'approved',
            answer: {
                status: 'saved',
                message: 'Done: change your time zone from "Not set (UTC)" to "Europe/Berlin".',
            },
        })
        expect(await decide(member, proposal, { decision: 'denied' })).toBe(409)
        expect(await preview(member, proposal)).toEqual({ problem: 'This was already decided.' })
    })

    it('saves nothing when the setting changed after the card was shown', async () => {
        const proposal = await propose(member, berlin)
        const { card } = await preview(member, proposal)
        const { setUserTimezone } = await import('$lib/server/db/userConfiguration')
        await setUserTimezone(member.id, 'Asia/Tokyo')

        expect(await decide(member, proposal, { card })).toBe(409)

        expect(await readTimezone(member)).toBe('Asia/Tokyo')
        expect((await stored(proposal)).status).toBe('pending')
        expect((await preview(member, proposal)).card?.from).toBe('Asia/Tokyo')
    })

    it('saves nothing when denied', async () => {
        const proposal = await propose(member, berlin)
        expect(await decide(member, proposal, { decision: 'denied' })).toBe(200)
        expect(await stored(proposal)).toEqual({ status: 'denied', answer: null })
        expect(await readTimezone(member)).toBeNull()
    })

    it('needs the card, one change at a time, and a user in the app', async () => {
        const proposal = await propose(member, berlin)
        const { card } = await preview(member, proposal)
        const other = await propose(member, { setting: 'memory', value: 'off' })

        expect(await decide(member, proposal, {})).toBe(400)
        expect(await decide(member, proposal, { card, alwaysAllow: true })).toBe(400)
        expect(await decide({ ...member, apiKeyId: 'key-1' }, proposal, { card })).toBe(403)
        expect(await decide(admin, proposal, { card })).toBe(403)
        await expect(preview(admin, proposal)).rejects.toMatchObject({ status: 404 })

        const { toolApprovalRepository } = await import('$lib/server/db/tool-approvals')
        const { POST } = await import('../../routes/api/chat/[chatId]/approve/+server')
        const second = await toolApprovalRepository.create(
            proposal.chatId,
            member.id,
            'gmail__send',
            {},
            { toolCallId: (await toolApprovalRepository.get(proposal.approvalId))?.toolCallId },
        )
        const both = { approvalIds: [proposal.approvalId, second.id], decision: 'approved', card }
        const response = await POST(request(member, { chatId: proposal.chatId }, both))
        expect(response.status).toBe(400)

        expect(await readTimezone(member)).toBeNull()
        expect((await stored(proposal)).status).toBe('pending')
        expect((await stored(other)).status).toBe('pending')
    })
})

describe('what can be changed', () => {
    async function approve(user: TestUser, toolInput: Record<string, unknown>) {
        const proposal = await propose(user, toolInput)
        const { card, problem } = await preview(user, proposal)
        if (!card) return { problem }
        expect(await decide(user, proposal, { card })).toBe(200)
        return { card, answer: (await stored(proposal)).answer }
    }

    it("turns the user's own memory off, unless the workspace has", async () => {
        const { getUserMemoryMode } = await import('$lib/server/db/userConfiguration')
        const { setTypedGlobal } = await import('$lib/server/db/configuration')
        const change = { setting: 'memory', value: 'off' }

        expect(await approve(member, change)).toMatchObject({ card: { from: 'On', to: 'Off' } })
        expect(await getUserMemoryMode(member.id)).toBe('off')
        expect(await getUserMemoryMode(admin.id)).toBeNull()

        await setTypedGlobal('memory_mode_default', { value: 'off' })
        expect(await approve(member, { ...change, value: 'on' })).toEqual({
            problem: 'Memory is off for your workspace.',
        })
    })

    it('lets only admins change a source or the default model', async () => {
        const id = await addSource()
        const changes = [
            { setting: 'syncing', source_id: id, value: 'off' },
            { setting: 'sync_interval', source_id: id, value: '30' },
            { setting: 'sync_now', source_id: id },
            { setting: 'default_model', value: 'any' },
        ]
        for (const change of changes) {
            expect(await approve(member, change)).toEqual({
                problem: 'Only admins can change this setting.',
            })
        }
        // Someone who lost the role after the card was shown.
        const proposal = await propose(admin, changes[0])
        const { card } = await preview(admin, proposal)
        expect(await decide({ ...admin, role: 'user' }, proposal, { card })).toBe(409)
        expect(await readSource(id)).toMatchObject({ isActive: true, syncIntervalSeconds: 3600 })
    })

    it('pauses a source and resumes it with a sync', async () => {
        const id = await addSource()
        await approve(admin, { setting: 'syncing', source_id: id, value: 'off' })
        expect((await readSource(id)).isActive).toBe(false)
        expect(serviceFetch).not.toHaveBeenCalled()

        const resume = { setting: 'syncing', source_id: id, value: 'on' }
        expect((await approve(admin, resume)).problem).toContain('for the first time')
        await getTestDb()
            .insert(schema.syncRuns)
            .values({ id: ulid(), sourceId: id, syncType: 'full', status: 'completed' })
        await approve(admin, resume)
        expect((await readSource(id)).isActive).toBe(true)
        expect(serviceFetch).toHaveBeenCalledOnce()
    })

    it('changes how often a source syncs', async () => {
        const id = await addSource()
        const { card } = await approve(admin, {
            setting: 'sync_interval',
            source_id: id,
            value: 30,
        })
        expect(card).toMatchObject({ from: 'Every hour', to: 'Every 30 minutes' })
        expect((await readSource(id)).syncIntervalSeconds).toBe(1800)
        const tooShort = { setting: 'sync_interval', source_id: id, value: '0' }
        expect(await approve(admin, tooShort)).toHaveProperty('problem')
    })

    it('says why a sync could not start', async () => {
        const id = await addSource()
        serviceFetch.mockImplementation(async () =>
            Response.json({ error: 'A sync is already running' }, { status: 409 }),
        )
        const { answer } = await approve(admin, { setting: 'sync_now', source_id: id })
        expect(answer).toEqual({
            status: 'failed',
            message: "Couldn't sync Team Notion now: A sync is already running",
        })
    })

    it('leaves alone personal, deleted and tools-only sources', async () => {
        const sources = [
            await addSource({ scope: 'user', createdBy: member.id }),
            await addSource({ isDeleted: true }),
            await addSource({ config: { sync_enabled: false } }),
        ]
        for (const source_id of sources) {
            const change = { setting: 'syncing', source_id, value: 'off' }
            expect(await approve(admin, change)).toHaveProperty('problem')
        }
    })

    it('changes the default model', async () => {
        const [provider] = await getTestDb()
            .insert(schema.modelProviders)
            .values({ id: ulid(), name: 'Acme AI', providerType: 'openai', config: {} })
            .returning()
        const [old, next] = await getTestDb()
            .insert(schema.models)
            .values(
                ['Old', 'New'].map((displayName) => ({
                    id: ulid(),
                    modelProviderId: provider.id,
                    modelId: displayName,
                    displayName,
                    isDefault: displayName === 'Old',
                    isSecondary: displayName === 'New',
                })),
            )
            .returning()

        const { card } = await approve(admin, { setting: 'default_model', value: next.id })

        expect(card).toMatchObject({ from: 'Old (Acme AI)', to: 'New (Acme AI)' })
        expect(card?.note).toContain('secondary model')
        const { getModel } = await import('$lib/server/db/model-providers')
        expect((await getModel(old.id))?.isDefault).toBe(false)
        expect((await getModel(next.id))?.isDefault).toBe(true)
    })

    it.each([{ setting: 'skip_approvals_enabled', value: 'on' }, { setting: 'memory' }, {}])(
        'refuses anything else: %o',
        async (input) => {
            expect(await approve(admin, input)).toEqual({ problem: "Omni can't make this change." })
        },
    )
})

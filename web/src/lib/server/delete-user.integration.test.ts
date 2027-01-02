import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { and, eq, sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { createTestChat, getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'
import { encryptConfig } from '$lib/server/crypto/encryption'

process.env.ENCRYPTION_KEY = 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT = 'test-salt-16-chars-min'

vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/config', () => {
    const config = { services: { connectorManagerUrl: 'http://cm.test' }, app: { publicUrl: '' } }
    return { getConfig: () => config, app: config.app, config }
})
const { managerCalls, managerDown } = vi.hoisted(() => ({
    managerCalls: [] as string[],
    managerDown: { value: false },
}))
vi.mock('$lib/server/service-secret', () => ({
    serviceFetch: async (url: string) => {
        if (managerDown.value) throw new Error('unreachable')
        managerCalls.push(url)
        return Response.json([])
    },
}))
const { revoke } = vi.hoisted(() => ({ revoke: vi.fn() }))
vi.mock('$lib/server/oauth/connectorOAuth', () => ({
    getOAuthConfigForSource: async () => ({
        provider: 'fake',
        client_config_provider_template: 'fake:{source_id}',
    }),
    getOAuthManifestForSourceType: async () => null,
    isAutoManagedOAuthProvider: () => true,
    clientConfigProviderForSource: (_: unknown, id: string) => `fake:${id}`,
    removeDynamicallyRegisteredClient: revoke,
}))
const { catalog } = vi.hoisted(() => ({ catalog: vi.fn() }))
vi.mock('$lib/server/connector-catalog', () => ({ fetchConnectorCatalog: catalog }))
vi.mock('$lib/server/desktop', () => ({ revokeAllDesktopDevices: vi.fn() }))
vi.mock('$lib/server/auth', () => ({ invalidateUserSessions: vi.fn() }))
vi.mock('$lib/server/email/factory', () => ({ getEmailProvider: async () => null }))
const { emitted } = vi.hoisted(() => ({ emitted: [] as string[] }))
vi.mock('$lib/server/extensions/admin-events', () => ({
    emitAdminEvent: async (_: unknown, name: string) => void emitted.push(name),
    emitSourceEvent: async (_: unknown, name: string, source: { id: string }) =>
        void emitted.push(`${name} ${source.id}`),
}))

import { DELETE as deleteSource } from '../../routes/api/sources/[sourceId]/+server'

type Page = typeof import('../../routes/(admin)/admin/settings/user-management/+page.server')
let actions: Page['actions']
let setUserActive: (typeof import('$lib/server/users'))['setUserActive']
let lockActiveAdmins: (typeof import('$lib/server/db/users'))['lockActiveAdmins']

const admin = { id: ulid(), email: 'admin@example.com', role: 'admin' }

async function insertUser(id = ulid(), role = 'user') {
    await getTestDb()
        .insert(schema.user)
        .values({ id, email: `${id}@example.com`, passwordHash: 'hash', role })
    return id
}

async function insertSource(
    createdBy: string,
    values: object = {},
    authType: string | null = 'oauth',
) {
    const id = ulid()
    await getTestDb()
        .insert(schema.sources)
        .values({
            id,
            name: 'Files',
            sourceType: 'nextcloud',
            scope: 'user',
            config: {},
            createdBy,
            ...values,
        })
    if (authType === null) return id
    await getTestDb()
        .insert(schema.serviceCredentials)
        .values({
            id: ulid(),
            sourceId: id,
            userId: createdBy,
            provider: 'nextcloud',
            authType,
            credentials: encryptConfig({ password: 'x' }),
            config: {},
        })
    return id
}

const sourceRow = (id: string) =>
    getTestDb().query.sources.findFirst({ where: eq(schema.sources.id, id) })
const userExists = async (id: string) =>
    !!(await getTestDb().query.user.findFirst({ where: eq(schema.user.id, id) }))
const loginsOf = (sourceId: string) =>
    getTestDb()
        .select()
        .from(schema.serviceCredentials)
        .where(eq(schema.serviceCredentials.sourceId, sourceId))

function act(
    action: 'deleteUser' | 'toggleActive' | 'updateUser',
    fields: Record<string, string>,
    actorId = admin.id,
) {
    const body = new FormData()
    for (const [name, value] of Object.entries(fields)) body.set(name, value)
    return actions[action]({
        request: new Request('http://omni.test/x', { method: 'POST', body }),
        locals: { user: { ...admin, id: actorId }, session: {}, requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
    } as unknown as Parameters<Page['actions']['deleteUser']>[0])
}
const remove = (userId: string, actorId?: string) => act('deleteUser', { userId }, actorId)
const demote = (userId: string, actorId?: string) =>
    act('updateUser', { userId, email: `${userId}@example.com`, role: 'user' }, actorId)

const activeAdmins = () =>
    getTestDb().query.user.findMany({
        where: and(eq(schema.user.role, 'admin'), eq(schema.user.isActive, true)),
    })

const catalogEntry = (sourceType: string, accessModes: string[]) => ({
    source_type: sourceType,
    manifest: { oauth: null, access_modes: accessModes },
})

beforeAll(async () => {
    await startTestDb()
    // The user repository keeps the database it finds when it's imported.
    ;({ setUserActive } = await import('$lib/server/users'))
    ;({ lockActiveAdmins } = await import('$lib/server/db/users'))
    ;({ actions } =
        await import('../../routes/(admin)/admin/settings/user-management/+page.server'))
    await insertUser(admin.id, 'admin')
})
afterAll(stopTestDb)
beforeEach(() => {
    managerCalls.length = 0
    managerDown.value = false
    emitted.length = 0
    revoke.mockReset()
    catalog.mockReset()
    catalog.mockResolvedValue([
        catalogEntry('nextcloud', ['org_wide', 'per_user']),
        catalogEntry('clickup', ['org_wide']),
    ])
})

it('removes the connections of the user first', async () => {
    const mia = await insertUser()
    const sam = await insertUser()
    const connected = await insertSource(mia)
    const removedEarlier = await insertSource(mia, { isDeleted: true, isActive: false })
    const ofSam = await insertSource(sam)
    const syncRunId = ulid()
    await getTestDb()
        .insert(schema.syncRuns)
        .values({ id: syncRunId, sourceId: connected, syncType: 'full', status: 'running' })
    await getTestDb().insert(schema.magicLinks).values({
        id: ulid(),
        email: 'mia@example.com',
        tokenHash: ulid(),
        expiresAt: new Date(),
        userId: mia,
    })

    expect(await remove(mia)).toMatchObject({ success: true })

    expect(await userExists(mia)).toBe(false)
    // The connector manager still needs the rows to remove the documents.
    for (const id of [connected, removedEarlier]) {
        expect(await sourceRow(id)).toMatchObject({
            isDeleted: true,
            isActive: false,
            createdBy: admin.id,
        })
    }
    expect(await loginsOf(connected)).toEqual([])
    expect(managerCalls).toEqual([`http://cm.test/sync/${syncRunId}/cancel`])
    expect(emitted).toEqual([`source.deleted ${connected}`, 'user.deleted'])

    expect(await sourceRow(ofSam)).toMatchObject({ isDeleted: false, createdBy: sam })
    expect(await loginsOf(ofSam)).toHaveLength(1)
})

it('still deletes the user when a sync cannot be cancelled', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia)
    await getTestDb()
        .insert(schema.syncRuns)
        .values({ id: ulid(), sourceId: source, syncType: 'full', status: 'running' })
    managerDown.value = true

    expect(await remove(mia)).toMatchObject({ success: true })
    expect(await userExists(mia)).toBe(false)
    expect(emitted).toEqual([`source.deleted ${source}`, 'user.deleted'])
})

it('changes nothing when the user set up connections for the organization', async () => {
    const mia = await insertUser()
    const own = await insertSource(mia)
    const shared = await insertSource(mia, { scope: 'org', name: 'Team files' })

    expect(await remove(mia)).toMatchObject({
        status: 409,
        data: { error: expect.stringContaining('Team files') },
    })
    expect(await userExists(mia)).toBe(true)
    for (const id of [own, shared]) {
        expect(await sourceRow(id)).toMatchObject({ isDeleted: false, createdBy: mia })
        expect(await loginsOf(id)).toHaveLength(1)
    }
    expect(emitted).toEqual([])
})

it.each([
    ['of an app that users cannot connect themselves', { sourceType: 'clickup' }, 'oauth'],
    ['without a login, of such an app', { sourceType: 'web' }, null],
    ['with a login that is not a sign-in of the user', {}, 'bot_token'],
    ['from the organization setup of Google', { config: { domain: 'example.com' } }, 'oauth'],
])('treats a source %s as shared, whatever its scope', async (_, values, authType) => {
    const mia = await insertUser()
    const source = await insertSource(mia, { name: 'Website', ...values }, authType)

    expect(await remove(mia)).toMatchObject({
        status: 409,
        data: { error: expect.stringContaining('Website') },
    })
    expect(await sourceRow(source)).toMatchObject({ isDeleted: false, createdBy: mia })
})

it('treats a source that another user also signed in to as shared', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia)
    await getTestDb()
        .insert(schema.serviceCredentials)
        .values({
            id: ulid(),
            sourceId: source,
            userId: await insertUser(),
            provider: 'nextcloud',
            authType: 'oauth',
            credentials: encryptConfig({ password: 'x' }),
            config: {},
        })

    expect(await remove(mia)).toMatchObject({ status: 409 })
    expect(await loginsOf(source)).toHaveLength(2)
})

it('removes a connection whose sign-in has expired', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia, {}, null)

    expect(await remove(mia)).toMatchObject({ success: true })
    expect(await sourceRow(source)).toMatchObject({ isDeleted: true })
})

it('changes nothing when it does not know which apps users can connect', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia)
    catalog.mockRejectedValue(new Error('unreachable'))

    expect(await remove(mia)).toMatchObject({ status: 500 })
    expect(await userExists(mia)).toBe(true)
    expect(await sourceRow(source)).toMatchObject({ isDeleted: false })

    const sam = await insertUser()
    expect(await remove(sam)).toMatchObject({ success: true })
})

it('changes nothing when the last step fails', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia)
    // The row of another user that names Mia keeps the last statement from working.
    const sam = await insertUser()
    await getTestDb()
        .insert(schema.toolApprovals)
        .values({
            id: ulid(),
            chatId: await createTestChat(getTestDb(), sam),
            userId: sam,
            toolName: 'fake',
            toolInput: {},
        })
    await getTestDb().execute(
        sql`UPDATE tool_approvals SET resolved_by = ${mia} WHERE user_id = ${sam}`,
    )

    expect(await remove(mia)).toMatchObject({ status: 500 })

    expect(await sourceRow(source)).toMatchObject({ isDeleted: false, createdBy: mia })
    expect(await loginsOf(source)).toHaveLength(1)
    expect(managerCalls).toEqual([])
    expect(emitted).toEqual([])
})

it('reports a user who was deleted twice at once only once', async () => {
    const mia = await insertUser()
    await Promise.all([remove(mia), remove(mia)])
    expect(emitted).toEqual(['user.deleted'])
})

it('keeps the settings that a former admin made', async () => {
    const former = await insertUser()
    await getTestDb()
        .insert(schema.approvedDomains)
        .values({ id: ulid(), domain: 'example.com', approvedBy: former })
    await getTestDb()
        .insert(schema.connectorConfigs)
        .values({ provider: 'fake', config: {}, updatedBy: former })
    await getTestDb()
        .insert(schema.authProviders)
        .values({ provider: 'google', enabled: false, config: {}, updatedBy: former })

    expect(await remove(former)).toMatchObject({ success: true })

    expect(await getTestDb().query.approvedDomains.findFirst()).toMatchObject({
        domain: 'example.com',
        approvedBy: admin.id,
    })
    expect(await getTestDb().query.connectorConfigs.findFirst()).toMatchObject({
        provider: 'fake',
        updatedBy: null,
    })
    expect(await getTestDb().query.authProviders.findFirst()).toMatchObject({
        provider: 'google',
        updatedBy: null,
    })
})

it('deletes a single source the same way, but not while its provider does not answer', async () => {
    const mia = await insertUser()
    const source = await insertSource(mia)
    const event = {
        params: { sourceId: source },
        url: new URL('http://omni.test/x'),
        locals: { user: { id: mia, role: 'user' } },
    } as unknown as Parameters<typeof deleteSource>[0]

    revoke.mockRejectedValueOnce(new Error('unreachable'))
    await expect(deleteSource(event)).rejects.toMatchObject({ status: 502 })
    expect(await sourceRow(source)).toMatchObject({ isDeleted: false })
    expect(await loginsOf(source)).toHaveLength(1)

    expect((await deleteSource(event)).status).toBe(200)
    expect(await sourceRow(source)).toMatchObject({ isDeleted: true, isActive: false })
    expect(await loginsOf(source)).toEqual([])
    expect(emitted).toEqual([`source.deleted ${source}`])
})

const waitingForLock = async () => {
    const [row] = await getTestDb().execute<{ waiting: number }>(
        sql`SELECT count(*)::int AS waiting FROM pg_stat_activity
            WHERE datname = current_database() AND wait_event_type = 'Lock'`,
    )
    return row.waiting
}

describe('the last admin', () => {
    // Without the shared admin, so that only the two in the test are left.
    beforeEach(async () => {
        await getTestDb()
            .update(schema.user)
            .set({ isActive: false })
            .where(eq(schema.user.role, 'admin'))
    })

    it.each([
        ['delete each other', remove, remove],
        ['demote each other', demote, demote],
        ['delete and demote each other', remove, demote],
        [
            'delete and deactivate each other',
            remove,
            (userId: string, actorId?: string) => act('toggleActive', { userId }, actorId),
        ],
    ])('stays when two admins %s at the same moment', async (_, first, second) => {
        const [mia, sam] = [await insertUser(ulid(), 'admin'), await insertUser(ulid(), 'admin')]
        let both: Promise<unknown> = Promise.resolve()
        await getTestDb().transaction(async (tx) => {
            await lockActiveAdmins(tx)
            both = Promise.all([first(sam, mia), second(mia, sam)])
            await vi.waitFor(async () => expect(await waitingForLock()).toBe(2), 5000)
        })
        await both
        expect(await activeAdmins()).toHaveLength(1)
    })

    it('cannot be turned off by a directory sync', async () => {
        const mia = await insertUser(ulid(), 'admin')
        const turnOff = (userId: string) =>
            setUserActive({
                userId,
                isActive: false,
                actor: { type: 'system' } as never,
                request: {} as never,
            })
        await expect(turnOff(mia)).rejects.toThrow('There must be another active admin')
        expect(await activeAdmins()).toHaveLength(1)
        await turnOff(await insertUser())
    })

    it('cannot demote themselves, also when there is an inactive admin', async () => {
        const mia = await insertUser(ulid(), 'admin')
        expect(await demote(mia, mia)).toMatchObject({
            status: 409,
            data: { error: 'There must be another active admin' },
        })
        expect(await activeAdmins()).toHaveLength(1)
    })
})

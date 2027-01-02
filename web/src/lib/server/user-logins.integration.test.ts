import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { and, eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'
import { decryptConfig } from '$lib/server/crypto/encryption'

process.env.ENCRYPTION_KEY = 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT = 'test-salt-16-chars-min'

const hiddenConnectors = vi.hoisted((): string[] => [])
const counts = vi.hoisted(() => new Map<string, number>())

vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/config', () => {
    const config = {
        services: { connectorManagerUrl: 'http://cm.test' },
        connectors: { hidden: hiddenConnectors, compose: null },
        app: { publicUrl: 'http://omni.test' },
    }
    return { getConfig: () => config, app: config.app, config }
})
vi.mock('$lib/server/service-secret', () => ({
    serviceFetch: (url: string, init?: RequestInit) => fetch(url, init),
}))
vi.mock('$lib/server/rateLimit', () => ({
    rateLimit: async (key: string, max: number) => {
        const used = counts.get(key) ?? 0
        if (used + 1 > max) return { success: false, remaining: 0, resetTime: Date.now() }
        counts.set(key, used + 1)
        return { success: true, remaining: max - used - 1, resetTime: Date.now() }
    },
    isRateLimited: async (key: string, max: number) => (counts.get(key) ?? 0) >= max,
}))

import { PUT as changeLogin } from '../../routes/api/sources/[sourceId]/login/+server'
import { GET as listSources, POST as createSource } from '../../routes/api/sources/+server'
import { GET as listConfigs, POST as saveConfig } from '../../routes/api/connector-configs/+server'
import {
    DELETE as deleteCredentials,
    PATCH as patchCredentials,
    POST as saveCredentials,
} from '../../routes/api/service-credentials/+server'
import {
    DELETE as deleteSource,
    PATCH as changeInterval,
} from '../../routes/api/sources/[sourceId]/+server'
import { POST as disconnect } from '../../routes/api/sources/[sourceId]/disconnect/+server'
import { POST as startSync } from '../../routes/api/sources/[sourceId]/sync/+server'
import { PUT as allowWrites } from '../../routes/api/sources/[sourceId]/write-tools/+server'
import {
    POST as connect,
    PUT as saveSettings,
} from '../../routes/api/user-logins/[connectorId]/+server'
import { actions as nextcloudPage } from '../../routes/(admin)/admin/settings/integrations/nextcloud/[sourceId]/+page.server'
import { GET as listSourcesV1 } from '../../routes/api/v1/sources/+server'
import { updateSourceById } from '$lib/server/db/sources'

const SERVER = 'https://cloud.example.com'
const OTHER_SERVER = 'https://files.example.com'
const LOGIN = { username: 'mia', password: 'right' }

const admin = { id: ulid(), email: 'admin@example.com', role: 'admin' }
let mia: typeof admin
let sam: typeof admin

const managerCalls: { url: string; body: unknown }[] = []
let onLoginCheck: () => Promise<void>

async function fakeManager(input: string | URL | Request, init?: RequestInit) {
    const url = String(input)
    const body = init?.body ? JSON.parse(String(init.body)) : null
    managerCalls.push({ url, body })
    if (url.endsWith('/connectors/catalog')) {
        return Response.json({
            starts_on_demand: false,
            connectors: [
                {
                    source_type: 'nextcloud',
                    running: true,
                    manifest: {
                        connector_id: 'nextcloud',
                        display_name: 'Nextcloud',
                        description: null,
                        integration_type: 'connector',
                        source_types: ['nextcloud'],
                        access_modes: [],
                        oauth: null,
                        user_login: {
                            provider: 'nextcloud',
                            auth_type: 'basic_auth',
                            server: { key: 'server_url', placeholder: SERVER },
                            fields: [
                                { key: 'username', label: 'Username', secret: false, help: null },
                                {
                                    key: 'password',
                                    label: 'App password',
                                    secret: true,
                                    help: null,
                                },
                            ],
                            check_action: 'validate_credentials',
                            docs_url: null,
                            replaced_by_org_source: false,
                        },
                    },
                },
            ],
        })
    }
    if (url.endsWith('/action')) {
        await onLoginCheck()
        const authenticated = body.transient_credentials.credentials.password !== 'wrong'
        return Response.json({ status: 'success', result: { authenticated } })
    }
    return Response.json({})
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function request(user: object | null, body: unknown, params: Record<string, string> = {}): any {
    const url = new URL('http://omni.test/x')
    return {
        request: new Request(url, { method: 'POST', body: JSON.stringify(body) }),
        url,
        params: { connectorId: 'nextcloud', ...params },
        locals: { user, requestId: 'req-1', logger: console },
        getClientAddress: () => '10.0.0.1',
        fetch: fakeManager,
    }
}

async function statusOf(run: () => unknown): Promise<number> {
    try {
        return ((await run()) as Response).status
    } catch (err) {
        if (typeof err === 'object' && err !== null && 'status' in err) return Number(err.status)
        throw err
    }
}

const connectAs = (user: object, login: object = LOGIN, server = SERVER) =>
    statusOf(() => connect(request(user, { server, login })))

const allow = (servers: string[], enabled = true, confirmedUsers = 0) =>
    saveSettings(request(admin, { enabled, servers, confirmedUsers }))

async function sourceOf(user: { id: string }) {
    return getTestDb().query.sources.findFirst({
        where: and(eq(schema.sources.createdBy, user.id), eq(schema.sources.isDeleted, false)),
    })
}

async function credentialsOf(sourceId: string) {
    return getTestDb().query.serviceCredentials.findFirst({
        where: eq(schema.serviceCredentials.sourceId, sourceId),
    })
}

async function insertUser(role: string, id = ulid(), email = `${id}@example.com`) {
    await getTestDb().insert(schema.user).values({ id, email, passwordHash: 'hash', role })
    return { id, email, role }
}

beforeAll(async () => {
    await startTestDb()
    await insertUser('admin', admin.id, admin.email)
    await getTestDb()
        .insert(schema.connectors)
        .values({
            id: 'nextcloud',
            displayName: 'Nextcloud',
            origin: 'built_in',
            deliveryMode: 'pull',
        })
        .onConflictDoNothing()
    await getTestDb()
        .insert(schema.sourceTypes)
        .values({ slug: 'nextcloud', connectorId: 'nextcloud' })
        .onConflictDoNothing()
})

afterAll(stopTestDb)

beforeEach(async () => {
    vi.stubGlobal('fetch', vi.fn(fakeManager))
    counts.clear()
    onLoginCheck = async () => {}
    await getTestDb().delete(schema.sources)
    await getTestDb().delete(schema.connectorConfigs)
    managerCalls.length = 0
    mia = await insertUser('user')
    sam = await insertUser('user')
})

describe('connecting', () => {
    it('saves a checked login as a source that only its owner can read', async () => {
        await allow([SERVER])
        expect(await connectAs(mia)).toBe(201)

        const source = await sourceOf(mia)
        expect(source).toMatchObject({
            name: 'Nextcloud',
            scope: 'user',
            isActive: true,
            config: { server_url: SERVER, user_login: true },
        })
        const stored = await credentialsOf(source!.id)
        expect(stored).toMatchObject({ userId: mia.id, principalEmail: 'mia', config: {} })
        expect(JSON.stringify(stored)).not.toContain('right')
        expect(decryptConfig(stored!.credentials)).toEqual(LOGIN)

        const check = managerCalls.find((call) => call.url.endsWith('/action'))
        expect(check?.body).toMatchObject({
            user_id: mia.id,
            action: 'validate_credentials',
            transient_credentials: { credentials: LOGIN, config: { server_url: SERVER } },
        })
        expect(managerCalls.at(-1)?.url).toBe(`http://cm.test/sync/${source!.id}`)
    })

    it('needs an admin to allow it, and a server from the list', async () => {
        expect(await connectAs(mia)).toBe(403)
        await allow([SERVER], false)
        expect(await connectAs(mia)).toBe(403)
        await allow([SERVER])
        expect(await connectAs(mia, LOGIN, OTHER_SERVER)).toBe(403)
        expect(managerCalls.some((call) => call.url.endsWith('/action'))).toBe(false)
        expect(await sourceOf(mia)).toBeUndefined()
    })

    it('saves nothing for a refused login or a field the connector does not have', async () => {
        await allow([SERVER])
        expect(await connectAs(mia, { ...LOGIN, password: 'wrong' })).toBe(400)
        expect(await connectAs(mia, { username: 'mia' })).toBe(400)
        expect(await connectAs(mia, { ...LOGIN, server_url: OTHER_SERVER })).toBe(400)
        expect(await sourceOf(mia)).toBeUndefined()
    })

    it('allows one connection for each user', async () => {
        await allow([SERVER, OTHER_SERVER])
        const results = await Promise.all([connectAs(mia), connectAs(mia), connectAs(sam)])
        expect(results.slice(0, 2).sort()).toEqual([201, 409])
        expect(results[2]).toBe(201)
    })

    it('checks the list again after the server answered', async () => {
        await allow([SERVER])
        onLoginCheck = async () => {
            await allow([SERVER], false)
        }
        expect(await connectAs(mia)).toBe(403)
        expect(await sourceOf(mia)).toBeUndefined()
    })

    it('limits the attempts of a user and the refused logins of a server', async () => {
        await allow([SERVER])
        for (let i = 0; i < 10; i++) {
            expect(await connectAs(mia, { ...LOGIN, password: 'wrong' })).toBe(400)
        }
        expect(await connectAs(mia)).toBe(429)
        expect(await connectAs(sam)).toBe(201)

        counts.set(`app-login:server:${SERVER}`, 50)
        expect(await connectAs(await insertUser('user'))).toBe(429)
    })
})

describe('changing the password', () => {
    it('keeps the username and the server, and only works for the owner', async () => {
        await allow([SERVER])
        await connectAs(mia)
        const source = await sourceOf(mia)
        const change = (user: object, login: object) =>
            statusOf(() => changeLogin(request(user, { login }, { sourceId: source!.id })))

        expect(await change(sam, { password: 'new' })).toBe(404)
        expect(await change(admin, { password: 'new' })).toBe(404)
        expect(await change(mia, { username: 'sam', password: 'new' })).toBe(400)
        expect(await change(mia, { password: 'wrong' })).toBe(400)
        expect(decryptConfig((await credentialsOf(source!.id))!.credentials)).toEqual(LOGIN)

        expect(await change(mia, { password: 'new' })).toBe(200)
        expect(decryptConfig((await credentialsOf(source!.id))!.credentials)).toEqual({
            username: 'mia',
            password: 'new',
        })
    })
})

describe('admin settings', () => {
    it('are only for admins and only take server addresses', async () => {
        const body = { enabled: true, servers: [SERVER] }
        expect(await statusOf(() => saveSettings(request(mia, body)))).toBe(403)
        for (const server of ['ftp://x.test', 'https://a:b@x.test', 'https://x.test?a=1', 'x']) {
            const bad = { enabled: true, servers: [server] }
            expect(await statusOf(() => saveSettings(request(admin, bad)))).toBe(400)
        }
        expect(
            await statusOf(() => saveSettings(request(admin, { enabled: true, servers: [] }))),
        ).toBe(400)
    })

    it('ask before they remove connections, and then remove only the refused ones', async () => {
        await allow([SERVER, `${OTHER_SERVER}/`])
        await connectAs(mia)
        await connectAs(sam, LOGIN, OTHER_SERVER)
        const removed = (await sourceOf(mia))!

        const asked = await allow([OTHER_SERVER])
        expect(asked.status).toBe(409)
        expect(await asked.json()).toEqual({ saved: false, affectedUsers: 1 })
        expect(await sourceOf(mia)).toBeDefined()
        expect(await connectAs(await insertUser('user'))).toBe(201)

        // One more user connected after the admin saw the number.
        expect((await allow([OTHER_SERVER], true, 1)).status).toBe(409)
        expect((await allow([OTHER_SERVER], true, 2)).status).toBe(200)
        expect(await sourceOf(mia)).toBeUndefined()
        expect(await credentialsOf(removed.id)).toBeUndefined()
        expect(await sourceOf(sam)).toBeDefined()

        await connectAs(mia, LOGIN, OTHER_SERVER)
        expect((await allow([OTHER_SERVER], false, 1)).status).toBe(409)
        expect((await allow([OTHER_SERVER], false, 2)).status).toBe(200)
        expect(await sourceOf(sam)).toBeUndefined()
    })

    it('can still be turned off for a hidden connector', async () => {
        await allow([SERVER])
        await connectAs(mia)
        hiddenConnectors.push('nextcloud')
        try {
            expect(await connectAs(sam)).toBe(404)
            expect((await allow([SERVER], false, 1)).status).toBe(200)
            expect(await sourceOf(mia)).toBeUndefined()
        } finally {
            hiddenConnectors.length = 0
        }
    })

    it("leave the organization's own source alone", async () => {
        await allow([SERVER])
        const id = ulid()
        await getTestDb()
            .insert(schema.sources)
            .values({
                id,
                name: 'Files',
                sourceType: 'nextcloud',
                scope: 'org',
                config: { server_url: OTHER_SERVER },
                createdBy: admin.id,
            })
        expect((await allow([SERVER], false)).status).toBe(200)
        expect((await sourceOf(admin))?.id).toBe(id)
    })

    it('are not part of the general connector settings', async () => {
        await allow([SERVER])
        const configs = await (await listConfigs(request(admin, {}))).json()
        expect(configs).toEqual([])
        const body = { provider: 'user_login:nextcloud', config: { servers: [] } }
        expect(await statusOf(() => saveConfig(request(admin, body)))).toBe(400)
    })
})

describe('the owner-only setting', () => {
    it('cannot be set, changed or removed through the other APIs', async () => {
        const body = { name: 'X', sourceType: 'nextcloud', config: { user_login: true } }
        expect(await statusOf(() => createSource(request(admin, body)))).toBe(400)

        await allow([SERVER])
        await connectAs(mia)
        const source = (await sourceOf(mia))!
        await updateSourceById(source.id, { name: 'Mine', config: { server_url: OTHER_SERVER } })
        expect(await sourceOf(mia)).toMatchObject({ name: 'Mine', config: source.config })

        const [org] = await getTestDb()
            .insert(schema.sources)
            .values({
                id: ulid(),
                name: 'Files',
                sourceType: 'nextcloud',
                scope: 'org',
                config: {},
                createdBy: admin.id,
            })
            .returning()
        await updateSourceById(org.id, { config: { a: 1, user_login: true } })
        expect((await sourceOf(admin))?.config).toEqual({ a: 1 })
    })

    it('keeps admins from the settings and the login of the source', async () => {
        await allow([SERVER])
        await connectAs(mia)
        const source = (await sourceOf(mia))!
        const params = { sourceId: source.id }

        expect(await statusOf(() => nextcloudPage.default(request(admin, {}, params)))).toBe(404)
        const credentials = {
            sourceId: source.id,
            provider: 'nextcloud',
            authType: 'basic_auth',
            credentials: { username: 'admin', password: 'x' },
        }
        expect(await statusOf(() => saveCredentials(request(admin, credentials)))).toBe(403)

        const byId = request(admin, {}, params)
        byId.url.searchParams.set('sourceId', source.id)
        expect(await statusOf(() => deleteCredentials(byId))).toBe(403)
        expect(await statusOf(() => patchCredentials(request(admin, credentials)))).toBe(403)
        const changes = [
            [changeInterval, { syncIntervalSeconds: 600 }],
            [allowWrites, { allowWriteTools: false }],
            [startSync, {}],
            [disconnect, {}],
            [deleteSource, {}],
        ] as const
        for (const [handler, body] of changes) {
            expect(await statusOf(() => handler(request(admin, body, params)))).toBe(403)
        }
        expect(await sourceOf(mia)).toEqual(source)
        expect(await credentialsOf(source.id)).toBeDefined()

        const configSeenBy = async (user: object) =>
            (await (await listSources(request(user, {}))).json())[0].config
        expect(await configSeenBy(admin)).toEqual({})
        expect(await configSeenBy(mia)).toEqual(source.config)

        const namesThroughKeyOf = async (user: object) =>
            (await (await listSourcesV1(request(user, {}))).json()).sources.map(
                (item: { id: string }) => item.id,
            )
        expect(await namesThroughKeyOf(admin)).toEqual([])
        expect(await namesThroughKeyOf(mia)).toEqual([source.id])
        expect(await statusOf(() => deleteSource(request(mia, {}, params)))).toBe(200)
    })

    it('lets an admin remove the connection of a deactivated user', async () => {
        await allow([SERVER])
        await connectAs(mia)
        const source = (await sourceOf(mia))!
        const params = { sourceId: source.id }
        await getTestDb()
            .update(schema.user)
            .set({ isActive: false })
            .where(eq(schema.user.id, mia.id))

        expect(await statusOf(() => deleteSource(request(sam, {}, params)))).toBe(403)
        expect(await sourceOf(mia)).toBeDefined()
        expect(await statusOf(() => deleteSource(request(admin, {}, params)))).toBe(200)
        expect(await sourceOf(mia)).toBeUndefined()
        expect(await credentialsOf(source.id)).toBeUndefined()
    })
})

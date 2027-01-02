import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createClient } from 'redis'
import { createHash } from 'crypto'
import { eq } from 'drizzle-orm'
import { isHttpError, isRedirect, type RequestEvent } from '@sveltejs/kit'
import { ulid } from 'ulid'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import {
    startTestDb,
    startTestRedis,
    stopTestDb,
    getTestDb,
    createTestUser,
} from '../db/test-setup'
import * as schema from '../db/schema'

let redis: ReturnType<typeof createClient>

const { oauthConfig } = vi.hoisted(() => ({
    oauthConfig: {
        provider: 'google',
        credential_provider: undefined as string | undefined,
        supports_org_oauth: true,
        scopes: { google_drive: { read: ['read'], write: ['read', 'write'] } },
    },
}))

vi.hoisted(() => {
    process.env.ENCRYPTION_KEY ??= 'test-encryption-key-that-is-long-enough-for-aes-256'
    process.env.ENCRYPTION_SALT ??= '00112233445566778899aabbccddeeff'
})

// Repositories capture `db` when their module loads, before the test database exists.
vi.mock('$lib/server/db', () => ({
    db: new Proxy({}, { get: (_target, prop) => Reflect.get(getTestDb(), prop) }),
}))
vi.mock('$lib/server/redis', () => ({ getRedisClient: async () => redis }))

// The provider side is faked: no OAuth app or connector manifest is needed. State
// handling, ticket and browser checks, and credential storage are real.
vi.mock('$lib/server/oauth/connectorOAuth', async (importOriginal) => {
    const actual = await importOriginal<typeof import('$lib/server/oauth/connectorOAuth')>()
    const { OAuthStateManager } = await import('$lib/server/oauth/state')
    const authorize = async (
        type: 'user_read' | 'user_write' | 'org_source',
        args: { sourceId: string; sourceType: string; userId: string; returnTo?: string },
    ) => {
        const { stateToken } = await OAuthStateManager.createState(
            'google',
            'http://localhost/api/oauth/callback',
            args.userId,
            {
                flow: {
                    type,
                    sourceId: args.sourceId,
                    sourceType: args.sourceType,
                    returnTo: args.returnTo,
                },
                provider: 'google',
                requiredScopes: ['read'],
                strictScopeCheck: false,
            },
        )
        return {
            url: `https://provider.example/authorize?state=${stateToken}`,
            requiredScopes: ['read'],
            stateToken,
        }
    }
    return {
        ...actual,
        getOAuthConfigForSource: async () => oauthConfig,
        isProviderConfigured: async () => true,
        generateAuthUrlForUserRead: (args: Parameters<typeof authorize>[1]) =>
            authorize('user_read', args),
        generateAuthUrlForUserWrite: (args: Parameters<typeof authorize>[1]) =>
            authorize('user_write', args),
        generateAuthUrlForOrgSource: (args: Parameters<typeof authorize>[1]) =>
            authorize('org_source', args),
        requestOAuthCredentialValidation: async () => null,
        exchangeCodeAndIdentify: async (_code: string, stateToken: string) => {
            const state = await OAuthStateManager.validateAndConsumeState(stateToken)
            if (!state) throw new Error('Invalid or expired OAuth state')
            return {
                tokens: { access_token: 'access', token_type: 'Bearer', scope: 'read' },
                state,
                principalEmail: 'person@provider.example',
                config: oauthConfig,
                clientCreds: {},
                userinfo: null,
            }
        },
    }
})

const startRoute = await import('../../../routes/api/oauth/start/+server')
const startLinkRoute = await import('../../../routes/api/oauth/start-link/+server')
const linkStatusRoute = await import('../../../routes/api/oauth/start-link/[linkId]/+server')
const beginRoute = await import('../../../routes/oauth/begin/+page.server')
const callbackRoute = await import('../../../routes/api/oauth/callback/+server')
const { OAUTH_LINK_COOKIE } = await import('./startLink')

let db: PostgresJsDatabase<typeof schema>

beforeAll(async () => {
    db = await startTestDb()
    redis = createClient({ url: await startTestRedis() })
    await redis.connect()
})

afterAll(async () => {
    await redis.quit()
    await stopTestDb()
})

interface TestUser {
    id: string
    email: string
    role: string
}

let alice: TestUser
let bob: TestUser
let aliceSource: string
let bobSource: string

async function makeUser(): Promise<TestUser> {
    const id = await createTestUser(db)
    return { id, email: `test-${id}@example.com`, role: 'user' }
}

async function makeSource(ownerId: string): Promise<string> {
    const id = ulid()
    await db.insert(schema.sources).values({
        id,
        name: 'Personal Drive',
        sourceType: 'google_drive',
        scope: 'user',
        createdBy: ownerId,
    })
    return id
}

beforeEach(async () => {
    alice = await makeUser()
    bob = await makeUser()
    aliceSource = await makeSource(alice.id)
    bobSource = await makeSource(bob.id)
})

class CookieJar {
    values = new Map<string, string>()
    get = (name: string) => this.values.get(name)
    set = (name: string, value: string) => void this.values.set(name, value)
    delete = (name: string) => void this.values.delete(name)
}

function makeEvent(options: {
    url: string
    method?: string
    body?: unknown
    user?: TestUser | null
    cookies?: CookieJar
    params?: Record<string, string>
}): RequestEvent {
    const url = new URL(options.url, 'http://localhost')
    return {
        url,
        params: options.params ?? {},
        request: new Request(url, {
            method: options.method ?? 'GET',
            headers: { 'content-type': 'application/json' },
            body: options.body === undefined ? undefined : JSON.stringify(options.body),
        }),
        locals: {
            user: options.user ?? null,
            session: options.user ? { id: 'session', userId: options.user.id } : null,
        },
        cookies: options.cookies ?? new CookieJar(),
        fetch: async () => new Response('{}', { status: 200 }),
        getClientAddress: () => '10.0.0.1',
    } as unknown as RequestEvent
}

async function thrown(fn: () => unknown): Promise<unknown> {
    try {
        await fn()
    } catch (err) {
        return err
    }
    throw new Error('expected a throw')
}

async function createLink(user: TestUser, params: Record<string, string>) {
    const response = await startLinkRoute.POST(
        makeEvent({
            url: '/api/oauth/start-link',
            method: 'POST',
            body: params,
            user,
        }) as never,
    )
    const body = (await response.json()) as { url: string; link_id: string }
    return { ticket: new URL(body.url, 'http://localhost').searchParams.get('ticket')!, ...body }
}

async function begin(ticket: string, cookies = new CookieJar()) {
    return thrown(() =>
        beginRoute.actions.default(
            makeEvent({
                url: `/oauth/begin?ticket=${encodeURIComponent(ticket)}`,
                method: 'POST',
                cookies,
            }) as never,
        ),
    )
}

function openBeginPage(ticket: string, user: TestUser | null = null) {
    return beginRoute.load(
        makeEvent({ url: `/oauth/begin?ticket=${encodeURIComponent(ticket)}`, user }) as never,
    )
}

async function callback(query: Record<string, string>, cookies: CookieJar, user?: TestUser) {
    return thrown(() =>
        callbackRoute.GET(
            makeEvent({
                url: `/api/oauth/callback?${new URLSearchParams(query)}`,
                cookies,
                user,
            }) as never,
        ),
    )
}

async function linkStatus(linkId: string, user: TestUser) {
    return thrown(async () => {
        const response = await linkStatusRoute.GET(
            makeEvent({
                url: `/api/oauth/start-link/${linkId}`,
                user,
                params: { linkId },
            }) as never,
        )
        throw await response.json()
    })
}

const userRead = (sourceId: string) => ({ source_id: sourceId, flow: 'user_read' })

describe('OAuth start links', () => {
    it('start the flow once, in a browser with no workspace session', async () => {
        const { ticket, url } = await createLink(alice, userRead(aliceSource))
        expect(url).toMatch(/^\/oauth\/begin\?ticket=/)

        const cookies = new CookieJar()
        const first = await begin(ticket, cookies)
        expect(isRedirect(first) && first.location).toMatch(
            /^https:\/\/provider\.example\/authorize\?state=/,
        )
        expect(cookies.get(OAUTH_LINK_COOKIE)).toBeTruthy()

        const second = await begin(ticket)
        expect(isHttpError(second, 410)).toBe(true)
    })

    it("ask whose Omni the account goes to, and refuse another user's browser", async () => {
        const { ticket } = await createLink(alice, userRead(aliceSource))
        expect(await openBeginPage(ticket)).toEqual({ email: alice.email })

        const otherUser = await thrown(() => openBeginPage(ticket, bob))
        expect(isHttpError(otherUser, 403)).toBe(true)

        // Neither spent the ticket.
        expect(isRedirect(await begin(ticket))).toBe(true)
    })

    it('expire after two minutes', async () => {
        const { ticket } = await createLink(alice, userRead(aliceSource))
        const key = `oauth-link-ticket:${createHash('sha256').update(ticket).digest('hex')}`
        const ttl = await redis.ttl(key)
        expect(ttl).toBeGreaterThan(110)
        expect(ttl).toBeLessThanOrEqual(120)

        await redis.pExpire(key, 1)
        await new Promise((r) => setTimeout(r, 20))
        expect(isHttpError(await begin(ticket), 410)).toBe(true)
    })

    it("are refused for another user's source", async () => {
        const result = await thrown(() => createLink(alice, userRead(bobSource)))
        expect(isHttpError(result, 403)).toBe(true)
    })

    it('re-check the source when redeemed, for the user who made the link', async () => {
        const { createStartLink } = await import('./startLink')
        // A ticket that skipped the start-link checks, e.g. made before the source changed hands.
        const { ticket, linkId } = await createStartLink(alice.id, userRead(bobSource))

        expect(isHttpError(await begin(ticket), 403)).toBe(true)
        expect(await linkStatus(linkId, alice)).toMatchObject({ status: 'done', ok: false })
    })

    it('finish in the callback without a session and report back to the app', async () => {
        const { ticket, link_id } = await createLink(alice, userRead(aliceSource))
        const cookies = new CookieJar()
        const started = await begin(ticket, cookies)
        if (!isRedirect(started)) throw started
        const state = new URL(started.location).searchParams.get('state')!

        expect(await linkStatus(link_id, alice)).toEqual({ status: 'pending' })
        expect(await linkStatus(link_id, bob)).toMatchObject({ status: 404 })

        const done = await callback({ code: 'code', state }, cookies)
        if (!isRedirect(done)) throw done
        expect(done.location).toBe('/oauth/done?ok=true')

        expect(await linkStatus(link_id, alice)).toMatchObject({
            status: 'done',
            ok: true,
            sourceId: aliceSource,
        })
        const stored = await db.query.serviceCredentials.findFirst({
            where: (c, { and, eq }) => and(eq(c.sourceId, aliceSource), eq(c.userId, alice.id)),
        })
        expect(stored).toBeDefined()
    })

    it('need the browser that opened the link for a session-less callback', async () => {
        const { ticket } = await createLink(alice, userRead(aliceSource))
        const started = await begin(ticket, new CookieJar())
        if (!isRedirect(started)) throw started
        const state = new URL(started.location).searchParams.get('state')!

        const otherBrowser = new CookieJar()
        otherBrowser.set(OAUTH_LINK_COOKIE, 'x'.repeat(43))
        expect(isHttpError(await callback({ code: 'code', state }, otherBrowser), 401)).toBe(true)
        expect(isHttpError(await callback({ code: 'code', state }, new CookieJar()), 401)).toBe(
            true,
        )
    })

    it('report a declined consent to the app', async () => {
        const { ticket, link_id } = await createLink(alice, userRead(aliceSource))
        const cookies = new CookieJar()
        const started = await begin(ticket, cookies)
        if (!isRedirect(started)) throw started
        const state = new URL(started.location).searchParams.get('state')!

        const done = await callback({ error: 'access_denied', state }, cookies)
        expect(isRedirect(done) && done.location).toBe(
            '/oauth/done?ok=false&message=Access+was+declined.',
        )
        expect(await linkStatus(link_id, alice)).toMatchObject({
            status: 'done',
            ok: false,
            location: '/settings/integrations?error=oauth_denied',
        })
    })
})

describe('browser OAuth flow', () => {
    it('still starts with the session and finishes in the callback with it', async () => {
        const started = await thrown(() =>
            startRoute.GET(
                makeEvent({
                    url: `/api/oauth/start?${new URLSearchParams(userRead(aliceSource))}`,
                    user: alice,
                }) as never,
            ),
        )
        if (!isRedirect(started)) throw started
        const state = new URL(started.location).searchParams.get('state')!

        const done = await callback({ code: 'code', state }, new CookieJar(), alice)
        expect(isRedirect(done) && done.location).toBe(
            `/oauth/done?ok=true&sourceId=${aliceSource}`,
        )
    })

    it('asks for write scopes when the connector names no read scopes', async () => {
        const declared = oauthConfig.scopes.google_drive
        oauthConfig.scopes.google_drive = { read: [], write: ['write'] }
        try {
            const started = await thrown(() =>
                startRoute.GET(
                    makeEvent({
                        url: `/api/oauth/start?source_id=${aliceSource}`,
                        user: alice,
                    }) as never,
                ),
            )
            if (!isRedirect(started)) throw started
            const state = new URL(started.location).searchParams.get('state')!
            await callback({ code: 'code', state }, new CookieJar(), alice)
        } finally {
            oauthConfig.scopes.google_drive = declared
        }
        const [credential] = await db
            .select()
            .from(schema.serviceCredentials)
            .where(eq(schema.serviceCredentials.sourceId, aliceSource))
        expect(credential.config).toMatchObject({ access: 'write' })
    })

    it('accepts an approval for the provider that is saved with the sign-in', async () => {
        const chatId = ulid()
        const approvalId = ulid()
        await db.insert(schema.chats).values({ id: chatId, userId: alice.id })
        await db.insert(schema.toolApprovals).values({
            id: approvalId,
            chatId,
            userId: alice.id,
            toolName: 'acme__change',
            toolInput: {},
            approvalType: 'oauth',
            sourceId: aliceSource,
            sourceType: 'google_drive',
            provider: 'remote_mcp',
        })
        const start = () =>
            thrown(() =>
                startRoute.GET(
                    makeEvent({
                        url: `/api/oauth/start?source_id=${aliceSource}&approval_id=${approvalId}&chat_id=${chatId}`,
                        user: alice,
                    }) as never,
                ),
            )

        expect(isHttpError(await start(), 400)).toBe(true)
        oauthConfig.credential_provider = 'remote_mcp'
        try {
            expect(isRedirect(await start())).toBe(true)
        } finally {
            oauthConfig.credential_provider = undefined
        }
    })

    it.each([
        ['the write tools are on', { read_only: false }, {}, 'write'],
        ['the write tools are off', { read_only: true }, {}, 'read'],
        ['nobody turned the write tools on', {}, {}, 'read'],
        ['the address asks to write with the write tools off', {}, { flow: 'user_write' }, 'read'],
        ['the address names an access', {}, { access: 'write' }, 'read'],
        [
            'the address asks to read with the write tools on',
            { read_only: false },
            { flow: 'user_read', access: 'write' },
            'read',
        ],
    ])('saves the access it asked for when %s', async (_, config, params, access) => {
        await db.update(schema.sources).set({ config }).where(eq(schema.sources.id, aliceSource))
        const query = new URLSearchParams({ source_id: aliceSource, ...params } as Record<
            string,
            string
        >)
        const started = await thrown(() =>
            startRoute.GET(makeEvent({ url: `/api/oauth/start?${query}`, user: alice }) as never),
        )
        if (!isRedirect(started)) throw started
        const state = new URL(started.location).searchParams.get('state')!

        await callback({ code: 'code', state, flow: 'user_write' }, new CookieJar(), alice)
        const [credential] = await db
            .select()
            .from(schema.serviceCredentials)
            .where(eq(schema.serviceCredentials.sourceId, aliceSource))
        expect(credential.config).toEqual({ access, granted_scopes: ['read'] })
    })

    it("still refuses another user's source", async () => {
        const result = await thrown(() =>
            startRoute.GET(
                makeEvent({
                    url: `/api/oauth/start?${new URLSearchParams(userRead(bobSource))}`,
                    user: alice,
                }) as never,
            ),
        )
        expect(isHttpError(result, 403)).toBe(true)
    })
})

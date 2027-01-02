// Runs the OAuth callback against Postgres, with the provider's token exchange faked.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { and, eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'

process.env.ENCRYPTION_KEY = 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT = 'test-salt-16-chars-min'
const WEB_SECRET = 'web-secret-0123456789abcdef0123456789'
process.env.WEB_SERVICE_SECRET = WEB_SECRET

const { oauth, states } = vi.hoisted(() => ({
    oauth: { exchange: vi.fn() },
    states: new Map<string, unknown>(),
}))

vi.unmock('$lib/server/service-secret')
vi.mock('$env/dynamic/private', () => ({ env: process.env }))
vi.mock('$lib/server/db', () => ({
    get db() {
        return getTestDb()
    },
}))
vi.mock('$lib/server/config', () => {
    const config = {
        services: { connectorManagerUrl: 'http://cm.test', aiServiceUrl: 'http://ai.test' },
        app: { publicUrl: 'http://omni.test' },
    }
    return { getConfig: () => config, app: config.app, config }
})
vi.mock('$lib/server/redis', () => ({
    getRedisClient: async () => ({
        get: async () => null,
        set: async () => 'OK',
        setEx: async () => 'OK',
        del: async () => 0,
        getDel: async () => null,
    }),
}))
vi.mock('$lib/server/oauth/connectorOAuth', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    getOAuthManifestForSourceType: vi.fn(async () => null),
    getOAuthConfigForSource: vi.fn(async () => null),
    exchangeCodeAndIdentify: oauth.exchange,
    requestOAuthCredentialValidation: vi.fn(async () => null),
}))
vi.mock('$lib/server/oauth/state', () => ({
    OAuthStateManager: { getState: vi.fn(async (token: string) => states.get(token) ?? null) },
}))

const admin = { id: ulid(), email: 'admin@example.com', role: 'admin', isActive: true }
const calls: { url: string; body: unknown; secret: string | null }[] = []

async function fakeFetch(input: string | URL | Request, init?: RequestInit): Promise<Response> {
    const url = String(input)
    calls.push({
        url,
        body: init?.body ? JSON.parse(String(init.body)) : null,
        secret: new Headers(init?.headers).get('omni-caller-secret'),
    })
    return Response.json({})
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function callback(query: string, user: object | null = admin): any {
    const url = new URL(`http://omni.test/api/oauth/callback${query}`)
    return {
        request: new Request(url),
        url,
        params: {},
        locals: { user, session: user ? { id: 'session-1' } : undefined, requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
        cookies: { get: () => undefined, set: () => {}, delete: () => {} },
        fetch: fakeFetch,
    }
}

/** The callback's redirect target, or its HTTP error status. */
async function run(event: unknown): Promise<string | number> {
    const route = await import('./+server')
    try {
        await route.GET(event as Parameters<typeof route.GET>[0])
    } catch (thrown) {
        if (thrown && typeof thrown === 'object' && 'location' in thrown) {
            return String((thrown as { location: string }).location)
        }
        if (thrown && typeof thrown === 'object' && 'status' in thrown) {
            return Number((thrown as { status: number }).status)
        }
        throw thrown
    }
    throw new Error('The callback returned without redirecting')
}

interface GrantedScopes {
    /** What the provider's token response says. Null leaves it out. */
    scope?: string | null
    requiredScopes?: string[]
    requestedScopes?: string[]
    /** What the connector declares. */
    scopes?: { read: string[]; write: string[] }
    credentialProvider?: string
}

function exchangeFor(
    flow: Record<string, unknown>,
    {
        scope = 'read write',
        requiredScopes = ['read'],
        requestedScopes,
        scopes = { read: ['read'], write: ['write'] },
        credentialProvider,
    }: GrantedScopes = {},
) {
    oauth.exchange.mockResolvedValue({
        tokens: { access_token: 'access', refresh_token: 'refresh', scope: scope ?? undefined },
        state: {
            user_id: admin.id,
            metadata: {
                flow,
                requiredScopes,
                requestedScopes,
                strictScopeCheck: flow.type === 'user_write',
            },
        },
        principalEmail: 'me@example.com',
        config: {
            provider: 'fake',
            credential_provider: credentialProvider,
            token_endpoint: 'http://token.test',
            scopes: { pullfiles: scopes },
        },
        clientCreds: { clientId: 'client', clientSecret: 'secret' },
        userinfo: {},
    })
}

async function insertSource(values: Partial<typeof schema.sources.$inferInsert> = {}) {
    const [row] = await getTestDb()
        .insert(schema.sources)
        .values({
            id: ulid(),
            name: 'Files',
            sourceType: 'pullfiles',
            scope: 'org',
            config: {},
            createdBy: admin.id,
            isActive: true,
            ...values,
        })
        .returning()
    return row
}

const syncCalls = () => calls.filter((c) => c.url === 'http://cm.test/sync')

beforeAll(async () => {
    await startTestDb()
    const db = getTestDb()
    await db.insert(schema.user).values({
        id: admin.id,
        email: admin.email,
        passwordHash: 'hash',
        role: 'admin',
    })
    for (const [id, deliveryMode] of [
        ['pullfiles', 'pull'],
        ['pushfiles', 'push'],
    ] as const) {
        await db
            .insert(schema.connectors)
            .values({ id, displayName: id, origin: 'built_in', deliveryMode })
            .onConflictDoNothing()
        await db
            .insert(schema.sourceTypes)
            .values({ slug: id, connectorId: id })
            .onConflictDoNothing()
    }
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(() => {
    calls.length = 0
    states.clear()
    oauth.exchange.mockReset()
    vi.stubGlobal('fetch', vi.fn(fakeFetch))
})

describe('an admin connecting an org source', () => {
    it('saves the login and starts the first full sync', async () => {
        const source = await insertSource()
        exchangeFor({
            type: 'org_source',
            sourceId: source.id,
            returnTo: `/admin/settings/integrations/x/${source.id}`,
        })

        expect(await run(callback('?code=c&state=s'))).toBe(
            `/admin/settings/integrations/x/${source.id}`,
        )
        const creds = await getTestDb()
            .select()
            .from(schema.serviceCredentials)
            .where(eq(schema.serviceCredentials.sourceId, source.id))
        expect(creds).toHaveLength(1)
        expect(creds[0].userId).toBeNull()
        expect(syncCalls()).toEqual([
            {
                url: 'http://cm.test/sync',
                body: { source_id: source.id, sync_mode: 'full' },
                secret: WEB_SECRET,
            },
        ])
    })

    it("doesn't sync a push source or one with syncing turned off", async () => {
        const push = await insertSource({ sourceType: 'pushfiles' })
        exchangeFor({ type: 'org_source', sourceId: push.id })
        await run(callback('?code=c&state=s'))
        const off = await insertSource({ config: { sync_enabled: false } })
        exchangeFor({ type: 'org_source', sourceId: off.id })
        await run(callback('?code=c&state=s'))

        expect(syncCalls()).toEqual([])
    })

    it('turns on a source that was created switched off, as Google Ads setup does', async () => {
        const source = await insertSource({ isActive: false })
        exchangeFor({ type: 'org_source', sourceId: source.id })
        await run(callback('?code=c&state=s'))

        const [row] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(eq(schema.sources.id, source.id))
        expect(row.isActive).toBe(true)
        expect(syncCalls()).toHaveLength(1)
    })

    it('leaves a paused source paused when signing in again', async () => {
        const source = await insertSource({ isActive: false })
        exchangeFor({ type: 'org_source', sourceId: source.id })
        await run(callback('?code=c&state=s'))
        await getTestDb()
            .update(schema.sources)
            .set({ isActive: false })
            .where(eq(schema.sources.id, source.id))
        exchangeFor({ type: 'org_source', sourceId: source.id })
        await run(callback('?code=c&state=s'))

        const [row] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(eq(schema.sources.id, source.id))
        expect(row.isActive).toBe(false)
    })

    it('leaves a paused source paused when signing in again', async () => {
        const source = await insertSource({ isActive: false })
        exchangeFor({ type: 'org_source', sourceId: source.id })
        await run(callback('?code=c&state=s'))
        await getTestDb()
            .update(schema.sources)
            .set({ isActive: false })
            .where(eq(schema.sources.id, source.id))
        exchangeFor({ type: 'org_source', sourceId: source.id })
        await run(callback('?code=c&state=s'))

        const [row] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(eq(schema.sources.id, source.id))
        expect(row.isActive).toBe(false)
    })

    it('refuses a member', async () => {
        const source = await insertSource()
        exchangeFor({ type: 'org_source', sourceId: source.id })
        const member = { ...admin, role: 'user' }

        expect(await run(callback('?code=c&state=s', member))).toBe(403)
        expect(syncCalls()).toEqual([])
    })
})

describe('a user signing in to an org source', () => {
    async function recordedScopes(type: 'user_read' | 'user_write', scopes: GrantedScopes) {
        const source = await insertSource()
        exchangeFor({ type, sourceId: source.id }, scopes)
        const location = await run(callback('?code=c&state=s'))
        const [credential] = await getTestDb()
            .select()
            .from(schema.serviceCredentials)
            .where(eq(schema.serviceCredentials.sourceId, source.id))
        return { location, config: credential?.config }
    }

    it('records only the read scopes that the provider granted', async () => {
        const { config } = await recordedScopes('user_read', {
            scope: 'read write',
            requiredScopes: ['read', 'search'],
        })
        expect(config).toEqual({ access: 'read', granted_scopes: ['read'] })
    })

    it('records the requested scopes when the provider leaves the scope out', async () => {
        for (const type of ['user_read', 'user_write'] as const) {
            const { config } = await recordedScopes(type, { scope: null })
            expect(config).toEqual({
                access: type === 'user_write' ? 'write' : 'read',
                granted_scopes: ['read'],
            })
        }
    })

    it('saves a write sign-in when only an optional scope was refused', async () => {
        const scopes = {
            requiredScopes: ['read', 'sheets'],
            requestedScopes: ['read', 'sheets', 'docs'],
        }

        const refused = await recordedScopes('user_write', { ...scopes, scope: 'read sheets' })
        expect(refused.config).toEqual({ access: 'write', granted_scopes: ['read', 'sheets'] })

        const leftOut = await recordedScopes('user_write', { ...scopes, scope: null })
        expect(leftOut.config).toEqual({
            access: 'write',
            granted_scopes: ['read', 'sheets', 'docs'],
        })
    })

    it('saves nothing when a requested write scope was refused', async () => {
        const { location, config } = await recordedScopes('user_write', {
            scope: 'read docs',
            requiredScopes: ['read', 'write'],
            requestedScopes: ['read', 'write', 'docs'],
        })
        expect(location).toContain('ok=false')
        expect(config).toBeUndefined()
    })

    describe('again', () => {
        // Like GitHub, this app uses the same scopes for reading and writing.
        const scopes = {
            scope: 'api',
            requiredScopes: ['api'],
            scopes: { read: ['api'], write: ['api'] },
        }

        async function signIn(
            sourceId: string,
            type: 'user_read' | 'user_write',
            fields: Record<string, unknown> = {},
        ) {
            exchangeFor({ type, sourceId, ...fields }, scopes)
            const location = await run(callback('?code=c&state=s&access=write&flow=user_write'))
            const credentials = await getTestDb()
                .select()
                .from(schema.serviceCredentials)
                .where(eq(schema.serviceCredentials.sourceId, sourceId))
            expect(credentials).toHaveLength(1)
            return { location, config: credentials[0].config }
        }

        it('to read only leaves no write access behind, and says so', async () => {
            const source = await insertSource()
            const write = await signIn(source.id, 'user_write')
            expect(write.config).toEqual({ access: 'write', granted_scopes: ['api'] })

            const read = await signIn(source.id, 'user_read')
            expect(read.config).toEqual({ access: 'read', granted_scopes: ['api'] })
            expect(read.location).toBe(`/oauth/done?ok=true&sourceId=${source.id}&notice=read_only`)
        })

        it('says so on the page that the sign-in returns to', async () => {
            const source = await insertSource()
            await signIn(source.id, 'user_write')

            const { location } = await signIn(source.id, 'user_read', {
                returnTo: '/settings/integrations?success=connected',
            })
            expect(location).toBe('/settings/integrations?success=connected&notice=read_only')
        })

        it('says nothing when no write access is lost', async () => {
            const source = await insertSource()
            await signIn(source.id, 'user_read')

            expect((await signIn(source.id, 'user_read')).location).not.toContain('notice')
            expect((await signIn(source.id, 'user_write')).location).not.toContain('notice')
        })

        it.each([
            ['could write with the same scopes', ['api'], { read: ['api'], write: ['api'] }, true],
            ['allowed a write scope', ['r', 'w'], { read: ['r'], write: ['r', 'w'] }, true],
            ['allowed reading only', ['r', 'email'], { read: ['r'], write: ['r', 'w'] }, false],
            ['is from an app without writes', ['r'], { read: ['r'], write: [] }, false],
        ])('says so when an older sign-in %s', async (_, granted, declared, notice) => {
            const source = await insertSource()
            await signIn(source.id, 'user_read')
            await getTestDb()
                .update(schema.serviceCredentials)
                .set({ config: { granted_scopes: granted } })
                .where(eq(schema.serviceCredentials.sourceId, source.id))

            exchangeFor({ type: 'user_read', sourceId: source.id }, { scopes: declared })
            const location = String(await run(callback('?code=c&state=s')))
            expect(location.includes('notice=read_only')).toBe(notice)
        })

        it('keeps the earlier sign-in when the new one fails', async () => {
            const source = await insertSource()
            await signIn(source.id, 'user_write')

            oauth.exchange.mockRejectedValue(new Error('invalid_grant'))
            await run(callback('?code=c&state=s'))
            const [credential] = await getTestDb()
                .select()
                .from(schema.serviceCredentials)
                .where(eq(schema.serviceCredentials.sourceId, source.id))
            expect(credential.config).toMatchObject({ access: 'write' })
        })
    })
})

describe('a person connecting their own account', () => {
    it('creates a personal source and starts its first sync', async () => {
        exchangeFor({ type: 'connect_source', sourceTypes: ['pullfiles'] })

        expect(await run(callback('?code=c&state=s'))).toBe(
            '/settings/integrations?success=connected',
        )
        const [source] = await getTestDb()
            .select()
            .from(schema.sources)
            .where(and(eq(schema.sources.scope, 'user'), eq(schema.sources.createdBy, admin.id)))
        expect(source.isActive).toBe(true)
        const [credential] = await getTestDb()
            .select()
            .from(schema.serviceCredentials)
            .where(eq(schema.serviceCredentials.sourceId, source.id))
        expect(credential.config).toMatchObject({ access: 'read' })
        expect(calls.filter((c) => c.url.startsWith('http://cm.test/sync'))).toEqual([
            { url: `http://cm.test/sync/${source.id}`, body: null, secret: WEB_SECRET },
        ])
    })
})

describe('the provider turning the request down', () => {
    it('returns to where the flow started, with an error and nothing saved', async () => {
        states.set('s', {
            user_id: admin.id,
            metadata: { flow: { type: 'org_source', sourceId: 'x', returnTo: '/admin/here' } },
        })

        expect(await run(callback('?error=access_denied&state=s'))).toBe(
            '/admin/here?error=oauth_denied',
        )
        expect(oauth.exchange).not.toHaveBeenCalled()
        expect(syncCalls()).toEqual([])
    })

    it("doesn't use another user's return address", async () => {
        states.set('s', {
            user_id: ulid(),
            metadata: { flow: { type: 'org_source', sourceId: 'x', returnTo: '/admin/here' } },
        })

        expect(await run(callback('?error=access_denied&state=s'))).toBe(
            '/settings/integrations?error=oauth_denied',
        )
    })

    it('sends a failed exchange back with an error', async () => {
        oauth.exchange.mockRejectedValue(new Error('invalid_grant'))

        expect(await run(callback('?code=fake&state=unknown'))).toBe(
            '/settings/integrations?error=oauth_failed',
        )
    })
})

describe('a callback without a session', () => {
    it('is refused', async () => {
        expect(await run(callback('?code=c&state=s', null))).toBe(401)
        expect(oauth.exchange).not.toHaveBeenCalled()
    })
})

describe('authorizing a tool from a chat', () => {
    it.each([
        ['user_read', 'fake', undefined],
        ['user_write', 'fake', undefined],
        // Like a custom MCP server.
        ['user_write', 'shared', 'shared'],
    ])(
        "approves the chat's pending %s sign-in with %s and reports back",
        async (type, provider, credentialProvider) => {
            const db = getTestDb()
            const source = await insertSource()
            const chatId = ulid()
            await db.insert(schema.chats).values({ id: chatId, userId: admin.id })
            const approvalId = ulid()
            await db.insert(schema.toolApprovals).values({
                id: approvalId,
                chatId,
                userId: admin.id,
                toolName: 'pullfiles__write',
                toolInput: {},
                approvalType: 'oauth',
                sourceId: source.id,
                sourceType: 'pullfiles',
                provider,
            })
            exchangeFor(
                {
                    type,
                    sourceId: source.id,
                    sourceType: 'pullfiles',
                    approvalId,
                    approvalChatId: chatId,
                    returnTo: `/chat/${chatId}`,
                },
                { credentialProvider },
            )

            const location = await run(callback('?code=c&state=s'))

            expect(location).toBe(
                `/oauth/done?ok=true&sourceId=${source.id}&approvalId=${approvalId}`,
            )
            const [approval] = await db
                .select()
                .from(schema.toolApprovals)
                .where(eq(schema.toolApprovals.id, approvalId))
            expect(approval.status).toBe('approved')
            const creds = await db
                .select()
                .from(schema.serviceCredentials)
                .where(
                    and(
                        eq(schema.serviceCredentials.sourceId, source.id),
                        eq(schema.serviceCredentials.userId, admin.id),
                    ),
                )
            expect(creds).toHaveLength(1)
            expect(calls.some((c) => c.url === 'http://cm.test/oauth/credential-ready')).toBe(true)
            expect(syncCalls()).toEqual([])
        },
    )
})

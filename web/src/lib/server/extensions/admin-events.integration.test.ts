// Runs the real routes and form actions against Postgres and checks what a listener receives.
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { getTestDb, startTestDb, stopTestDb } from '$lib/server/db/test-setup'
import * as schema from '$lib/server/db/schema'
import type { OmniEvents } from './events'
import type { OmniServerExtension } from './types'

process.env.ENCRYPTION_KEY = 'test-encryption-key-that-is-at-least-32-chars'
process.env.ENCRYPTION_SALT = 'test-salt-16-chars-min'

const { extensions, oauth, redis } = vi.hoisted(() => ({
    extensions: [] as OmniServerExtension[],
    redis: new Map<string, string>(),
    oauth: { exchange: vi.fn() },
}))

vi.mock('./registry', () => ({ serverExtensions: extensions }))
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
vi.mock('$lib/server/limits', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    enforceLimit: vi.fn(async () => null),
}))
vi.mock('$lib/server/rateLimit', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    rateLimit: vi.fn(async () => ({ success: true })),
}))
vi.mock('$lib/server/password-reset', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    resetPasswordWithToken: vi.fn(async (token: string) =>
        token === 'SECRET-token'
            ? { ok: true, userId: 'user-9', email: 'nine@example.com' }
            : { ok: false },
    ),
}))
vi.mock('$lib/server/auth', () => ({
    invalidateUserSessions: vi.fn(),
    invalidateOtherUserSessions: vi.fn(),
    isLocalSignInMethod: () => true,
    markSessionSecondFactor: vi.fn(),
}))
vi.mock('$lib/server/redis', () => ({
    getRedisClient: async () => ({
        get: async (key: string) => redis.get(key) ?? null,
        setEx: async (key: string, _seconds: number, value: string) => redis.set(key, value),
        del: async (key: string) => redis.delete(key),
    }),
}))
// Only the WebAuthn check is faked: a registration named 'bad' is refused.
vi.mock('$lib/server/two-factor/passkeys', () => ({
    finishPasskeyRegistration: vi.fn(async (userId: string, response: { id: string }) => {
        if (response.id === 'bad') return null
        const { twoFactorRepository } = await import('$lib/server/db/two-factor')
        await twoFactorRepository.insertPasskey({
            id: response.id,
            userId,
            name: 'Laptop',
            publicKey: 'SECRET-public-key',
            counter: 0,
            transports: [],
        })
        return { name: 'Laptop', recoveryCodes: null }
    }),
}))
vi.mock('$lib/server/email/factory', () => ({
    getEmailProvider: vi.fn(async () => null),
    getEnvEmailConfig: vi.fn(() => null),
    resetEmailProvider: vi.fn(),
}))
vi.mock('$lib/server/oauth/connectorOAuth', async (importOriginal) => ({
    ...(await importOriginal<Record<string, unknown>>()),
    getOAuthManifestForSourceType: vi.fn(async () => null),
    getOAuthConfigForSource: vi.fn(async () => null),
    exchangeCodeAndIdentify: oauth.exchange,
    requestOAuthCredentialValidation: vi.fn(async () => null),
}))
vi.mock('$lib/server/oauth/state', () => ({
    OAuthStateManager: { getState: vi.fn(async () => null) },
}))

type Name = keyof OmniEvents
type Emitted = { name: Name; payload: OmniEvents[Name] }

const emitted: Emitted[] = []
// Everything ever emitted, to check at the end that no secret got out.
const everything: Emitted[] = []

const NAMES: Name[] = [
    'user.deleted',
    'user.passwordChanged',
    'user.twoFactorReset',
    'user.twoFactorChanged',
    'source.created',
    'source.updated',
    'source.disconnected',
    'source.deleted',
    'serviceCredentials.changed',
    'connectorConfig.changed',
    'provider.changed',
    'model.changed',
    'settings.changed',
]

const capture: OmniServerExtension = {
    id: 'capture',
    onAwaited: Object.fromEntries(
        NAMES.map((name) => [
            name,
            (payload: OmniEvents[Name]) => {
                emitted.push({ name, payload })
                everything.push({ name, payload })
            },
        ]),
    ),
}

const admin = { id: ulid(), email: 'admin@example.com', role: 'admin', isActive: true }
const actor = { type: 'user', id: admin.id, email: admin.email }

const testedRows: { found: boolean; isDeleted?: boolean; body: unknown }[] = []
let testsPass = true

// Stands in for the AI service and the connector manager.
async function fakeFetch(input: string | URL | Request, init?: RequestInit): Promise<Response> {
    const url = String(input)
    if (url.endsWith('/provider-catalog/embedding')) {
        return Response.json([
            {
                provider_type: 'openai',
                label: 'OpenAI',
                description: 'Embeddings',
                tier: 'core',
                featured: false,
                maintainer: null,
                docs_url: null,
                setup_notice: null,
                fields: [
                    {
                        key: 'api_key',
                        label: 'API key',
                        type: 'secret',
                        required: false,
                        default: null,
                        placeholder: null,
                        help: null,
                    },
                    {
                        key: 'model',
                        label: 'Model',
                        type: 'text',
                        required: false,
                        default: null,
                        placeholder: null,
                        help: null,
                    },
                ],
            },
        ])
    }
    if (url.endsWith('/validate')) {
        const { config, existing_config } = JSON.parse(String(init?.body))
        return Response.json({
            ok: true,
            error: null,
            config: { ...existing_config, ...config },
        })
    }
    // Provider tests name a saved row, and never carry an address or key.
    const tested = /\/(?:admin\/providers|provider-catalog\/embedding\/saved)\/(\w+)\/test$/.exec(
        url,
    )
    if (tested) {
        const table = url.includes('embedding') ? schema.embeddingProviders : schema.modelProviders
        const [row] = await getTestDb().select().from(table).where(eq(table.id, tested[1]))
        testedRows.push({ found: !!row, isDeleted: row?.isDeleted, body: init?.body })
        return Response.json({ ok: testsPass, error: testsPass ? null : 'refused' })
    }
    if (url.includes('/admin/')) return Response.json({ ok: true, models: [] })
    return Response.json({})
}

interface EventOptions {
    method?: string
    form?: Record<string, string>
    json?: unknown
    params?: Record<string, string>
    query?: string
    user?: object | null
}

/** A request event with only what the handlers under test read. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function request(options: EventOptions = {}): any {
    const headers: Record<string, string> = { 'user-agent': 'test-agent' }
    let body: FormData | string | undefined
    if (options.form) {
        body = new FormData()
        for (const [key, value] of Object.entries(options.form)) body.set(key, value)
    } else if (options.json !== undefined) {
        body = JSON.stringify(options.json)
        headers['content-type'] = 'application/json'
    }
    const url = new URL(`http://omni.test/x${options.query ?? ''}`)
    return {
        request: new Request(url, { method: options.method ?? 'POST', body, headers }),
        url,
        params: options.params ?? {},
        locals: {
            user: options.user === undefined ? admin : options.user,
            session: { id: 'session-1' },
            requestId: 'req-1',
        },
        getClientAddress: () => '10.0.0.1',
        cookies: { get: () => undefined, set: () => {}, delete: () => {} },
        fetch: fakeFetch,
    }
}

/** Runs a handler and returns what it emitted. Redirects and HTTP errors are not failures here. */
async function emittedBy(run: () => unknown): Promise<Emitted[]> {
    emitted.length = 0
    try {
        await run()
    } catch (error) {
        if (!(typeof error === 'object' && error !== null && 'status' in error)) throw error
    }
    return [...emitted]
}

function summary(events: Emitted[]): string[] {
    return events.map(({ name, payload }) => {
        const action = 'action' in payload ? `:${payload.action}` : ''
        return `${name}${action}`
    })
}

async function insertUser(role: 'admin' | 'user' = 'user', id = ulid()) {
    const [row] = await getTestDb()
        .insert(schema.user)
        .values({
            id,
            email: id === admin.id ? admin.email : `${id}@example.com`,
            passwordHash: 'old-hash',
            role,
        })
        .returning()
    return row
}

async function insertSource(values: Partial<typeof schema.sources.$inferInsert> = {}) {
    const [row] = await getTestDb()
        .insert(schema.sources)
        .values({
            id: ulid(),
            name: 'Files',
            sourceType: 'nextcloud',
            scope: 'org',
            config: {},
            createdBy: admin.id,
            isActive: true,
            ...values,
        })
        .returning()
    return row
}

beforeAll(async () => {
    await startTestDb()
    await insertUser('admin', admin.id)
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

afterAll(async () => {
    await stopTestDb()
})

beforeEach(() => {
    extensions.length = 0
    extensions.push(capture)
    vi.stubGlobal('fetch', vi.fn(fakeFetch))
})

describe('users', () => {
    it('reports password resets, two-step resets and deletions once each', async () => {
        const { actions } =
            await import('../../../routes/(admin)/admin/settings/user-management/+page.server')
        const target = await insertUser()
        const form = { userId: target.id }

        let temporaryPassword = ''
        const reset = await emittedBy(async () => {
            const result = await actions.resetPassword(request({ form }))
            temporaryPassword = (result as { password: string }).password
        })
        expect(temporaryPassword.length).toBeGreaterThan(8)
        expect(JSON.stringify(reset)).not.toContain(temporaryPassword)
        expect(reset).toMatchObject([
            {
                name: 'user.passwordChanged',
                payload: {
                    actor,
                    ip: '10.0.0.1',
                    requestId: 'req-1',
                    userId: target.id,
                    method: 'admin_reset',
                },
            },
        ])
        const twoFactor = await emittedBy(() => actions.resetTwoFactor(request({ form })))
        expect(summary(twoFactor)).toEqual(['user.twoFactorReset'])

        const deleted = await emittedBy(() => actions.deleteUser(request({ form })))
        expect(deleted).toMatchObject([
            { name: 'user.deleted', payload: { actor, userId: target.id, email: target.email } },
        ])

        expect(await emittedBy(() => actions.deleteUser(request({ form })))).toEqual([])
        expect(await emittedBy(() => actions.resetPassword(request({ form })))).toEqual([])
        expect(await emittedBy(() => actions.resetTwoFactor(request({ form })))).toEqual([])
        expect(
            await emittedBy(() => actions.deleteUser(request({ form: { userId: admin.id } }))),
        ).toEqual([])
    })

    it('reports people changing and resetting their own password', async () => {
        const change = await import('../../../routes/change-password/+page.server')
        const reset = await import('../../../routes/(public)/reset-password/+page.server')
        const { hashPassword } = await import('$lib/server/password-utils')
        const user = await insertUser()
        await getTestDb()
            .update(schema.user)
            .set({ passwordHash: await hashPassword('SECRET-old-password') })
            .where(eq(schema.user.id, user.id))
        const changeTo = (currentPassword: string) => () =>
            change.actions.default(
                request({
                    user,
                    form: {
                        currentPassword,
                        newPassword: 'SECRET-new-password',
                        confirmPassword: 'SECRET-new-password',
                    },
                }),
            )

        expect(await emittedBy(changeTo('SECRET-wrong'))).toEqual([])
        expect(await emittedBy(changeTo('SECRET-old-password'))).toMatchObject([
            {
                name: 'user.passwordChanged',
                payload: { method: 'self_service', actor: { id: user.id }, userId: user.id },
            },
        ])

        const resetWith = (token: string) => () =>
            reset.actions.default(
                request({
                    user: null,
                    form: {
                        token,
                        password: 'SECRET-reset-password',
                        confirmPassword: 'SECRET-reset-password',
                    },
                }),
            )
        expect(await emittedBy(resetWith('SECRET-expired'))).toEqual([])
        expect(await emittedBy(resetWith('SECRET-token'))).toMatchObject([
            {
                name: 'user.passwordChanged',
                payload: { method: 'reset_link', actor: { id: 'user-9' }, userId: 'user-9' },
            },
        ])
    })

    it('reports an API key as part of the actor', async () => {
        const { actions } =
            await import('../../../routes/(admin)/admin/settings/user-management/+page.server')
        const target = await insertUser()
        const [event] = await emittedBy(() =>
            actions.resetTwoFactor(
                request({ form: { userId: target.id }, user: { ...admin, apiKeyId: 'key-1' } }),
            ),
        )
        expect(event.payload.actor).toEqual({ ...actor, apiKeyId: 'key-1' })
    })
})

describe("a user's own two-step verification", () => {
    it('reports each change once, and whether two-step verification is still on', async () => {
        const security = await import('../../../routes/(settings)/settings/security/+page.server')
        const passkeys =
            await import('../../../routes/(settings)/settings/security/passkeys/+server')
        const { totpCode, totpStep, matchTotpCode } = await import('$lib/server/two-factor/totp')
        const row = await insertUser()
        const user = { ...row, authMethod: 'password' }
        const act = (form?: Record<string, string>) => {
            const event = request({ user, form: form ?? {} })
            event.locals.session = { id: 'session-1', secondFactor: true, method: 'password' }
            return event
        }
        const changed = (change: string, enabled: boolean) => [
            {
                name: 'user.twoFactorChanged',
                payload: {
                    actor: { type: 'user', id: user.id },
                    userId: user.id,
                    email: user.email,
                    change,
                    enabled,
                },
            },
        ]
        const register = (id: string) => () =>
            passkeys.POST(
                Object.assign(act(), {
                    request: new Request('http://omni.test/x', {
                        method: 'POST',
                        headers: { 'content-type': 'application/json' },
                        body: JSON.stringify({
                            response: { id, rawId: id, response: {}, type: 'public-key' },
                        }),
                    }),
                }),
            )

        // Nothing is set up yet, so there is nothing to change.
        expect(await emittedBy(() => security.actions.disableTotp(act()))).toEqual([])
        expect(await emittedBy(() => security.actions.regenerateRecoveryCodes(act()))).toEqual([])
        expect(
            await emittedBy(() => security.actions.deletePasskey(act({ id: 'missing' }))),
        ).toEqual([])

        await security.actions.startTotp(act())
        const secret = redis.get(`totp-setup:${user.id}`)!
        const code = totpCode(secret, totpStep(new Date()))
        const wrong = [...'0123456789']
            .map((digit) => digit.repeat(6))
            .find((guess) => matchTotpCode(secret, guess, new Date(), null) === null)!
        expect(await emittedBy(() => security.actions.confirmTotp(act({ code: wrong })))).toEqual(
            [],
        )
        expect(await emittedBy(() => security.actions.confirmTotp(act({ code })))).toMatchObject(
            changed('authenticator_added', true),
        )
        expect(await emittedBy(() => security.actions.confirmTotp(act({ code })))).toEqual([])

        // The only method can't be removed while the workspace requires one.
        const { setTwoFactorRequired } = await import('$lib/server/two-factor')
        await setTwoFactorRequired(true)
        expect(await emittedBy(() => security.actions.disableTotp(act()))).toEqual([])
        await setTwoFactorRequired(false)

        expect(
            await emittedBy(() => security.actions.regenerateRecoveryCodes(act())),
        ).toMatchObject(changed('recovery_codes_regenerated', true))

        expect(await emittedBy(register('bad'))).toEqual([])
        expect(await emittedBy(register('key-laptop'))).toMatchObject(
            changed('passkey_added', true),
        )

        expect(await emittedBy(() => security.actions.disableTotp(act()))).toMatchObject(
            changed('authenticator_removed', true),
        )
        expect(await emittedBy(() => security.actions.disableTotp(act()))).toEqual([])

        const remove = () => security.actions.deletePasskey(act({ id: 'key-laptop' }))
        expect(await emittedBy(remove)).toMatchObject(changed('passkey_removed', false))
        expect(await emittedBy(remove)).toEqual([])

        const events = everything.filter(({ name }) => name === 'user.twoFactorChanged')
        // Exactly these fields, so no code, secret or passkey id can travel along.
        for (const { payload } of events) {
            expect(Object.keys(payload).sort()).toEqual([
                'actor',
                'change',
                'email',
                'enabled',
                'ip',
                'occurredAt',
                'requestId',
                'userAgent',
                'userId',
            ])
        }
        const recorded = JSON.stringify(events)
        expect(recorded).not.toContain(secret)
        expect(recorded).not.toContain('key-laptop')
    })
})

describe('sources and credentials', () => {
    it('reports a source being created, updated, disconnected and deleted', async () => {
        const sources = await import('../../../routes/api/sources/+server')
        const source = await import('../../../routes/api/sources/[sourceId]/+server')
        const disconnect = await import('../../../routes/api/sources/[sourceId]/disconnect/+server')

        const [created] = await emittedBy(() =>
            sources.POST(
                request({
                    json: {
                        name: 'Team files',
                        sourceType: 'nextcloud',
                        scope: 'org',
                        isActive: true,
                    },
                }),
            ),
        )
        expect(created).toMatchObject({
            name: 'source.created',
            payload: { actor, name: 'Team files', sourceType: 'nextcloud', scope: 'org' },
        })
        const { sourceId } = created.payload as OmniEvents['source.created']
        const params = { sourceId }
        const patch = () =>
            source.PATCH(request({ method: 'PATCH', params, json: { syncIntervalSeconds: 7200 } }))

        const updated = await emittedBy(patch)
        expect(updated).toMatchObject([
            {
                name: 'source.updated',
                payload: { changes: [{ field: 'syncIntervalSeconds', value: 7200 }] },
            },
        ])
        expect(await emittedBy(patch)).toEqual([])

        const off = () => disconnect.POST(request({ params }))
        expect(summary(await emittedBy(off))).toEqual(['source.disconnected'])
        expect(await emittedBy(off)).toEqual([])

        const other = await insertSource()
        const gone = () =>
            source.DELETE(request({ method: 'DELETE', params: { sourceId: other.id } }))
        expect(summary(await emittedBy(gone))).toEqual(['source.deleted'])
        expect(await emittedBy(gone)).toEqual([])
        expect(
            await emittedBy(() => source.DELETE(request({ params: { sourceId: 'missing' } }))),
        ).toEqual([])
    })

    it('reports credentials by field name, never by value', async () => {
        const route = await import('../../../routes/api/service-credentials/+server')
        const source = await insertSource()
        const body = {
            sourceId: source.id,
            provider: 'nextcloud',
            authType: 'basic_auth',
            principalEmail: 'svc@example.com',
            credentials: { password: 'SECRET-password' },
            config: {},
            triggerSync: false,
        }

        const added = await emittedBy(() => route.POST(request({ json: body })))
        expect(added).toMatchObject([
            {
                name: 'serviceCredentials.changed',
                payload: { actor, sourceId: source.id, action: 'added', ownerUserId: null },
            },
        ])
        const replaced = await emittedBy(() =>
            route.POST(request({ json: { ...body, credentials: { password: 'SECRET-second' } } })),
        )
        expect(summary(replaced)).toEqual(['serviceCredentials.changed:updated'])

        const remove = () =>
            route.DELETE(request({ method: 'DELETE', query: `?sourceId=${source.id}` }))
        expect(summary(await emittedBy(remove))).toEqual(['serviceCredentials.changed:removed'])
        expect(await emittedBy(remove)).toEqual([])
        expect(await emittedBy(() => route.POST(request({ json: {} })))).toEqual([])
    })

    it('reports a settings page save as one source change and one credential change', async () => {
        const page =
            await import('../../../routes/(admin)/admin/settings/integrations/nextcloud/[sourceId]/+page.server')
        const source = await insertSource({ isActive: false })
        const save = () =>
            page.actions.default(
                request({
                    params: { sourceId: source.id },
                    form: {
                        enabled: 'on',
                        serverUrl: 'https://files.example.com',
                        username: 'svc',
                        password: 'SECRET-password',
                    },
                }),
            )

        const events = await emittedBy(save)
        expect(summary(events)).toEqual(['source.updated', 'serviceCredentials.changed:added'])
        expect(events[0].payload).toMatchObject({
            changes: expect.arrayContaining([
                { field: 'config.server_url' },
                { field: 'isActive', previous: false, value: true },
            ]),
        })
        // The same form again changes no setting, but does store the password again.
        expect(summary(await emittedBy(save))).toEqual(['serviceCredentials.changed:updated'])
    })

    it('reports a source a user turns off themselves', async () => {
        const page = await import('../../../routes/(settings)/settings/integrations/+page.server')
        const source = await insertSource({ sourceType: 'gmail', scope: 'user' })
        const disable = () => page.actions.disable(request({ form: { sourceId: source.id } }))

        expect(summary(await emittedBy(disable))).toEqual(['source.updated'])
        expect(await emittedBy(disable)).toEqual([])
    })

    it('reports sources and credentials from an OAuth connection', async () => {
        const route = await import('../../../routes/api/oauth/callback/+server')
        oauth.exchange.mockResolvedValue({
            tokens: { access_token: 'SECRET-access', refresh_token: 'SECRET-refresh' },
            state: {
                user_id: admin.id,
                metadata: {
                    flow: { type: 'connect_source', sourceTypes: ['nextcloud'] },
                    requiredScopes: ['read'],
                },
            },
            principalEmail: 'me@example.com',
            config: { provider: 'google', token_endpoint: 'http://token.test' },
            clientCreds: { clientId: 'client', clientSecret: 'SECRET-client' },
            userinfo: {},
        })
        const connect = () => route.GET(request({ method: 'GET', query: '?code=c&state=s' }))

        expect(summary(await emittedBy(connect))).toEqual([
            'source.created',
            'serviceCredentials.changed:added',
        ])
        expect(summary(await emittedBy(connect))).toEqual(['serviceCredentials.changed:updated'])
    })

    it('reports push sources', async () => {
        const push = await import('$lib/server/sources/push-sources')
        const { registerPushConnector } = await import('$lib/server/db/connectors')
        await registerPushConnector({
            id: 'push_test',
            displayName: 'Push test',
            sourceTypes: [{ slug: 'push_test' }],
        })
        let sourceId = ''
        const created = await emittedBy(async () => {
            const source = await push.createPushSource({
                name: 'Directory',
                sourceType: 'push_test',
                actor: { type: 'user', id: admin.id, email: admin.email, label: admin.email },
            })
            sourceId = source.id
        })
        expect(summary(created)).toEqual(['source.created'])

        const revoke = () => push.revokePushSource(sourceId)
        expect(await emittedBy(revoke)).toMatchObject([
            {
                name: 'source.disconnected',
                payload: { actor: { type: 'system', id: 'extension' } },
            },
        ])
        expect(await emittedBy(revoke)).toEqual([])
        expect(summary(await emittedBy(() => push.deletePushSource(sourceId)))).toEqual([
            'source.deleted',
        ])
    })

    it('reports connector config keys', async () => {
        const route = await import('../../../routes/api/connector-configs/+server')
        const save = (secret: string) =>
            route.POST(
                request({
                    json: {
                        provider: 'slack',
                        config: { oauth_client_id: 'id', oauth_client_secret: secret },
                    },
                }),
            )

        expect(summary(await emittedBy(() => save('SECRET-one')))).toEqual([
            'connectorConfig.changed:added',
        ])
        expect(await emittedBy(() => save('SECRET-two'))).toMatchObject([
            {
                name: 'connectorConfig.changed',
                payload: { actor, changes: [{ field: 'config.oauth_client_secret' }] },
            },
        ])
        expect(await emittedBy(() => save('SECRET-two'))).toEqual([])
    })
})

describe('providers and models', () => {
    it('reports model providers and their models', async () => {
        const { actions } = await import('../../../routes/(admin)/admin/settings/llm/+page.server')

        const [added] = await emittedBy(() =>
            actions.add(
                request({
                    form: { name: 'Claude', providerType: 'anthropic', apiKey: 'SECRET-llm' },
                }),
            ),
        )
        expect(added).toMatchObject({
            name: 'provider.changed',
            payload: { actor, category: 'model', action: 'added', name: 'Claude' },
        })
        const { providerId } = added.payload as OmniEvents['provider.changed']

        const edit = () =>
            actions.edit(
                request({ form: { id: providerId, name: 'Claude 2', apiKey: 'SECRET-new' } }),
            )
        expect(await emittedBy(edit)).toMatchObject([
            {
                payload: {
                    action: 'updated',
                    changes: expect.arrayContaining([
                        { field: 'config.apiKey' },
                        { field: 'name', previous: 'Claude', value: 'Claude 2' },
                    ]),
                },
            },
        ])
        expect(await emittedBy(edit)).toEqual([])

        const [model] = await emittedBy(() =>
            actions.addModel(
                request({ form: { providerId, modelId: 'm-1', displayName: 'Model one' } }),
            ),
        )
        expect(model).toMatchObject({
            name: 'model.changed',
            payload: { action: 'added', providerId, modelId: 'm-1' },
        })
        const id = (model.payload as OmniEvents['model.changed']).modelRecordId

        const makeDefault = () => actions.setDefaultModel(request({ form: { id } }))
        expect(summary(await emittedBy(makeDefault))).toEqual(['model.changed:updated'])
        expect(await emittedBy(makeDefault)).toEqual([])
        expect(
            summary(
                await emittedBy(() =>
                    actions.setModelTier(request({ form: { id, tier: 'fast' } })),
                ),
            ),
        ).toEqual(['model.changed:updated'])
        expect(
            summary(await emittedBy(() => actions.deleteModel(request({ form: { id } })))),
        ).toEqual(['model.changed:removed'])
        expect(
            summary(await emittedBy(() => actions.delete(request({ form: { id: providerId } })))),
        ).toEqual(['provider.changed:removed'])
        expect(
            await emittedBy(() => actions.delete(request({ form: { id: providerId } }))),
        ).toEqual([])
        expect(await emittedBy(() => actions.add(request({ form: {} })))).toEqual([])
    })

    it('reports embedding providers', async () => {
        const { actions } =
            await import('../../../routes/(admin)/admin/settings/embeddings/+page.server')
        const [added] = await emittedBy(() =>
            actions.add(
                request({
                    form: {
                        providerType: 'openai',
                        'config.api_key': 'SECRET-embed',
                        'config.model': 'small',
                    },
                }),
            ),
        )
        expect(added).toMatchObject({ payload: { category: 'embedding', action: 'added' } })
        const id = (added.payload as OmniEvents['provider.changed']).providerId

        expect(
            await emittedBy(() => actions.edit(request({ form: { id, 'config.model': 'large' } }))),
        ).toMatchObject([{ payload: { action: 'updated', changes: [{ field: 'config.model' }] } }])
        await getTestDb()
            .update(schema.embeddingProviders)
            .set({ isCurrent: false })
            .where(eq(schema.embeddingProviders.id, id))
        const current = () => actions.setCurrent(request({ form: { id } }))
        expect(summary(await emittedBy(current))).toEqual(['provider.changed:madeCurrent'])
        expect(await emittedBy(current)).toEqual([])
        expect(summary(await emittedBy(() => actions.delete(request({ form: { id } }))))).toEqual([
            'provider.changed:removed',
        ])
        expect(await emittedBy(() => actions.delete(request({ form: { id } })))).toEqual([])
        expect(await emittedBy(() => actions.add(request({ form: {} })))).toEqual([])
    })

    it('tests a new config through a temporary row and saves nothing when it fails', async () => {
        const llm = await import('../../../routes/(admin)/admin/settings/llm/+page.server')
        const embeddings =
            await import('../../../routes/(admin)/admin/settings/embeddings/+page.server')
        const count = async () => [
            await getTestDb().$count(schema.modelProviders),
            await getTestDb().$count(schema.embeddingProviders),
        ]
        const before = await count()
        testedRows.length = 0
        testsPass = false
        try {
            const results = [
                await llm.actions.add(
                    request({
                        form: {
                            name: 'Local',
                            providerType: 'openai_compatible',
                            apiUrl: 'http://10.0.0.1',
                        },
                    }),
                ),
                await embeddings.actions.add(
                    request({ form: { providerType: 'openai', 'config.model': 'small' } }),
                ),
            ]
            expect(results).toMatchObject([{ status: 400 }, { status: 400 }])
        } finally {
            testsPass = true
        }
        expect(testedRows).toEqual([
            { found: true, isDeleted: true, body: undefined },
            { found: true, isDeleted: true, body: undefined },
        ])
        expect(await count()).toEqual(before)
    })

    it('reports email providers', async () => {
        const { actions } =
            await import('../../../routes/(admin)/admin/settings/email/+page.server')
        const [added] = await emittedBy(() =>
            actions.add(
                request({
                    form: {
                        providerType: 'resend',
                        apiKey: 'SECRET-mail',
                        fromEmail: 'omni@example.com',
                    },
                }),
            ),
        )
        expect(added).toMatchObject({ payload: { category: 'email', action: 'added' } })
        const id = (added.payload as OmniEvents['provider.changed']).providerId

        expect(
            summary(
                await emittedBy(() =>
                    actions.edit(request({ form: { id, fromEmail: 'new@example.com' } })),
                ),
            ),
        ).toEqual(['provider.changed:updated'])
        expect(summary(await emittedBy(() => actions.delete(request({ form: { id } }))))).toEqual([
            'provider.changed:removed',
        ])
        expect(await emittedBy(() => actions.delete(request({ form: { id } })))).toEqual([])
    })
})

describe('settings', () => {
    it('reports sign-in and workspace settings, with values only for safe fields', async () => {
        const auth =
            await import('../../../routes/(admin)/admin/settings/authentication/+page.server')
        const memory = await import('../../../routes/(admin)/admin/settings/memory/+page.server')
        const configuration = await import('../../../routes/api/configuration/+server')

        const google = () =>
            auth.actions.update(
                request({
                    form: { enabled: 'true', clientId: 'id', clientSecret: 'SECRET-google' },
                }),
            )
        expect(await emittedBy(google)).toMatchObject([
            {
                name: 'settings.changed',
                payload: {
                    actor,
                    area: 'authentication',
                    setting: 'google',
                    changes: expect.arrayContaining([
                        { field: 'clientSecret' },
                        { field: 'enabled', previous: false, value: true },
                    ]),
                },
            },
        ])
        expect(await emittedBy(google)).toEqual([])

        const off = () => memory.actions.save(request({ form: { mode: 'off' } }))
        const on = () => memory.actions.save(request({ form: { mode: 'on' } }))
        await emittedBy(off)
        expect(await emittedBy(on)).toMatchObject([
            {
                payload: {
                    area: 'workspace',
                    changes: [{ field: 'value', previous: 'off', value: 'on' }],
                },
            },
        ])
        expect(await emittedBy(on)).toEqual([])

        const patch = (value: object) =>
            configuration.PATCH(
                request({
                    method: 'PATCH',
                    json: { scope: 'global', key: 'something_new', value },
                }),
            )
        expect(await emittedBy(() => patch({ token: 'SECRET-token' }))).toMatchObject([
            { payload: { setting: 'something_new', changes: [{ field: 'token' }] } },
        ])
    })
})

describe('other workspace settings', () => {
    it('reports document conversion and web access changes once', async () => {
        const docling =
            await import('../../../routes/(admin)/admin/settings/document-conversion/+page.server')
        const web = await import('../../../routes/(admin)/admin/settings/web-search/+page.server')
        const preset = () =>
            docling.actions.updateQualityPreset(request({ form: { preset: 'quality' } }))
        const block = () =>
            web.actions.savePolicy(request({ form: { blocklist: 'blocked.example.com' } }))

        expect(summary(await emittedBy(preset))).toEqual(['settings.changed'])
        expect(await emittedBy(preset)).toEqual([])
        expect(summary(await emittedBy(block))).toEqual(['settings.changed'])
        expect(await emittedBy(block)).toEqual([])
    })
})

describe('awaited listeners', () => {
    it.each([
        [
            'throws',
            () => {
                throw new Error('listener broke')
            },
        ],
        ['hangs', () => new Promise<void>(() => {})],
    ])('does not fail an action when one %s', async (_, listener) => {
        const { actions } =
            await import('../../../routes/(admin)/admin/settings/user-management/+page.server')
        extensions.push({ id: 'broken', onAwaited: { 'user.deleted': listener } })
        const target = await insertUser()

        const result = await actions.deleteUser(request({ form: { userId: target.id } }))

        expect(result).toMatchObject({ success: true })
    })
})

describe('payloads', () => {
    it('never carry a secret', () => {
        expect(everything.length).toBeGreaterThan(20)
        expect(JSON.stringify(everything)).not.toMatch(/SECRET|old-hash/)
    })
})

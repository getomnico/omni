import { and, eq, inArray, sql } from 'drizzle-orm'
import { error, type RequestEvent } from '@sveltejs/kit'
import { ulid } from 'ulid'
import { z } from 'zod'
import { db } from '$lib/server/db'
import { USER_LOGIN_CONFIG_PREFIX } from '$lib/server/db/connector-configs'
import { connectorConfigs, serviceCredentials, sources, type Source } from '$lib/server/db/schema'
import { getConfig } from '$lib/server/config'
import { fetchConnectorCatalog, isOfferedConnector } from '$lib/server/connector-catalog'
import { encryptConfig, decryptConfig } from '$lib/server/crypto/encryption'
import { getSourceTypeOwner } from '$lib/server/db/connectors'
import {
    changedFields,
    configFields,
    emitAdminEvent,
    emitCredentialsSaved,
    emitSourceEvent,
} from '$lib/server/extensions/admin-events'
import { limitLoginAttempts } from '$lib/server/limits'
import { logger } from '$lib/server/logger'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { serviceFetch } from '$lib/server/service-secret'
import { coveredSourceTypes, groupConnectors } from '$lib/connector-setup'
import { IntegrationType } from '$lib/types'
import {
    hasUserLogin,
    USER_LOGIN_MARKER,
    type UserLogin,
    type UserLoginSettings,
} from '$lib/user-login'

const CHECK_TIMEOUT_MS = 30_000
const MAX_VALUE_LENGTH = 1024

const settingsSchema = z.object({ enabled: z.boolean(), servers: z.array(z.string()) })
const checkResponseSchema = z.object({ result: z.object({ authenticated: z.boolean() }) })

type Transaction = Parameters<Parameters<typeof db.transaction>[0]>[0]

export interface UserLoginConnector {
    id: string
    name: string
    sourceType: string
    login: UserLogin
    offered: boolean
}

/** Also the hidden ones, so that connections from before can still be changed or removed. */
async function listUserLoginConnectors(): Promise<UserLoginConnector[]> {
    const catalog = await fetchConnectorCatalog()
    const offered = new Set(catalog.filter(isOfferedConnector).map((e) => e.manifest.connector_id))
    return groupConnectors(catalog).flatMap((connector) =>
        connector.userLogin
            ? [
                  {
                      id: connector.id,
                      name: connector.name,
                      sourceType: connector.sourceTypes[0],
                      login: connector.userLogin,
                      offered: offered.has(connector.id),
                  },
              ]
            : [],
    )
}

export async function requireUserLoginConnector(id: string): Promise<UserLoginConnector> {
    const connector = (await listUserLoginConnectors()).find((item) => item.id === id)
    if (!connector) throw error(404, "Users can't connect their own account to this app")
    return connector
}

const OFF: UserLoginSettings = { enabled: false, servers: [] }

export async function getUserLoginSettings(): Promise<Map<string, UserLoginSettings>> {
    const rows = await db
        .select()
        .from(connectorConfigs)
        .where(sql`starts_with(${connectorConfigs.provider}, ${USER_LOGIN_CONFIG_PREFIX})`)
    return new Map(
        rows.map((row) => [
            row.provider.slice(USER_LOGIN_CONFIG_PREFIX.length),
            settingsSchema.parse(row.config),
        ]),
    )
}

/** Locks the settings, so that a new connection and a change of them can't miss each other. */
async function lockSettings(
    tx: Transaction,
    connectorId: string,
    strength: 'share' | 'update',
): Promise<UserLoginSettings> {
    const [row] = await tx
        .select({ config: connectorConfigs.config })
        .from(connectorConfigs)
        .where(eq(connectorConfigs.provider, `${USER_LOGIN_CONFIG_PREFIX}${connectorId}`))
        .for(strength)
    return row ? settingsSchema.parse(row.config) : OFF
}

function allows(settings: UserLoginSettings, server: unknown): boolean {
    return settings.enabled && typeof server === 'string' && settings.servers.includes(server)
}

function serverOf(connector: UserLoginConnector, source: Source): unknown {
    return (source.config as Record<string, unknown>)[connector.login.server.key]
}

export type SaveSettingsResult = { saved: true } | { saved: false; affectedUsers: number }

/**
 * Saves what the admin chose. Connections that are no longer allowed are removed with their
 * documents, so nothing is saved when that affects more users than the admin confirmed.
 */
export async function saveUserLoginSettings(
    event: RequestEvent,
    connector: UserLoginConnector,
    next: UserLoginSettings,
    confirmedUsers: number,
): Promise<SaveSettingsResult> {
    const userId = event.locals.user!.id
    const provider = `${USER_LOGIN_CONFIG_PREFIX}${connector.id}`
    const outcome = await db.transaction(async (tx) => {
        // So that there is a row to lock.
        await tx
            .insert(connectorConfigs)
            .values({ provider, config: OFF, updatedBy: userId })
            .onConflictDoNothing()
        const before = await lockSettings(tx, connector.id, 'update')

        const connected = await tx
            .select()
            .from(sources)
            .where(
                and(
                    eq(sources.sourceType, connector.sourceType),
                    eq(sources.scope, 'user'),
                    eq(sources.isDeleted, false),
                    sql`${sources.config} ? ${USER_LOGIN_MARKER}`,
                ),
            )
        const refused = connected.filter((source) => !allows(next, serverOf(connector, source)))
        const affectedUsers = new Set(refused.map((source) => source.createdBy)).size
        if (affectedUsers > confirmedUsers) return { saved: false as const, affectedUsers }

        await tx
            .update(connectorConfigs)
            .set({ config: next, updatedBy: userId, updatedAt: new Date() })
            .where(eq(connectorConfigs.provider, provider))
        if (refused.length > 0) {
            const ids = refused.map((source) => source.id)
            await tx.delete(serviceCredentials).where(inArray(serviceCredentials.sourceId, ids))
            // The connector manager stops their syncs and removes their documents.
            await tx
                .update(sources)
                .set({ isActive: false, isDeleted: true, updatedAt: new Date() })
                .where(inArray(sources.id, ids))
        }
        return { saved: true as const, before, refused }
    })
    if (!outcome.saved) return outcome

    for (const source of outcome.refused) await emitSourceEvent(event, 'source.deleted', source)
    const changes = changedFields(configFields(outcome.before), configFields(next))
    if (changes.length > 0) {
        await emitAdminEvent(event, 'connectorConfig.changed', {
            provider,
            action: 'updated',
            changes,
        })
    }
    return { saved: true }
}

/** Takes the connector's fields from the input, and refuses anything else. */
function parseFields(input: unknown, fields: UserLogin['fields']): Record<string, string> {
    if (typeof input !== 'object' || input === null || Array.isArray(input)) {
        throw error(400, 'Login is required')
    }
    const values = input as Record<string, unknown>
    const unknownKey = Object.keys(values).find((key) => !fields.some((f) => f.key === key))
    if (unknownKey) throw error(400, `Unknown field '${unknownKey}'`)
    return Object.fromEntries(
        fields.map((field) => {
            const raw = values[field.key]
            const value = typeof raw === 'string' ? (field.secret ? raw : raw.trim()) : ''
            if (!value) throw error(400, `${field.label} is required`)
            if (value.length > MAX_VALUE_LENGTH) throw error(400, `${field.label} is too long`)
            return [field.key, value]
        }),
    )
}

/** The first field that isn't secret, such as the username. Shown as the connected account. */
function accountName(login: UserLogin, credentials: Record<string, string>): string | null {
    const field = login.fields.find((item) => !item.secret)
    return field ? credentials[field.key] : null
}

/** Fails unless the server accepts the login. */
async function checkLogin(
    connector: UserLoginConnector,
    userId: string,
    server: string,
    credentials: Record<string, string>,
): Promise<void> {
    const { login, name } = connector
    const limits = await limitLoginAttempts(userId, server)
    if (limits.refusal) throw error(429, limits.refusal)

    const unreachable = `Omni could not reach ${server}. Try again later or ask your admin.`
    let response: Response
    try {
        response = await serviceFetch(`${getConfig().services.connectorManagerUrl}/action`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                source_type: connector.sourceType,
                user_id: userId,
                action: login.check_action,
                params: {},
                transient_credentials: {
                    provider: login.provider,
                    auth_type: login.auth_type,
                    principal_email: null,
                    credentials,
                    config: { [login.server.key]: server },
                },
            }),
            signal: AbortSignal.timeout(CHECK_TIMEOUT_MS),
        })
    } catch (err) {
        logger.warn(`Could not check a ${connector.id} login`, err)
        throw error(502, unreachable)
    }
    if (response.status === 404) {
        throw error(503, `${name} isn't ready yet. Try again in a few minutes.`)
    }
    const body: unknown = await response.json().catch(() => null)
    const parsed = checkResponseSchema.safeParse(body)
    if (!response.ok || !parsed.success) {
        logger.warn(`Could not check a ${connector.id} login`, { status: response.status, body })
        throw error(502, unreachable)
    }
    if (!parsed.data.result.authenticated) {
        await limits.countRefusedLogin()
        throw error(400, `${name} did not accept this login. Check it and try again.`)
    }
}

async function startSync(sourceId: string): Promise<void> {
    try {
        const url = `${getConfig().services.connectorManagerUrl}/sync/${sourceId}`
        const response = await serviceFetch(url, { method: 'POST' })
        if (!response.ok && response.status !== 409) {
            logger.warn('Failed to start the first sync', { sourceId, status: response.status })
        }
    } catch (err) {
        // The scheduler starts it later.
        logger.warn('Failed to start the first sync', err)
    }
}

export async function connectUserLogin(
    event: RequestEvent,
    connector: UserLoginConnector,
    input: { server: unknown; login: unknown },
): Promise<string> {
    const user = event.locals.user!
    const { login, name, sourceType } = connector
    const settings = (await getUserLoginSettings()).get(connector.id) ?? OFF
    const server = input.server
    if (typeof server !== 'string' || !allows(settings, server)) {
        throw error(403, `Your admin doesn't allow connections to this ${name} server`)
    }
    if (
        login.replaced_by_org_source &&
        coveredSourceTypes([sourceType], await sourcesRepository.getOrgWide(), user.email).length >
            0
    ) {
        throw error(409, 'Your organization already provides this connection for you.')
    }
    const credentials = parseFields(input.login, login.fields)
    await checkLogin(connector, user.id, server, credentials)

    const owner = await getSourceTypeOwner(sourceType)
    const source = await db.transaction(async (tx) => {
        // Checked again, because an admin can change it while the server answers.
        if (!allows(await lockSettings(tx, connector.id, 'share'), server)) {
            throw error(403, `Your admin doesn't allow connections to this ${name} server`)
        }
        await tx.execute(
            sql`SELECT pg_advisory_xact_lock(hashtext(${`user_login:${sourceType}:${user.id}`}))`,
        )
        const [existing] = await tx
            .select({ id: sources.id })
            .from(sources)
            .where(
                and(
                    eq(sources.sourceType, sourceType),
                    eq(sources.scope, 'user'),
                    eq(sources.createdBy, user.id),
                    eq(sources.isDeleted, false),
                ),
            )
        if (existing) throw error(409, `You already connected ${name}`)

        const [created] = await tx
            .insert(sources)
            .values({
                id: ulid(),
                name,
                sourceType,
                integrationType: IntegrationType.CONNECTOR,
                scope: 'user',
                config: { [login.server.key]: server, [USER_LOGIN_MARKER]: true },
                createdBy: user.id,
                isActive: true,
                syncIntervalSeconds: owner?.defaultSyncIntervalSeconds ?? 3600,
            })
            .returning()
        await tx.insert(serviceCredentials).values({
            id: ulid(),
            sourceId: created.id,
            userId: user.id,
            provider: login.provider,
            authType: login.auth_type,
            principalEmail: accountName(login, credentials),
            credentials: encryptConfig(credentials),
            config: {},
        })
        return created
    })

    await emitSourceEvent(event, 'source.created', source)
    await emitCredentialsSaved(event, {
        sourceId: source.id,
        provider: login.provider,
        ownerUserId: user.id,
        before: null,
        principalEmail: accountName(login, credentials),
        config: {},
        secretReplaced: true,
    })
    await startSync(source.id)
    return source.id
}

/** Replaces the secrets of the owner's login. Another account needs a new connection. */
export async function changeUserLogin(
    event: RequestEvent,
    source: Source,
    input: unknown,
): Promise<void> {
    const user = event.locals.user!
    const connector = (await listUserLoginConnectors()).find(
        (item) => item.sourceType === source.sourceType,
    )
    const stored = await db.query.serviceCredentials.findFirst({
        where: and(
            eq(serviceCredentials.sourceId, source.id),
            eq(serviceCredentials.userId, user.id),
        ),
    })
    if (!connector || !stored || !hasUserLogin(source)) throw error(404, 'Connection not found')

    const secrets = parseFields(
        input,
        connector.login.fields.filter((field) => field.secret),
    )
    const credentials = { ...decryptConfig(stored.credentials), ...secrets } as Record<
        string,
        string
    >
    const server = serverOf(connector, source)
    const settings = (await getUserLoginSettings()).get(connector.id) ?? OFF
    if (typeof server !== 'string' || !allows(settings, server)) {
        throw error(403, `Your admin doesn't allow connections to this ${connector.name} server`)
    }
    await checkLogin(connector, user.id, server, credentials)

    // Only if the connection is still there, because an admin can remove it meanwhile.
    const updated = await db
        .update(serviceCredentials)
        .set({ credentials: encryptConfig(credentials), updatedAt: new Date() })
        .where(eq(serviceCredentials.id, stored.id))
        .returning({ id: serviceCredentials.id })
    if (updated.length === 0) throw error(404, 'Connection not found')
    await emitCredentialsSaved(event, {
        sourceId: source.id,
        provider: stored.provider,
        ownerUserId: user.id,
        before: stored,
        principalEmail: stored.principalEmail,
        config: {},
        secretReplaced: true,
    })
    if (source.isActive) await startSync(source.id)
}

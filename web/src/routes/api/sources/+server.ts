import { json, error } from '@sveltejs/kit'
import { enforceLimit, LIMITS } from '$lib/server/limits.js'
import type { RequestHandler } from './$types'
import { db } from '$lib/server/db'
import { sources, serviceCredentials, syncRuns } from '$lib/server/db/schema'
import { and, eq, inArray, sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { logger } from '$lib/server/logger'
import { IntegrationType, SourceType, DEFAULT_SYNC_INTERVAL_SECONDS } from '$lib/types'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { getSourcesByType } from '$lib/server/db/sources'
import { isGoogleSourceType, requireGoogleDwd } from '$lib/server/google-dwd'
import { getSourceTypeOwner } from '$lib/server/db/connectors'
import { isSyncDisabledConfig } from '$lib/utils/sources'
import { emitSourceEvent } from '$lib/server/extensions/admin-events'
import { seesSourceDetails, USER_LOGIN_MARKER } from '$lib/user-login'

function validateAllowedActionOrigins(value: unknown): string[] | undefined {
    if (value === undefined) return undefined
    if (!Array.isArray(value) || value.some((origin) => origin !== 'native' && origin !== 'mcp')) {
        throw error(
            400,
            "allowed_action_origins must be an array containing only 'native' or 'mcp'",
        )
    }
    return value
}

function validateSalesforceUrl(value: unknown, kind: 'login' | 'instance'): string {
    if (typeof value !== 'string' || !value.trim()) {
        throw error(400, `Salesforce ${kind} URL is required`)
    }
    const raw = value.trim()
    const normalized = /^https:\/\//i.test(raw) ? raw : `https://${raw}`
    let parsed: URL
    try {
        parsed = new URL(normalized)
    } catch {
        throw error(400, `Invalid Salesforce ${kind} URL`)
    }
    const host = parsed.hostname.toLowerCase().replace(/\.$/, '')
    const loginHost =
        host === 'login.salesforce.com' ||
        host === 'test.salesforce.com' ||
        host.endsWith('.my.salesforce.com')
    const instanceHost = host.endsWith('.salesforce.com') || host.endsWith('.force.com')
    if (
        parsed.protocol !== 'https:' ||
        parsed.username ||
        parsed.password ||
        parsed.port ||
        parsed.search ||
        parsed.hash ||
        (parsed.pathname !== '/' && parsed.pathname !== '') ||
        (kind === 'login' ? !loginHost : !instanceHost)
    ) {
        throw error(400, `Invalid Salesforce ${kind} URL`)
    }
    return parsed.origin
}

export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.user) {
        throw error(401, 'Unauthorized')
    }

    const user = locals.user
    const allSources = await sourcesRepository.getVisibleTo(user)
    logger.debug(`/api/sources: found ${allSources.length} sources.`)

    // Get service credentials for all sources
    const sourceIds = allSources.map((s) => s.id)
    const credentials =
        sourceIds.length > 0
            ? await db.query.serviceCredentials.findMany({
                  where: inArray(serviceCredentials.sourceId, sourceIds),
              })
            : []

    // Get latest sync run for each source
    const latestSyncRuns =
        sourceIds.length > 0
            ? await db
                  .select()
                  .from(syncRuns)
                  .where(
                      sql`${syncRuns.id} IN (
                          SELECT DISTINCT ON (source_id) id
                          FROM sync_runs
                          WHERE source_id IN ${sourceIds}
                          ORDER BY source_id, started_at DESC
                      )`,
                  )
            : []
    logger.debug(`/api/sources: found ${latestSyncRuns.length} latest sync runs.`)

    const syncRunMap = new Map(latestSyncRuns.map((r) => [r.sourceId, r]))

    // Create a map of source ID to whether it has credentials
    const credentialsMap = new Map(credentials.map((c) => [c.sourceId, true]))

    const sanitizedSources = allSources.map((source) => {
        const latestSync = syncRunMap.get(source.id)
        // Settings and errors can name internal hosts and accounts.
        const seesDetails = seesSourceDetails(user, source)
        let sourceConfig = seesDetails ? source.config : {}
        if (locals.user?.role !== 'admin' && source.sourceType === SourceType.DARWINBOX) {
            const config = structuredClone((sourceConfig ?? {}) as Record<string, unknown>)
            delete config.authorization
            delete config.employee_scope
            sourceConfig = config
        }
        const isSyncDisabled = isSyncDisabledConfig(source.config)
        return {
            id: source.id,
            name: source.name,
            sourceType: source.sourceType,
            integrationType: source.integrationType,
            scope: source.scope,
            config: sourceConfig,
            syncStatus: isSyncDisabled ? null : (latestSync?.status ?? null),
            isActive: source.isActive,
            lastSyncAt: isSyncDisabled ? null : (latestSync?.completedAt ?? null),
            syncError: isSyncDisabled || !seesDetails ? null : (latestSync?.errorMessage ?? null),
            createdAt: source.createdAt,
            updatedAt: source.updatedAt,
            isConnected: credentialsMap.has(source.id),
        }
    })

    return json(sanitizedSources)
}

export const POST: RequestHandler = async (event) => {
    const { request, locals } = event
    const user = locals.user
    if (!user) {
        throw error(401, 'Unauthorized')
    }
    // Many source settings hold an address that the server then fetches. People add
    // their own sources through the OAuth flow, which doesn't use this route.
    if (user.role !== 'admin') {
        throw error(403, 'Admin access required')
    }

    const limited = await enforceLimit(LIMITS.sourcesPerHour, user.id)
    if (limited) return limited

    const body = await request.json()
    const { name, sourceType, config, isActive } = body
    // Scope: 'org' (admin-set-up, shared across users) or 'user' (personal). Defaults to
    // 'user' to preserve existing behavior of the per-user OAuth connect flow that doesn't
    // pass a scope.
    const scope: 'org' | 'user' = body.scope === 'org' ? 'org' : 'user'

    let sourceConfig: Record<string, unknown> =
        config && typeof config === 'object' && !Array.isArray(config) ? { ...config } : {}
    if (Object.prototype.hasOwnProperty.call(sourceConfig, 'allowed_action_origins')) {
        sourceConfig.allowed_action_origins = validateAllowedActionOrigins(
            sourceConfig.allowed_action_origins,
        )
    }
    if (USER_LOGIN_MARKER in sourceConfig) {
        throw error(400, `${USER_LOGIN_MARKER} can't be set`)
    }
    const isSyncDisabled = isSyncDisabledConfig(sourceConfig)
    const requestedIsActive = isActive ?? false
    if (sourceType === SourceType.SALESFORCE) {
        sourceConfig.login_url = validateSalesforceUrl(sourceConfig.login_url, 'login')
        if (isSyncDisabled) {
            delete sourceConfig.instance_url
        } else {
            sourceConfig.instance_url = validateSalesforceUrl(sourceConfig.instance_url, 'instance')
        }
    }

    if (!name || !sourceType || typeof name !== 'string' || typeof sourceType !== 'string') {
        throw error(400, 'Name and sourceType are required')
    }
    // SA-direct is Drive-only: reject crafted Gmail/Chat source creation.
    const configAuthMode =
        config && typeof config === 'object' && !Array.isArray(config)
            ? (config as Record<string, unknown>).auth_mode
            : undefined
    if (configAuthMode === 'service_account_direct' && sourceType !== SourceType.GOOGLE_DRIVE) {
        throw error(400, 'service_account_direct is supported only for Google Drive sources')
    }

    if (
        body.integrationType === IntegrationType.REMOTE_MCP ||
        body.integration_type === IntegrationType.REMOTE_MCP
    ) {
        throw error(400, 'Remote MCP sources must be created through /api/remote-mcp')
    }

    const sourceTypeOwner = await getSourceTypeOwner(sourceType)
    if (!sourceTypeOwner) {
        throw error(400, `No connector is registered for sourceType ${sourceType}`)
    }
    if (sourceTypeOwner.deliveryMode === 'none') {
        throw error(400, `sourceType ${sourceType} does not hold synced data`)
    }
    // Org-wide Google sources only work through a service account.
    if (scope === 'org' && isGoogleSourceType(sourceType)) {
        await requireGoogleDwd()
    }
    const sourcesOfType = await getSourcesByType(sourceType)

    if (scope === 'user') {
        // OAuth-based connectors should only have one personal source per user. Other
        // connectors (e.g. web) can have multiple instances.
        // TODO: Consider adding other OAuth connectors (e.g. Outlook, Slack) as they support user-level OAuth.
        const uniqueSourceTypes: string[] = [SourceType.GOOGLE_DRIVE, SourceType.GMAIL]
        if (uniqueSourceTypes.includes(sourceType)) {
            const existingForUser = sourcesOfType.find(
                (s) => s.scope === 'user' && s.createdBy === user.id,
            )
            if (existingForUser) {
                throw error(409, `A ${sourceType} source already exists`)
            }
        }
    }

    const [newSource] = await db.transaction(async (tx) => {
        await tx.execute(
            sql`SELECT pg_advisory_xact_lock(hashtext(${`source_slug:${sourceType}`}))`,
        )

        return await tx
            .insert(sources)
            .values({
                id: ulid(),
                name,
                sourceType,
                integrationType: IntegrationType.CONNECTOR,
                scope,
                config: sourceConfig,
                createdBy: user.id,
                // A disabled sync interval prevents scheduling for any connector.
                isActive: requestedIsActive,
                // Only pull connectors are scheduled; push types receive their data.
                syncIntervalSeconds:
                    isSyncDisabled || sourceTypeOwner.deliveryMode !== 'pull'
                        ? null
                        : (sourceTypeOwner.defaultSyncIntervalSeconds ??
                          DEFAULT_SYNC_INTERVAL_SECONDS[sourceType as SourceType] ??
                          3600),
            })
            .returning()
    })
    await emitSourceEvent(event, 'source.created', newSource)

    return json({
        id: newSource.id,
        name: newSource.name,
        sourceType: newSource.sourceType,
        integrationType: newSource.integrationType,
        scope: newSource.scope,
        config: newSource.config,
        syncStatus: null,
        isActive: newSource.isActive,
        lastSyncAt: null,
        syncError: null,
        createdAt: newSource.createdAt,
        updatedAt: newSource.updatedAt,
        isConnected: false,
    })
}

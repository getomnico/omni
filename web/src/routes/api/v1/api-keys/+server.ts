import { json } from '@sveltejs/kit'
import { enforceLimit, LIMITS } from '$lib/server/limits.js'
import type { RequestHandler } from './$types'
import { createApiKey, listApiKeys, revokeApiKey, deleteApiKey } from '$lib/server/apiKeys'
import { isValid } from 'ulid'
import { emitEvent, requestContext, userActor } from '$lib/server/extensions/events'

function parseJson(request: Request): Promise<Record<string, unknown>> {
    return request.json().catch(() => null) as Promise<Record<string, unknown>>
}

function isValidUlid(id: unknown): id is string {
    return typeof id === 'string' && isValid(id)
}

export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }

    const keys = await listApiKeys(locals.user.id)
    return json({ keys })
}

export const POST: RequestHandler = async (event) => {
    const { request, locals } = event
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }

    if (locals.user.mustChangePassword) {
        return json({ error: 'Password change required before creating API keys' }, { status: 403 })
    }

    const limited = await enforceLimit(LIMITS.apiKeysPerDay, locals.user.id)
    if (limited) return limited

    const body = await parseJson(request)
    if (!body) {
        return json({ error: 'Invalid JSON in request body' }, { status: 400 })
    }

    const { name, expires_at, allowed_sources, scope: scopeInput } = body

    if (!name || typeof name !== 'string' || name.trim().length === 0 || name.trim().length > 255) {
        return json({ error: 'Name is required (max 255 characters)' }, { status: 400 })
    }

    const expiresAt = expires_at ? new Date(expires_at as string) : undefined
    if (expiresAt && isNaN(expiresAt.getTime())) {
        return json({ error: 'Invalid expires_at date' }, { status: 400 })
    }
    if (expiresAt && expiresAt <= new Date()) {
        return json({ error: 'expires_at must be in the future' }, { status: 400 })
    }

    // Validate allowed_sources if provided
    let allowedSources: string[] | null = null
    if (allowed_sources != null) {
        if (
            !Array.isArray(allowed_sources) ||
            allowed_sources.length === 0 ||
            !allowed_sources.every((s) => typeof s === 'string')
        ) {
            return json(
                { error: 'allowed_sources must be a non-empty array of source type strings' },
                { status: 400 },
            )
        }
        allowedSources = allowed_sources as string[]
    }

    // Validate scope — 'admin' requires admin role
    let scope: 'public' | 'user' | 'admin' = 'public'
    if (scopeInput === 'admin') {
        if (locals.user.role !== 'admin') {
            return json({ error: 'Admin scope requires admin role' }, { status: 403 })
        }
        scope = 'admin'
    } else if (scopeInput === 'user') {
        scope = 'user'
    }

    // A key can't create a key that reads more than it does itself.
    if (locals.apiKeyScope) {
        const scopes = ['public', 'user', 'admin']
        const limit = locals.apiKeyAllowedSources
        if (
            scopes.indexOf(scope) > scopes.indexOf(locals.apiKeyScope) ||
            (limit && !allowedSources?.every((source) => limit.includes(source)))
        ) {
            return json(
                { error: 'An API key can only create keys with the same or fewer permissions' },
                { status: 403 },
            )
        }
    }

    try {
        const result = await createApiKey(
            locals.user.id,
            name.trim(),
            expiresAt,
            allowedSources,
            scope,
        )
        await emitEvent('apiKey.created', {
            ...requestContext(event, userActor(locals.user)),
            keyId: result.id,
            userId: locals.user.id,
            name: name.trim(),
            scope,
            allowedSources,
            expiresAt: expiresAt ?? null,
        })
        return json(
            {
                id: result.id,
                key: result.key,
                prefix: result.prefix,
                allowed_sources: allowedSources,
                scope,
                message: 'Store this key securely — it will not be shown again.',
            },
            { status: 201 },
        )
    } catch (error) {
        const msg = error instanceof Error ? error.message : 'Failed to create API key'
        return json({ error: msg }, { status: 400 })
    }
}

export const PATCH: RequestHandler = async (event) => {
    const { request, locals } = event
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }

    const body = await parseJson(request)
    if (!body) {
        return json({ error: 'Invalid JSON in request body' }, { status: 400 })
    }

    const { id, action } = body

    if (!isValidUlid(id)) {
        return json({ error: 'Invalid API key id' }, { status: 400 })
    }

    if (action === 'revoke') {
        const revoked = await revokeApiKey(id, locals.user.id)
        if (!revoked) {
            return json({ error: 'API key not found' }, { status: 404 })
        }
        await emitEvent('apiKey.revoked', {
            ...requestContext(event, userActor(locals.user)),
            keyId: id,
            userId: locals.user.id,
            deleted: false,
        })
        return json({ success: true })
    }

    return json({ error: 'Invalid action' }, { status: 400 })
}

export const DELETE: RequestHandler = async (event) => {
    const { request, locals } = event
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }

    const body = await parseJson(request)
    if (!body) {
        return json({ error: 'Invalid JSON in request body' }, { status: 400 })
    }

    const { id } = body

    if (!isValidUlid(id)) {
        return json({ error: 'Invalid API key id' }, { status: 400 })
    }

    const deleted = await deleteApiKey(id, locals.user.id)
    if (!deleted) {
        return json({ error: 'API key not found' }, { status: 404 })
    }
    await emitEvent('apiKey.revoked', {
        ...requestContext(event, userActor(locals.user)),
        keyId: id,
        userId: locals.user.id,
        deleted: true,
    })

    return json({ success: true })
}

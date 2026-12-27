// Builds and emits the events for administrative changes. Call these after the change has been
// committed. None of them throws: a change that has been made must not be reported as failed
// because its event couldn't be put together.
import { isDeepStrictEqual } from 'node:util'
import type { RequestEvent } from '@sveltejs/kit'
import { getModel } from '$lib/server/db/model-providers'
import { getSourceById } from '$lib/server/db/sources'
import type { Model, Source } from '$lib/server/db/schema'
import { createLogger } from '$lib/server/logger'
import {
    anonymousActor,
    emitEvent,
    requestContext,
    userActor,
    type EventContext,
    type FieldChange,
    type OmniEvents,
    type SettingValue,
    type TwoFactorChange,
} from './events'

const logger = createLogger('admin-events')

export type AdminRequest = Pick<RequestEvent, 'request' | 'getClientAddress' | 'locals'>

export type EventDetails<K extends keyof OmniEvents> = Omit<OmniEvents[K], keyof EventContext>

/** Emits `name` with the current request's user as the actor. */
export async function emitAdminEvent<K extends keyof OmniEvents>(
    event: AdminRequest,
    name: K,
    details: EventDetails<K>,
): Promise<void> {
    try {
        const user = event.locals.user
        const context = requestContext(event, user ? userActor(user) : anonymousActor)
        await emitEvent(name, { ...context, ...details } as OmniEvents[K])
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: name })
    }
}

/**
 * For a change a user made to their own second factors. `readEnabled` says whether two-step
 * verification is on now.
 */
export async function emitTwoFactorChanged(
    event: AdminRequest,
    user: { id: string; email: string },
    change: TwoFactorChange,
    readEnabled: () => Promise<boolean>,
): Promise<void> {
    try {
        await emitAdminEvent(event, 'user.twoFactorChanged', {
            userId: user.id,
            email: user.email,
            change,
            enabled: await readEnabled(),
        })
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: 'user.twoFactorChanged' })
    }
}

type Fields = Record<string, unknown>

function isSettingValue(value: unknown): value is SettingValue {
    if (value === null || ['string', 'number', 'boolean'].includes(typeof value)) return true
    return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

/** Missing, null and empty all mean "not set", so a form that resubmits a blank changes nothing. */
function unset(value: unknown): unknown {
    return value === undefined || value === '' ? null : value
}

/**
 * The fields of `after` that differ from `before`, which is null for something new. Fields only
 * in `before` count too. Values are included for the fields named in `safe` and no others.
 */
export function changedFields(
    before: Fields | null,
    after: Fields,
    safe: readonly string[] = [],
): FieldChange[] {
    const names = new Set([...Object.keys(before ?? {}), ...Object.keys(after)])
    return [...names].sort().flatMap((field) => {
        const previous = unset(before?.[field])
        const value = unset(after[field])
        if (isDeepStrictEqual(previous, value)) return []
        if (!safe.includes(field) || !isSettingValue(previous) || !isSettingValue(value)) {
            return [{ field }]
        }
        return [{ field, previous, value }]
    })
}

/** Config objects are flattened to `config.<key>` so each changed key is named. */
export function configFields(config: unknown): Fields {
    if (typeof config !== 'object' || config === null || Array.isArray(config)) return {}
    return Object.fromEntries(
        Object.entries(config).map(([key, value]) => [`config.${key}`, value]),
    )
}

type SourceRow = Pick<Source, 'id' | 'name' | 'sourceType' | 'scope'>

function sourceDetails(source: SourceRow): EventDetails<'source.created'> {
    return {
        sourceId: source.id,
        name: source.name,
        sourceType: source.sourceType,
        scope: source.scope === 'org' ? 'org' : 'user',
    }
}

export function emitSourceEvent(
    event: AdminRequest,
    name: 'source.created' | 'source.disconnected' | 'source.deleted',
    source: SourceRow,
): Promise<void> {
    return emitAdminEvent(event, name, sourceDetails(source))
}

const SAFE_SOURCE_FIELDS = ['name', 'isActive', 'syncIntervalSeconds', 'userFilterMode']

function sourceFields(source: Source): Fields {
    return {
        name: source.name,
        isActive: source.isActive,
        syncIntervalSeconds: source.syncIntervalSeconds,
        userFilterMode: source.userFilterMode,
        userWhitelist: source.userWhitelist,
        userBlacklist: source.userBlacklist,
        ...configFields(source.config),
    }
}

/** `before` is the row as read before the change. Emits nothing if nothing changed. */
export async function emitSourceUpdated(event: AdminRequest, before: Source): Promise<void> {
    try {
        const after = await getSourceById(before.id)
        if (!after) return
        const changes = changedFields(sourceFields(before), sourceFields(after), SAFE_SOURCE_FIELDS)
        if (changes.length === 0) return
        await emitAdminEvent(event, 'source.updated', { ...sourceDetails(after), changes })
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: 'source.updated' })
    }
}

interface CredentialRow {
    principalEmail: string | null
    config: unknown
}

/**
 * For a credential that was written. `before` is the row it replaced, or null if there was none.
 * `secretReplaced` says whether a new secret was stored. Emits nothing if nothing changed.
 */
export async function emitCredentialsSaved(
    event: AdminRequest,
    saved: {
        sourceId: string
        provider: string
        ownerUserId: string | null
        before: CredentialRow | null
        principalEmail: string | null
        config: unknown
        secretReplaced: boolean
    },
): Promise<void> {
    const fields = (row: CredentialRow): Fields => ({
        principalEmail: row.principalEmail,
        ...configFields(row.config),
    })
    const changes = changedFields(saved.before ? fields(saved.before) : null, fields(saved))
    if (saved.secretReplaced) changes.unshift({ field: 'credentials' })
    if (changes.length === 0) return
    await emitAdminEvent(event, 'serviceCredentials.changed', {
        sourceId: saved.sourceId,
        provider: saved.provider,
        action: saved.before ? 'updated' : 'added',
        ownerUserId: saved.ownerUserId,
        changes,
    })
}

interface ProviderRow {
    id: string
    name: string
    providerType: string
    config: unknown
}

function providerDetails(provider: ProviderRow) {
    return { providerId: provider.id, name: provider.name, providerType: provider.providerType }
}

type ProviderCategory = OmniEvents['provider.changed']['category']

export function emitProviderEvent(
    event: AdminRequest,
    category: ProviderCategory,
    action: 'added' | 'removed' | 'madeCurrent',
    provider: ProviderRow,
): Promise<void> {
    return emitAdminEvent(event, 'provider.changed', {
        category,
        action,
        ...providerDetails(provider),
        changes: [],
    })
}

/** Provider config mixes secrets with settings, so only the names of changed keys are sent. */
export async function emitProviderUpdated(
    event: AdminRequest,
    category: ProviderCategory,
    before: ProviderRow,
    after: ProviderRow,
): Promise<void> {
    const changes = changedFields(
        { name: before.name, ...configFields(before.config) },
        { name: after.name, ...configFields(after.config) },
        ['name'],
    )
    if (changes.length === 0) return
    await emitAdminEvent(event, 'provider.changed', {
        category,
        action: 'updated',
        ...providerDetails(after),
        changes,
    })
}

type StoredRow = ProviderRow & { isCurrent: boolean; isDeleted?: boolean }

interface ProviderLookup {
    getProvider(id: string): Promise<StoredRow | null>
}

/**
 * Runs one of the catalog-based provider actions and emits its event if it succeeded. The provider
 * is read before the change, because afterwards it may be gone or already current.
 */
export async function withProviderEvent<R extends object>(
    event: AdminRequest,
    category: ProviderCategory,
    action: 'added' | 'updated' | 'removed' | 'madeCurrent',
    store: ProviderLookup,
    formData: FormData,
    run: () => Promise<R>,
): Promise<R> {
    const id = formData.get('id')
    const found = typeof id === 'string' && id ? await store.getProvider(id) : null
    // Deleted providers are still readable, and removing one again changes nothing.
    const before = found && !found.isDeleted ? found : null
    const result = await run()
    if (!('success' in result) || !('providerId' in result)) return result

    try {
        if (action === 'removed') {
            if (before) await emitProviderEvent(event, category, action, before)
        } else if (action === 'madeCurrent') {
            if (before && !before.isCurrent) {
                await emitProviderEvent(event, category, action, before)
            }
        } else {
            const after = await store.getProvider(String(result.providerId))
            if (!after) return result
            if (action === 'added') {
                await emitProviderEvent(event, category, action, after)
            } else if (before) {
                await emitProviderUpdated(event, category, before, after)
            }
        }
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: 'provider.changed' })
    }
    return result
}

function modelDetails(model: Model) {
    return { modelRecordId: model.id, providerId: model.modelProviderId, modelId: model.modelId }
}

export function emitModelEvent(
    event: AdminRequest,
    action: 'added' | 'removed',
    model: Model,
): Promise<void> {
    return emitAdminEvent(event, 'model.changed', {
        action,
        ...modelDetails(model),
        changes: [],
    })
}

const SAFE_MODEL_FIELDS = ['displayName', 'isDefault', 'isSecondary', 'tier']

function modelFields({ displayName, isDefault, isSecondary, tier }: Model): Fields {
    return { displayName, isDefault, isSecondary, tier }
}

/** `before` is the model as read before the change. Emits nothing if nothing changed. */
export async function emitModelUpdated(event: AdminRequest, before: Model): Promise<void> {
    try {
        const after = await getModel(before.id)
        if (!after) return
        const changes = changedFields(modelFields(before), modelFields(after), SAFE_MODEL_FIELDS)
        if (changes.length === 0) return
        await emitAdminEvent(event, 'model.changed', {
            action: 'updated',
            ...modelDetails(after),
            changes,
        })
    } catch (error) {
        logger.error('Failed to emit event', error as Error, { event: 'model.changed' })
    }
}

/**
 * For a change to a setting that is read before and after it is saved. Emits nothing if nothing
 * changed.
 */
export async function emitSettingsChanged(
    event: AdminRequest,
    change: {
        area: OmniEvents['settings.changed']['area']
        setting: string
        before: Fields | null
        after: Fields
        safe?: readonly string[]
    },
): Promise<void> {
    const changes = changedFields(change.before, change.after, change.safe)
    if (changes.length === 0) return
    await emitAdminEvent(event, 'settings.changed', {
        area: change.area,
        setting: change.setting,
        changes,
    })
}

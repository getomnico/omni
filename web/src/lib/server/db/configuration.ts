import { and, eq, sql } from 'drizzle-orm'
import { db } from './index'
import type {
    DoclingQualityPreset,
    GlobalConfiguration,
    MemoryMode,
} from '$lib/types/configuration'
import { configuration } from './schema'
import { parseMemoryMode } from '$lib/types/configuration'

export type ConfigurationValue = Record<string, unknown>
export type { DoclingQualityPreset, MemoryMode } from '$lib/types/configuration'

export const GLOBAL_CONFIGURATION_KEYS = {
    DOCLING_ENABLED: 'docling_enabled',
    DOCLING_QUALITY_PRESET: 'docling_quality_preset',
    MEMORY_MODE_DEFAULT: 'memory_mode_default',
    REQUIRE_TWO_FACTOR: 'require_two_factor',
    SKIP_APPROVALS_ENABLED: 'skip_approvals_enabled',
    SCHEDULED_TASKS_ENABLED: 'scheduled_tasks_enabled',
} as const

interface GlobalConfigurationValueByKey {
    docling_enabled: { enabled: GlobalConfiguration['doclingEnabled'] }
    docling_quality_preset: { preset: GlobalConfiguration['doclingQualityPreset'] }
    memory_mode_default: { value: GlobalConfiguration['memoryModeDefault'] }
    require_two_factor: { enabled: boolean }
    skip_approvals_enabled: { enabled: boolean }
    scheduled_tasks_enabled: { enabled: boolean }
}

export type GlobalConfigurationKey = keyof GlobalConfigurationValueByKey

// The fields of each known key whose values may be shown outside core, e.g. in events.
const SAFE_FIELDS: { [K in GlobalConfigurationKey]: (keyof GlobalConfigurationValueByKey[K])[] } = {
    docling_enabled: ['enabled'],
    docling_quality_preset: ['preset'],
    memory_mode_default: ['value'],
    require_two_factor: ['enabled'],
    skip_approvals_enabled: ['enabled'],
    scheduled_tasks_enabled: ['enabled'],
}

export function safeConfigurationFields(key: string): readonly string[] {
    return Object.hasOwn(SAFE_FIELDS, key) ? SAFE_FIELDS[key as GlobalConfigurationKey] : []
}
const VALID_DOCLING_PRESETS = new Set<GlobalConfiguration['doclingQualityPreset']>([
    'fast',
    'balanced',
    'quality',
])

function configurationShapeError(scope: 'global' | 'user', key: string, message: string): Error {
    return new Error(`Invalid ${scope} configuration value for "${key}": ${message}`)
}

function expectRecord(
    scope: 'global' | 'user',
    key: string,
    value: unknown,
): Record<string, unknown> {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        throw configurationShapeError(scope, key, 'expected an object')
    }
    return value as Record<string, unknown>
}

function expectBoolean(scope: 'global' | 'user', key: string, value: unknown): boolean {
    if (typeof value !== 'boolean') {
        throw configurationShapeError(scope, key, 'expected a boolean')
    }
    return value
}

function expectString(scope: 'global' | 'user', key: string, value: unknown): string {
    if (typeof value !== 'string') {
        throw configurationShapeError(scope, key, 'expected a string')
    }
    return value
}

function expectDoclingPreset(key: string, value: unknown): DoclingQualityPreset {
    const preset = expectString('global', key, value)
    if (!VALID_DOCLING_PRESETS.has(preset as DoclingQualityPreset)) {
        throw configurationShapeError('global', key, 'expected fast, balanced, or quality')
    }
    return preset as DoclingQualityPreset
}

function expectMemoryMode(scope: 'global' | 'user', key: string, value: unknown): MemoryMode {
    const mode = parseMemoryMode(value)
    if (!mode) {
        throw configurationShapeError(scope, key, 'expected on or off')
    }
    return mode
}

function parseGlobalConfigurationValue<K extends GlobalConfigurationKey>(
    key: K,
    value: unknown,
): GlobalConfigurationValueByKey[K] {
    const record = expectRecord('global', key, value)

    switch (key) {
        case GLOBAL_CONFIGURATION_KEYS.DOCLING_ENABLED:
            return {
                enabled: expectBoolean('global', key, record.enabled),
            } as GlobalConfigurationValueByKey[K]
        case GLOBAL_CONFIGURATION_KEYS.DOCLING_QUALITY_PRESET:
            return {
                preset: expectDoclingPreset(key, record.preset),
            } as GlobalConfigurationValueByKey[K]
        case GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT:
            return {
                value: expectMemoryMode('global', key, record.value),
            } as GlobalConfigurationValueByKey[K]
        case GLOBAL_CONFIGURATION_KEYS.REQUIRE_TWO_FACTOR:
        case GLOBAL_CONFIGURATION_KEYS.SKIP_APPROVALS_ENABLED:
        case GLOBAL_CONFIGURATION_KEYS.SCHEDULED_TASKS_ENABLED:
            return {
                enabled: expectBoolean('global', key, record.enabled),
            } as GlobalConfigurationValueByKey[K]
    }
}

function asConfigurationValue(value: Record<string, unknown>): ConfigurationValue {
    return value
}

/**
 * Get a global-scope configuration value by key. Returns null if not found.
 */
export async function getGlobal(key: string): Promise<ConfigurationValue | null> {
    const [row] = await db
        .select({ value: configuration.value })
        .from(configuration)
        .where(and(eq(configuration.scope, 'global'), eq(configuration.key, key)))
        .limit(1)
    return (row?.value as ConfigurationValue | undefined) ?? null
}

/**
 * Get a typed global-scope configuration value by key. Returns null if not found.
 */
export async function getTypedGlobal<K extends GlobalConfigurationKey>(
    key: K,
): Promise<GlobalConfigurationValueByKey[K] | null> {
    const value = await getGlobal(key)
    return value === null ? null : parseGlobalConfigurationValue(key, value)
}

/** Whether people can use auto-approve mode and always allow actions. On unless an admin turned it off. */
export async function skipApprovalsEnabled(): Promise<boolean> {
    const setting = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.SKIP_APPROVALS_ENABLED)
    return setting?.enabled ?? true
}

/**
 * Get a per-user configuration value. Returns null if not found.
 */
export async function getUser(userId: string, key: string): Promise<ConfigurationValue | null> {
    const [row] = await db
        .select({ value: configuration.value })
        .from(configuration)
        .where(
            and(
                eq(configuration.scope, 'user'),
                eq(configuration.userId, userId),
                eq(configuration.key, key),
            ),
        )
        .limit(1)
    return (row?.value as ConfigurationValue | undefined) ?? null
}

/**
 * Upsert a global-scope configuration value.
 */
export async function setGlobal(key: string, value: ConfigurationValue): Promise<void> {
    // The unique index is partial (`WHERE scope = 'global'`), which Drizzle's
    // `onConflictDoUpdate` doesn't model directly — fall back to raw SQL.
    const json = JSON.stringify(value)
    await db.execute(sql`
        INSERT INTO configuration (scope, user_id, key, value)
        VALUES ('global', NULL, ${key}, ${json}::jsonb)
        ON CONFLICT (key) WHERE scope = 'global'
        DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
    `)
}

/**
 * Upsert a typed global-scope configuration value.
 */
export async function setTypedGlobal<K extends GlobalConfigurationKey>(
    key: K,
    value: GlobalConfigurationValueByKey[K],
): Promise<void> {
    const parsed = parseGlobalConfigurationValue(key, value)
    await setGlobal(key, asConfigurationValue(parsed))
}

/**
 * Upsert a per-user configuration value.
 */
export async function setUser(
    userId: string,
    key: string,
    value: ConfigurationValue,
): Promise<void> {
    const json = JSON.stringify(value)
    await db.execute(sql`
        INSERT INTO configuration (scope, user_id, key, value)
        VALUES ('user', ${userId}, ${key}, ${json}::jsonb)
        ON CONFLICT (user_id, key) WHERE scope = 'user'
        DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
    `)
}

/**
 * Delete a per-user configuration value, falling back to the global default.
 */
export async function deleteUser(userId: string, key: string): Promise<void> {
    await db
        .delete(configuration)
        .where(
            and(
                eq(configuration.scope, 'user'),
                eq(configuration.userId, userId),
                eq(configuration.key, key),
            ),
        )
}

/** Scheduled tasks are on unless an admin turned them off. omni-ai reads the same key. */
export async function scheduledTasksEnabled(): Promise<boolean> {
    const config = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.SCHEDULED_TASKS_ENABLED)
    return config?.enabled ?? true
}

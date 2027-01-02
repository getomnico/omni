// Changes to settings that the model proposed in chat. Everything here is decided from the
// database and the signed-in user, since the model could have been talked into the proposal.
import type { RequestEvent } from '@sveltejs/kit'
import { eq } from 'drizzle-orm'
import { z } from 'zod'
import { db } from '$lib/server/db'
import { getTypedGlobal, GLOBAL_CONFIGURATION_KEYS } from '$lib/server/db/configuration'
import { getModel, listAllActiveModels, setDefaultModel } from '$lib/server/db/model-providers'
import { syncRuns, type Source } from '$lib/server/db/schema'
import { updateSourceById } from '$lib/server/db/sources'
import {
    DEFAULT_TIMEZONE,
    getUserMemoryMode,
    getUserTimezone,
    normalizeTimezone,
    setUserMemoryMode,
} from '$lib/server/db/userConfiguration'
import { emitModelUpdated, emitSourceUpdated } from '$lib/server/extensions/admin-events'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { canTurnOnSync } from '$lib/server/sources/can-sync'
import { DEFAULT_WORKSPACE_MEMORY_MODE } from '$lib/types/configuration'
import type { SettingChangeCard } from '$lib/types/setting-change'
import { formatSyncInterval, isValidSyncIntervalSeconds } from '$lib/utils/sync-interval'

type ChangeEvent = Pick<RequestEvent, 'request' | 'getClientAddress' | 'locals' | 'fetch'>
type User = NonNullable<App.Locals['user']>

export type PlannedChange = { card: SettingChangeCard; save: () => Promise<void> }
type Plan = PlannedChange | { problem: string }

const value = z.union([z.string(), z.number().int()]).transform(String)
const onOff = z.enum(['on', 'off'])
const changeSchema = z.discriminatedUnion('setting', [
    z.object({ setting: z.literal('time_zone'), value }),
    z.object({ setting: z.literal('memory'), value: onOff }),
    z.object({ setting: z.literal('sync_now'), source_id: z.string() }),
    z.object({ setting: z.literal('syncing'), source_id: z.string(), value: onOff }),
    z.object({ setting: z.literal('sync_interval'), source_id: z.string(), value }),
    z.object({ setting: z.literal('default_model'), value }),
])

// Routes answer with `error`, and SvelteKit's own errors with `message`.
const failureSchema = z.object({ error: z.string().optional(), message: z.string().optional() })

const SWITCH_LABELS = { on: 'On', off: 'Off' }

/** What a proposed change would do for this user right now, and how to save it. */
export async function planSettingChange(input: unknown, event: ChangeEvent): Promise<Plan> {
    const user = event.locals.user
    const parsed = changeSchema.safeParse(input)
    if (!user || !parsed.success) return { problem: "Omni can't make this change." }
    const change = parsed.data
    if (change.setting === 'time_zone') return planTimeZone(change.value, user, event)
    if (change.setting === 'memory') return planMemory(change.value, user)

    if (user.role !== 'admin') return { problem: 'Only admins can change this setting.' }
    if (change.setting === 'default_model') return planDefaultModel(change.value, event)

    const source = await sourcesRepository.getById(change.source_id)
    if (!source || source.isDeleted || source.scope !== 'org') {
        return { problem: 'This source no longer exists.' }
    }
    if (!(await canTurnOnSync(source))) {
        return { problem: `${source.name} can only be changed from its settings page.` }
    }
    switch (change.setting) {
        case 'sync_now':
            return planSyncNow(source, event)
        case 'syncing':
            return change.value === 'on' ? planResume(source, event) : planPause(source, event)
        case 'sync_interval':
            return planSyncInterval(source, change.value, event)
    }
}

async function planTimeZone(value: string, user: User, event: ChangeEvent): Promise<Plan> {
    const timezone = normalizeTimezone(value)
    if (!timezone) return { problem: "This time zone doesn't exist." }
    const current = await getUserTimezone(user.id)
    if (current === timezone) return { problem: `Your time zone is already ${timezone}.` }
    return {
        card: {
            action: 'change your time zone',
            from: current ?? `Not set (${DEFAULT_TIMEZONE})`,
            to: timezone,
            note: null,
        },
        save: () => send(event, '/api/user/settings', 'POST', { timezone }),
    }
}

async function planMemory(mode: 'on' | 'off', user: User): Promise<Plan> {
    const workspace = await getTypedGlobal(GLOBAL_CONFIGURATION_KEYS.MEMORY_MODE_DEFAULT)
    const workspaceMode = workspace?.value ?? DEFAULT_WORKSPACE_MEMORY_MODE
    if (workspaceMode !== 'on') return { problem: 'Memory is off for your workspace.' }
    const current = (await getUserMemoryMode(user.id)) ?? workspaceMode
    if (current === mode) return { problem: `Your memory is already ${mode}.` }
    return {
        card: {
            action: `turn your memory ${mode}`,
            from: SWITCH_LABELS[current],
            to: SWITCH_LABELS[mode],
            note:
                mode === 'off'
                    ? 'Omni will neither read nor save memory. What is saved stays until you delete it.'
                    : null,
        },
        save: () => setUserMemoryMode(user.id, mode),
    }
}

async function planDefaultModel(id: string, event: ChangeEvent): Promise<Plan> {
    const models = await listAllActiveModels()
    const model = models.find((candidate) => candidate.id === id)
    if (!model) return { problem: 'This model no longer exists.' }
    if (model.isDefault) return { problem: `${model.displayName} is already the default model.` }
    const label = ({ displayName, providerName }: (typeof models)[number]) =>
        `${displayName} (${providerName})`
    const current = models.find((candidate) => candidate.isDefault)
    return {
        card: {
            action: 'change the default AI model',
            from: current ? label(current) : 'Not set',
            to: label(model),
            note: model.isSecondary
                ? 'This changes it for everyone in the workspace. It is the secondary model now, so the workspace will have none until you pick another.'
                : 'This changes it for everyone in the workspace.',
        },
        save: async () => {
            const before = await getModel(model.id)
            if (!(await setDefaultModel(model.id))) throw new Error('The model no longer exists.')
            if (before) await emitModelUpdated(event, before)
        },
    }
}

function planSyncNow(source: Source, event: ChangeEvent): Plan {
    if (!source.isActive) return { problem: `${source.name} is paused.` }
    return {
        card: { action: `sync ${source.name} now`, from: null, to: null, note: null },
        save: () => send(event, `/api/sources/${source.id}/sync`, 'POST', {}),
    }
}

async function planResume(source: Source, event: ChangeEvent): Promise<Plan> {
    if (source.isActive) return { problem: `${source.name} is already on.` }
    // What a first sync reads is chosen on the source's page.
    const [run] = await db
        .select({ id: syncRuns.id })
        .from(syncRuns)
        .where(eq(syncRuns.sourceId, source.id))
        .limit(1)
    if (!run) return { problem: `Start ${source.name} for the first time from its settings page.` }
    return {
        card: {
            action: `resume ${source.name}`,
            from: 'Paused',
            to: 'On',
            note: 'It starts syncing right away.',
        },
        save: () => send(event, `/api/sources/${source.id}/start`, 'POST', {}),
    }
}

function planPause(source: Source, event: ChangeEvent): Plan {
    if (!source.isActive) return { problem: `${source.name} is already paused.` }
    return {
        card: {
            action: `pause ${source.name}`,
            from: 'On',
            to: 'Paused',
            note: "It stops syncing, and Omni can't use its actions. What is already synced stays in search.",
        },
        save: async () => {
            await updateSourceById(source.id, { isActive: false })
            await emitSourceUpdated(event, source)
        },
    }
}

function planSyncInterval(source: Source, minutes: string, event: ChangeEvent): Plan {
    const syncIntervalSeconds = /^\d+$/.test(minutes) ? Number(minutes) * 60 : NaN
    if (!isValidSyncIntervalSeconds(syncIntervalSeconds)) {
        return { problem: "This isn't a valid sync interval." }
    }
    if (source.syncIntervalSeconds === syncIntervalSeconds) {
        return { problem: `${source.name} already syncs this often.` }
    }
    return {
        card: {
            action: `change how often ${source.name} syncs`,
            from: formatSyncInterval(source.syncIntervalSeconds),
            to: formatSyncInterval(syncIntervalSeconds),
            note: null,
        },
        save: () => send(event, `/api/sources/${source.id}`, 'PATCH', { syncIntervalSeconds }),
    }
}

/** Goes through the route the settings page uses, which checks the user's role again. */
async function send(
    event: ChangeEvent,
    path: string,
    method: 'POST' | 'PATCH',
    body: Record<string, unknown>,
): Promise<void> {
    const response = await event.fetch(path, {
        method,
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
    })
    if (response.ok) return
    const failure = failureSchema.safeParse(await response.json().catch(() => null))
    const reason = failure.success ? (failure.data.error ?? failure.data.message) : undefined
    throw new Error(reason ?? `the server answered ${response.status}`)
}

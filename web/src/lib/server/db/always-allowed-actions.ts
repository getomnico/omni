import { and, eq, sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { z } from 'zod'
import { db } from './index'
import { getUser } from './configuration'
import { configuration, type ToolApproval } from './schema'
import { USER_CONFIGURATION_KEYS } from './userConfigurationSchema'

const KEY = USER_CONFIGURATION_KEYS.ALWAYS_ALLOWED_ACTIONS
// Each example is another question to the model, so an old one makes room for a new one.
const MAX_EXAMPLES_PER_ACTION = 5
const MAX_EXAMPLE_TEXT = 200
const MAX_EXAMPLE_ITEMS = 10

const allowedActionSchema = z.object({
    id: z.string().min(1),
    source_id: z.string().min(1),
    source_type: z.string().min(1),
    action_name: z.string().min(1),
    // The approved call's input. Later calls are compared with it.
    example: z.record(z.string(), z.unknown()),
})
const storedSchema = z.object({ actions: z.array(allowedActionSchema) })

export type AlwaysAllowedAction = z.infer<typeof allowedActionSchema>

function shorten(value: unknown): unknown {
    if (typeof value === 'string') {
        return value.length > MAX_EXAMPLE_TEXT ? `${value.slice(0, MAX_EXAMPLE_TEXT)}…` : value
    }
    if (Array.isArray(value)) return value.slice(0, MAX_EXAMPLE_ITEMS).map(shorten)
    if (typeof value === 'object' && value !== null) {
        return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shorten(item)]))
    }
    return value
}

/** Null when only a person may approve this call. */
export function allowedActionFrom(approval: ToolApproval): AlwaysAllowedAction | null {
    if (
        approval.actionName === null ||
        approval.sourceId === null ||
        approval.sourceType === null
    ) {
        return null
    }
    return allowedActionSchema.parse({
        id: ulid(),
        source_id: approval.sourceId,
        source_type: approval.sourceType,
        action_name: approval.actionName,
        example: shorten(approval.toolInput),
    })
}

export function withAllowedActions(
    current: AlwaysAllowedAction[],
    added: AlwaysAllowedAction[],
): AlwaysAllowedAction[] {
    return added.reduce((actions, action) => {
        const same = actions.filter(
            (entry) =>
                entry.source_id === action.source_id && entry.action_name === action.action_name,
        )
        const dropped = new Set(
            same.slice(0, Math.max(0, same.length - MAX_EXAMPLES_PER_ACTION + 1)),
        )
        return [...actions.filter((entry) => !dropped.has(entry)), action]
    }, current)
}

export async function listAlwaysAllowedActions(userId: string): Promise<AlwaysAllowedAction[]> {
    const value = await getUser(userId, KEY)
    return value === null ? [] : storedSchema.parse(value).actions
}

async function change(
    userId: string,
    apply: (current: AlwaysAllowedAction[]) => AlwaysAllowedAction[],
): Promise<void> {
    await db.transaction(async (tx) => {
        await tx.execute(sql`
            INSERT INTO configuration (scope, user_id, key, value)
            VALUES ('user', ${userId}, ${KEY}, '{"actions": []}'::jsonb)
            ON CONFLICT (user_id, key) WHERE scope = 'user' DO NOTHING
        `)
        const where = and(
            eq(configuration.scope, 'user'),
            eq(configuration.userId, userId),
            eq(configuration.key, KEY),
        )
        const [row] = await tx
            .select({ value: configuration.value })
            .from(configuration)
            .where(where)
            .for('update')
        const actions = apply(storedSchema.parse(row.value).actions)
        await tx
            .update(configuration)
            .set({ value: { actions }, updatedAt: new Date() })
            .where(where)
    })
}

export async function addAlwaysAllowedActions(
    userId: string,
    actions: AlwaysAllowedAction[],
): Promise<void> {
    await change(userId, (current) => withAllowedActions(current, actions))
}

export async function removeAlwaysAllowedAction(userId: string, id: string): Promise<void> {
    await change(userId, (current) => current.filter((action) => action.id !== id))
}

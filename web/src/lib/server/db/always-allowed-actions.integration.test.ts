import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { createTestUser, startTestDb, stopTestDb } from './test-setup'
import type * as schema from './schema'

const holder = vi.hoisted(() => ({ db: null as PostgresJsDatabase<typeof schema> | null }))
vi.mock('./index', () => ({
    get db() {
        return holder.db
    },
}))

const {
    addAlwaysAllowedActions,
    listAlwaysAllowedActions,
    removeAlwaysAllowedAction,
    withAllowedActions,
} = await import('./always-allowed-actions')

function action(id: string, actionName = 'create_issue') {
    return {
        id,
        source_id: 'source-1',
        source_type: 'jira',
        action_name: actionName,
        example: { project: id },
    }
}

let db: PostgresJsDatabase<typeof schema>

beforeAll(async () => {
    db = await startTestDb()
    holder.db = db
})

afterAll(async () => {
    await stopTestDb()
})

describe('always-allowed actions', () => {
    it('are kept per person and can be removed one at a time', async () => {
        const user = await createTestUser(db)
        const other = await createTestUser(db)
        expect(await listAlwaysAllowedActions(user)).toEqual([])

        await Promise.all([
            addAlwaysAllowedActions(user, [action('a')]),
            addAlwaysAllowedActions(user, [action('b')]),
        ])

        const ids = (await listAlwaysAllowedActions(user)).map((entry) => entry.id)
        expect(ids.sort()).toEqual(['a', 'b'])
        expect(await listAlwaysAllowedActions(other)).toEqual([])

        await removeAlwaysAllowedAction(user, 'a')
        expect(await listAlwaysAllowedActions(user)).toEqual([action('b')])
    })

    it('drop the oldest example of the same action after five', () => {
        const five = ['1', '2', '3', '4', '5'].map((id) => action(id))
        const kept = withAllowedActions([action('x', 'add_comment'), ...five], [action('6')])
        expect(kept.map((entry) => entry.id)).toEqual(['x', '2', '3', '4', '5', '6'])
    })
})

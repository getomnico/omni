import { describe, it, expect, beforeAll, afterAll, beforeEach, vi } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { eq, sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import * as fs from 'fs'
import * as path from 'path'
import { startTestDb, stopTestDb, createTestUser, getTestDb } from './test-setup'
import * as schema from './schema'

vi.mock('./index', () => ({
    get db() {
        return getTestDb()
    },
}))

const { setSourceWritesAllowed, updateSourceById } = await import('./sources')

let db: PostgresJsDatabase<typeof schema>
let userId: string

beforeAll(async () => {
    db = await startTestDb()
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    await db.delete(schema.sources)
    userId = await createTestUser(db)
})

async function addSource(
    sourceType: string,
    config: Record<string, unknown>,
    integrationType = 'connector',
): Promise<string> {
    const id = ulid()
    if (integrationType === 'remote_mcp') {
        const connectorId = `remote_mcp:${sourceType}`
        await db.execute(
            sql`INSERT INTO connectors (id, display_name, origin, delivery_mode)
                VALUES (${connectorId}, ${sourceType}, 'remote_mcp', 'none')
                ON CONFLICT DO NOTHING`,
        )
        await db.execute(
            sql`INSERT INTO source_types (slug, connector_id) VALUES (${sourceType}, ${connectorId})
                ON CONFLICT DO NOTHING`,
        )
    }
    await db.insert(schema.sources).values({
        id,
        name: sourceType,
        sourceType,
        integrationType,
        config,
        createdBy: userId,
    })
    return id
}

async function configOf(id: string): Promise<Record<string, unknown>> {
    const [row] = await db.select().from(schema.sources).where(eq(schema.sources.id, id))
    return row.config as Record<string, unknown>
}

describe('Allow write tools', () => {
    it('stores the choice as read_only next to the other settings', async () => {
        const id = await addSource('jira', { base_url: 'https://acme.atlassian.net' })

        await setSourceWritesAllowed(id, true)
        expect(await configOf(id)).toEqual({
            base_url: 'https://acme.atlassian.net',
            read_only: false,
        })

        await setSourceWritesAllowed(id, false)
        expect((await configOf(id)).read_only).toBe(true)
    })

    it('survives saving the source settings', async () => {
        const id = await addSource('jira', { base_url: 'https://acme.atlassian.net' })
        await setSourceWritesAllowed(id, true)

        await updateSourceById(id, { config: { base_url: 'https://other.atlassian.net' } })

        expect(await configOf(id)).toEqual({
            base_url: 'https://other.atlassian.net',
            read_only: false,
        })
    })

    it('stays unset when saving a source that never chose', async () => {
        const id = await addSource('jira', {})

        await updateSourceById(id, { config: { base_url: 'https://acme.atlassian.net' } })

        expect(await configOf(id)).toEqual({ base_url: 'https://acme.atlassian.net' })
    })
})

describe('migration 128', () => {
    const migration = fs.readFileSync(
        path.resolve(
            __dirname,
            '../../../../../services/migrations/128_fold_write_tool_flags_into_read_only.sql',
        ),
        'utf-8',
    )

    it('keeps the effective write setting of existing sources', async () => {
        const snowflakeOn = await addSource('snowflake', {
            write_tools_enabled: true,
            read_only: false,
        })
        const remoteOn = await addSource('docs-mcp', { write_tools_enabled: true }, 'remote_mcp')
        const remoteOff = await addSource('wiki-mcp', { write_tools_enabled: false }, 'remote_mcp')
        const remoteUnset = await addSource('crm-mcp', {}, 'remote_mcp')

        await db.execute(sql.raw(migration))

        expect(await configOf(snowflakeOn)).toEqual({ read_only: false })
        expect(await configOf(remoteOn)).toEqual({ read_only: false })
        expect(await configOf(remoteOff)).toEqual({ read_only: true })
        expect(await configOf(remoteUnset)).toEqual({})
    })

    it('turns Snowflake writes off unless both old flags allowed them', async () => {
        const writesOnly = await addSource('snowflake', { write_tools_enabled: true })

        await db.execute(sql.raw(migration))

        expect(await configOf(writesOnly)).toEqual({ read_only: true })
    })
})

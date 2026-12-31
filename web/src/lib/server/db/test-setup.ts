import { drizzle, type PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import postgres from 'postgres'
import { inject } from 'vitest'
import * as schema from './schema'
import { ulid } from 'ulid'

declare module 'vitest' {
    export interface ProvidedContext {
        testServicesUrl: string
    }
}

let databaseUrl: string
let sql: ReturnType<typeof postgres>
let db: PostgresJsDatabase<typeof schema>

/** Gives this test file its own migrated database on the run's shared Postgres. */
export async function startTestDb(): Promise<PostgresJsDatabase<typeof schema>> {
    databaseUrl = await requestTestService('postgres')
    sql = postgres(databaseUrl, { max: 5 })
    db = drizzle(sql, { schema })
    return db
}

export async function stopTestDb(): Promise<void> {
    await sql.end()
}

export function getTestDbUrl(): string {
    return databaseUrl
}

/** Gives this test file an empty database on the run's shared Redis. */
export function startTestRedis(): Promise<string> {
    return requestTestService('redis')
}

async function requestTestService(service: 'postgres' | 'redis'): Promise<string> {
    const response = await fetch(`${inject('testServicesUrl')}/${service}`)
    const body = await response.text()
    if (!response.ok) throw new Error(`Could not start ${service} for tests: ${body}`)
    return body
}

export function getTestDb(): PostgresJsDatabase<typeof schema> {
    return db
}

export async function createTestUser(database: PostgresJsDatabase<typeof schema>): Promise<string> {
    const userId = ulid()
    await database.insert(schema.user).values({
        id: userId,
        email: `test-${userId}@example.com`,
        passwordHash: 'test-hash',
        role: 'user',
    })
    return userId
}

export async function createTestChat(
    database: PostgresJsDatabase<typeof schema>,
    userId: string,
    title?: string,
): Promise<string> {
    const chatId = ulid()
    await database.insert(schema.chats).values({
        id: chatId,
        userId,
        title: title || 'Test Chat',
    })
    return chatId
}

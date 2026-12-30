import { PostgreSqlContainer, type StartedPostgreSqlContainer } from '@testcontainers/postgresql'
import { drizzle, type PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import postgres from 'postgres'
import * as fs from 'fs'
import * as path from 'path'
import * as schema from './schema'
import { ulid } from 'ulid'

const MIGRATIONS_DIR = path.resolve(__dirname, '../../../../../services/migrations')
// The database login that the migrator creates for the services.
const SERVICE_LOGIN = { username: 'omni_service', password: 'service-password' }

let container: StartedPostgreSqlContainer
let sql: ReturnType<typeof postgres>
let db: PostgresJsDatabase<typeof schema>

export async function startTestDb(): Promise<PostgresJsDatabase<typeof schema>> {
    container = await new PostgreSqlContainer('paradedb/paradedb:0.24.0-pg17').start()

    const admin = postgres(container.getConnectionUri(), { max: 1 })
    await runMigrations(admin)
    await admin.end()
    await createServiceLogin()

    // Connect as the web app does, so that the tests catch missing rights.
    sql = postgres(getTestDbUrl(), { max: 5 })
    db = drizzle(sql, { schema })

    return db
}

export async function stopTestDb(): Promise<void> {
    await sql.end()
    await container.stop()
}

export function getTestDbUrl(): string {
    const url = new URL(container.getConnectionUri())
    url.username = SERVICE_LOGIN.username
    url.password = SERVICE_LOGIN.password
    return url.toString()
}

export function getTestDb(): PostgresJsDatabase<typeof schema> {
    return db
}

async function runMigrations(sqlClient: ReturnType<typeof postgres>): Promise<void> {
    const files = fs
        .readdirSync(MIGRATIONS_DIR)
        .filter((f) => f.endsWith('.sql'))
        .sort()

    for (const file of files) {
        const content = fs.readFileSync(path.join(MIGRATIONS_DIR, file), 'utf-8')
        try {
            await sqlClient.unsafe(content)
        } catch (err: any) {
            console.warn(`Migration ${file} failed: ${err.message}`)
        }
    }
}

async function createServiceLogin(): Promise<void> {
    const script = 'create-service-login.sh'
    await container.copyFilesToContainer([
        { source: path.join(MIGRATIONS_DIR, script), target: `/tmp/${script}` },
    ])
    const adminUrl = new URL(container.getConnectionUri())
    adminUrl.hostname = 'localhost'
    adminUrl.port = '5432'
    const result = await container.exec(
        // The script expects the history that sqlx keeps, which runMigrations doesn't.
        [
            'bash',
            '-c',
            `psql "$DATABASE_URL" -c 'CREATE TABLE _sqlx_migrations (version bigint)' && bash /tmp/${script}`,
        ],
        {
            env: {
                DATABASE_URL: adminUrl.toString(),
                DATABASE_HOST: 'localhost',
                DATABASE_PORT: '5432',
                DATABASE_NAME: container.getDatabase(),
                DATABASE_USERNAME: container.getUsername(),
                DATABASE_SERVICE_USERNAME: SERVICE_LOGIN.username,
                DATABASE_SERVICE_PASSWORD: SERVICE_LOGIN.password,
            },
        },
    )
    if (result.exitCode !== 0) throw new Error(`${script} failed: ${result.output}`)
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

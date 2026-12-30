import { PostgreSqlContainer, type StartedPostgreSqlContainer } from '@testcontainers/postgresql'
import { RedisContainer, type StartedRedisContainer } from '@testcontainers/redis'
import * as fs from 'node:fs'
import * as path from 'node:path'
import postgres from 'postgres'

const MIGRATIONS_DIR = path.resolve(import.meta.dirname, '../services/migrations')
// Upgrades old ParadeDB versions and rejects newer ones, so run-migrations.sh
// skips it for new databases too.
const PARADEDB_UPGRADE = '085_upgrade_paradedb_to_0.23.1.sql'
// The database login that the migrator creates for the services.
const SERVICE_LOGIN = { username: 'omni_service', password: 'service-password' }
const TEMPLATE_DATABASE = 'omni_template'
export const REDIS_DATABASES = 256

/** Starts Postgres with a migrated template database, for createDatabase to copy. */
export async function startPostgres(): Promise<StartedPostgreSqlContainer> {
    // The data is thrown away, so skip the disk syncs that make it durable.
    const container = await new PostgreSqlContainer('paradedb/paradedb:0.24.0-pg17')
        .withCommand([
            'postgres',
            ...['fsync=off', 'synchronous_commit=off', 'max_connections=500'].flatMap((setting) => [
                '-c',
                setting,
            ]),
        ])
        .start()

    const admin = postgres(container.getConnectionUri(), { max: 1 })
    await admin.unsafe(`CREATE DATABASE ${TEMPLATE_DATABASE}`)
    await admin.end()

    const template = postgres(databaseUri(container, TEMPLATE_DATABASE), {
        max: 1,
        onnotice: () => {},
    })
    try {
        const files = fs
            .readdirSync(MIGRATIONS_DIR)
            .filter((file) => file.endsWith('.sql') && file !== PARADEDB_UPGRADE)
            .sort()
        for (const file of files) {
            await template.unsafe(fs.readFileSync(path.join(MIGRATIONS_DIR, file), 'utf-8'))
        }
    } finally {
        // Postgres can't copy a database that has open connections.
        await template.end()
    }
    await runMigratorScripts(container)
    return container
}

/** Copies the template database and returns its URL. */
export async function createDatabase(
    container: StartedPostgreSqlContainer,
    name: string,
): Promise<string> {
    const admin = postgres(container.getConnectionUri(), { max: 1 })
    try {
        await admin.unsafe(`CREATE DATABASE ${name} TEMPLATE ${TEMPLATE_DATABASE}`)
    } finally {
        await admin.end()
    }
    // Connect as the web app does, so that the tests catch missing rights.
    const uri = new URL(databaseUri(container, name))
    uri.username = SERVICE_LOGIN.username
    uri.password = SERVICE_LOGIN.password
    return uri.toString()
}

export function startRedis(): Promise<StartedRedisContainer> {
    return new RedisContainer('redis:7')
        .withCommand(['redis-server', '--databases', String(REDIS_DATABASES)])
        .start()
}

async function runMigratorScripts(container: StartedPostgreSqlContainer): Promise<void> {
    const scripts = ['create-service-login.sh', 'restrict-document-reads.sh']
    await container.copyFilesToContainer(
        scripts.map((script) => ({
            source: path.join(MIGRATIONS_DIR, script),
            target: `/tmp/${script}`,
        })),
    )
    const adminUrl = new URL(databaseUri(container, TEMPLATE_DATABASE))
    adminUrl.hostname = 'localhost'
    adminUrl.port = '5432'
    const result = await container.exec(
        // The first script expects the history that sqlx keeps, which startPostgres doesn't.
        [
            'bash',
            '-c',
            [
                `psql "$DATABASE_URL" -c 'CREATE TABLE _sqlx_migrations (version bigint)'`,
                ...scripts.map((script) => `bash /tmp/${script}`),
            ].join(' && '),
        ],
        {
            env: {
                DATABASE_URL: adminUrl.toString(),
                DATABASE_HOST: 'localhost',
                DATABASE_PORT: '5432',
                DATABASE_NAME: TEMPLATE_DATABASE,
                DATABASE_USERNAME: container.getUsername(),
                DATABASE_SERVICE_USERNAME: SERVICE_LOGIN.username,
                DATABASE_SERVICE_PASSWORD: SERVICE_LOGIN.password,
            },
        },
    )
    if (result.exitCode !== 0) throw new Error(`The migrator scripts failed: ${result.output}`)
}

function databaseUri(container: StartedPostgreSqlContainer, database: string): string {
    const uri = new URL(container.getConnectionUri())
    uri.pathname = `/${database}`
    return uri.toString()
}

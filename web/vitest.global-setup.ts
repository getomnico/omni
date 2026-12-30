import { PostgreSqlContainer, type StartedPostgreSqlContainer } from '@testcontainers/postgresql'
import { RedisContainer, type StartedRedisContainer } from '@testcontainers/redis'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import * as fs from 'node:fs'
import * as path from 'node:path'
import postgres from 'postgres'
import type { TestProject } from 'vitest/node'

const MIGRATIONS_DIR = path.resolve(__dirname, '../services/migrations')
// Upgrades old ParadeDB versions and rejects newer ones, so run-migrations.sh
// skips it for new databases too.
const PARADEDB_UPGRADE = '085_upgrade_paradedb_to_0.23.1.sql'
const TEMPLATE_DATABASE = 'omni_template'
const REDIS_DATABASES = 256

/**
 * One Postgres and one Redis for the whole run. Test files run in separate
 * processes, so they ask for a database over HTTP. The containers start on the
 * first request, which keeps runs without database tests fast.
 */
export default async function setup(project: TestProject) {
    let postgresContainer: Promise<StartedPostgreSqlContainer> | undefined
    let redisContainer: Promise<StartedRedisContainer> | undefined
    let databases = 0
    let redisDatabases = 0

    async function createDatabase(): Promise<string> {
        postgresContainer ??= startPostgres()
        const container = await postgresContainer
        const name = `omni_test_${databases++}`
        const admin = postgres(container.getConnectionUri(), { max: 1 })
        try {
            await admin.unsafe(`CREATE DATABASE ${name} TEMPLATE ${TEMPLATE_DATABASE}`)
        } finally {
            await admin.end()
        }
        return databaseUri(container, name)
    }

    async function createRedisDatabase(): Promise<string> {
        const number = redisDatabases++
        if (number >= REDIS_DATABASES) {
            throw new Error(`One run can use at most ${REDIS_DATABASES} Redis databases`)
        }
        redisContainer ??= new RedisContainer('redis:7')
            .withCommand(['redis-server', '--databases', String(REDIS_DATABASES)])
            .start()
        return `${(await redisContainer).getConnectionUrl()}/${number}`
    }

    const server = createServer(async (request, response) => {
        try {
            const url =
                request.url === '/redis' ? await createRedisDatabase() : await createDatabase()
            response.end(url)
        } catch (error) {
            response.statusCode = 500
            response.end(String(error))
        }
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    project.provide('testServicesUrl', `http://127.0.0.1:${(server.address() as AddressInfo).port}`)

    return async () => {
        server.closeAllConnections()
        server.close()
        const started = await Promise.allSettled([postgresContainer, redisContainer])
        for (const container of started) {
            if (container.status === 'fulfilled') await container.value?.stop()
        }
    }
}

async function startPostgres(): Promise<StartedPostgreSqlContainer> {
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
    return container
}

function databaseUri(container: StartedPostgreSqlContainer, database: string): string {
    const uri = new URL(container.getConnectionUri())
    uri.pathname = `/${database}`
    return uri.toString()
}

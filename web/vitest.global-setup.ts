import type { StartedPostgreSqlContainer } from '@testcontainers/postgresql'
import type { StartedRedisContainer } from '@testcontainers/redis'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import type { TestProject } from 'vitest/node'
import { createDatabase, REDIS_DATABASES, startPostgres, startRedis } from './test-containers'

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

    async function createTestDatabase(): Promise<string> {
        postgresContainer ??= startPostgres()
        return createDatabase(await postgresContainer, `omni_test_${databases++}`)
    }

    async function createRedisDatabase(): Promise<string> {
        const number = redisDatabases++
        if (number >= REDIS_DATABASES) {
            throw new Error(`One run can use at most ${REDIS_DATABASES} Redis databases`)
        }
        redisContainer ??= startRedis()
        return `${(await redisContainer).getConnectionUrl()}/${number}`
    }

    const server = createServer(async (request, response) => {
        try {
            const url =
                request.url === '/redis' ? await createRedisDatabase() : await createTestDatabase()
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

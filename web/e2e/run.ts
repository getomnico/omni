import { spawn } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { text } from 'node:stream/consumers'
import postgres, { type Sql } from 'postgres'
import { createClient } from 'redis'
import { z } from 'zod'
import { createDatabase, startPostgres, startRedis } from '../test-containers'

/**
 * Runs Playwright against its own database, Redis and stand-in services.
 * Playwright starts the web app before its global setup, so these have to be
 * running before Playwright does.
 */
async function main(): Promise<number> {
    const postgresContainer = await startPostgres()
    const redisContainer = await startRedis()
    try {
        const databaseUrl = await createDatabase(postgresContainer, 'omni_e2e')
        const sql = postgres(databaseUrl)
        const redis = createClient({ url: redisContainer.getConnectionUrl() })
        await redis.connect()
        const services = await startStandInServices(sql, redis)
        try {
            await finishSetup(sql)
            const database = new URL(databaseUrl)
            return await runPlaywright({
                DATABASE_HOST: database.hostname,
                DATABASE_PORT: database.port,
                DATABASE_NAME: database.pathname.slice(1),
                DATABASE_USERNAME: database.username,
                DATABASE_PASSWORD: database.password,
                REDIS_URL: redisContainer.getConnectionUrl(),
                AI_SERVICE_URL: services.url,
                SEARCHER_URL: services.url,
                CONNECTOR_MANAGER_URL: services.url,
                SESSION_COOKIE_NAME: 'auth-session',
            })
        } finally {
            services.stop()
            await Promise.all([sql.end(), redis.disconnect()])
        }
    } finally {
        await Promise.all([postgresContainer.stop(), redisContainer.stop()])
    }
}

/** Without this, the first admin to sign in is sent to first-run setup. */
async function finishSetup(sql: Sql): Promise<void> {
    await sql`
        INSERT INTO configuration (scope, key, value)
        VALUES ('global', 'setup_admin', ${sql.json({ status: 'finished' })})
    `
}

const builtInConnectorsSchema = z.array(
    z.looseObject({
        connector_id: z.string(),
        source_types: z.array(z.object({ slug: z.string() })),
    }),
)

/** The connectors that have a test, as omni-connector-manager lists them. */
function connectorCatalog() {
    const file = new URL('../../services/connector-manager/catalog.json', import.meta.url)
    return builtInConnectorsSchema
        .parse(JSON.parse(readFileSync(file, 'utf-8')))
        .filter((connector) => ['github', 'google_ads'].includes(connector.connector_id))
        .flatMap((connector) =>
            connector.source_types.map(({ slug }) => ({
                source_type: slug,
                running: true,
                manifest: {
                    access_modes: [],
                    ...connector,
                    integration_type: 'connector',
                    source_types: [slug],
                },
            })),
        )
}

const chatSearchSchema = z.object({ user_id: z.string(), query: z.string() })

/**
 * Answers the calls that the chat pages make to omni-ai and omni-searcher, and
 * the sources pages to omni-connector-manager.
 * Response streams don't come from here: the web app replays them from fixtures.
 */
async function startStandInServices(
    sql: Sql,
    redis: ReturnType<typeof createClient>,
): Promise<{ url: string; stop: () => void }> {
    async function answer(path: string, body: string): Promise<unknown> {
        const steering = path.match(/^\/chat\/([^/]+)\/steering$/)
        if (steering) {
            const lock = await redis.get(`chat:runlock:${steering[1]}`)
            return { status: lock === 'open' ? 'queued' : 'inactive' }
        }
        if (path === '/chats/search') {
            const { user_id, query } = chatSearchSchema.parse(JSON.parse(body))
            const chats = await sql<{ id: string }[]>`
                SELECT id FROM chats WHERE user_id = ${user_id} AND title ILIKE ${`%${query}%`}
            `
            return {
                results: chats.map(({ id }) => ({
                    chat_id: id,
                    title_parts: [],
                    source: 'title',
                    snippet: null,
                })),
            }
        }
        const status = path.match(/^\/chat\/([^/]+)\/stream\/status$/)
        if (status) {
            return { running: (await redis.get(`chat:runlock:${status[1]}`)) === 'open' }
        }
        if (path === '/models') return []
        if (path === '/connectors/catalog') {
            return { starts_on_demand: false, connectors: connectorCatalog() }
        }
        if (path === '/connectors' || path === '/sources') return []
        const sourceId = path.match(/^\/sources\/([^/]+)$/)
        if (sourceId) {
            const [source] = await sql`SELECT * FROM sources WHERE id = ${sourceId[1]}`
            return source && { source, health: 'healthy', sync_runs: [], has_write_tools: false }
        }
        if (/^\/users\/[^/]+\/running-chats$/.test(path)) return { chat_ids: [] }
        return undefined
    }

    const server = createServer(async (request, response) => {
        const reply = (status: number, body: unknown) => {
            response.writeHead(status, { 'Content-Type': 'application/json' })
            response.end(JSON.stringify(body))
        }
        try {
            const result = await answer(request.url ?? '', await text(request))
            if (result === undefined) reply(404, { detail: `No stand-in for ${request.url}` })
            else reply(200, result)
        } catch (error) {
            reply(500, { detail: String(error) })
        }
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))

    return {
        url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
        stop: () => {
            server.closeAllConnections()
            server.close()
        },
    }
}

function runPlaywright(env: Record<string, string>): Promise<number> {
    const playwright = spawn('playwright', ['test', ...process.argv.slice(2)], {
        stdio: 'inherit',
        env: { ...process.env, ...env },
    })
    return new Promise((resolve, reject) => {
        playwright.on('error', reject)
        playwright.on('exit', (code) => resolve(code ?? 1))
    })
}

process.exitCode = await main()

import postgres from 'postgres'
import { constructDatabaseUrl } from './config.js'

const subscribers = new Set<() => void>()
let listening: Promise<void> | null = null

async function listen(): Promise<void> {
    const client = postgres(constructDatabaseUrl(), { max: 1 })
    try {
        await client.listen('sync_run_update', () => {
            for (const notify of subscribers) notify()
        })
    } catch (error) {
        await client.end()
        throw error
    }
    // An open connection would keep the process from exiting.
    process.once('SIGTERM', () => client.end())
    process.once('SIGINT', () => client.end())
}

/**
 * Calls `notify` whenever a sync run changes, until the returned function is called. LISTEN needs
 * a connection of its own, so all subscribers share one: with one each, a single person could
 * use up the database's connections.
 */
export async function onSyncRunUpdate(notify: () => void): Promise<() => void> {
    listening ??= listen().catch((error) => {
        listening = null
        throw error
    })
    await listening
    subscribers.add(notify)
    return () => subscribers.delete(notify)
}

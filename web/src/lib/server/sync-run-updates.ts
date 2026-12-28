import postgres from 'postgres'
import { constructDatabaseUrl } from './config.js'

const subscribers = new Set<() => void>()
let listening: Promise<void> | null = null

async function listen(): Promise<void> {
    const client = postgres(constructDatabaseUrl(), { max: 1 })
    // An open connection would keep the process from exiting.
    const close = () => client.end()
    process.once('SIGTERM', close)
    process.once('SIGINT', close)
    try {
        await client.listen('sync_run_update', () => {
            for (const notify of subscribers) notify()
        })
    } catch (error) {
        process.off('SIGTERM', close)
        process.off('SIGINT', close)
        await client.end()
        throw error
    }
}

/**
 * Calls `notify` whenever a sync run changes, until the returned function is called. LISTEN needs
 * a connection of its own, so all subscribers share one.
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

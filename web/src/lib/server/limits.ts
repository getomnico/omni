/**
 * Most users whose data a single source may sync, from MAX_SYNCED_USERS.
 * Unset, empty, zero or invalid means no limit.
 */
export function getMaxSyncedUsers(): number | null {
    const n = parseInt(process.env.MAX_SYNCED_USERS ?? '', 10)
    return Number.isFinite(n) && n > 0 ? n : null
}

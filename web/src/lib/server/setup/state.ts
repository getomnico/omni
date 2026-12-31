import { getGlobal, getUser, setGlobal, setUser } from '$lib/server/db/configuration'
import type { SetupAudience } from '$lib/setup/types'

/** `started` once someone opens setup, `finished` once they finish or dismiss it. */
export type SetupState = 'started' | 'finished'

// Admins share one workspace setup. Each member has their own.
const ADMIN_KEY = 'setup_admin'
const MEMBER_KEY = 'setup_member'

function parseState(key: string, value: Record<string, unknown> | null): SetupState | null {
    if (value === null) return null
    if (value.status === 'started' || value.status === 'finished') return value.status
    throw new Error(`Invalid configuration value for "${key}": expected started or finished`)
}

export async function getSetupState(
    audience: SetupAudience,
    userId: string,
): Promise<SetupState | null> {
    return audience === 'admin'
        ? parseState(ADMIN_KEY, await getGlobal(ADMIN_KEY))
        : parseState(MEMBER_KEY, await getUser(userId, MEMBER_KEY))
}

export async function setSetupState(
    audience: SetupAudience,
    userId: string,
    state: SetupState,
): Promise<void> {
    if (audience === 'admin') await setGlobal(ADMIN_KEY, { status: state })
    else await setUser(userId, MEMBER_KEY, { status: state })
}

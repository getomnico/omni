import { json } from '@sveltejs/kit'
import { listLocalFolders } from '$lib/server/localFolders'
import type { RequestHandler } from './$types'

/** The folders the user's desktop devices share right now, for attaching to a chat. */
export const GET: RequestHandler = async ({ locals }) => {
    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }
    return json({ devices: await listLocalFolders(locals.user.id) })
}

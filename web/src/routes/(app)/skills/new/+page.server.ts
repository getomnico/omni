import type { PageServerLoad } from './$types.js'
import { requireActiveUser } from '$lib/server/authHelpers.js'

export const load: PageServerLoad = async ({ locals }) => {
    const { user } = requireActiveUser(locals)
    return { user }
}

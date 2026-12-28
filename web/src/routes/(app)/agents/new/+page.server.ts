import type { PageServerLoad } from './$types.js'
import { requireActiveUser } from '$lib/server/authHelpers.js'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { listAllActiveModels } from '$lib/server/db/model-providers.js'

export const load: PageServerLoad = async ({ locals }) => {
    const { user } = requireActiveUser(locals)

    const visible = await sourcesRepository.getVisibleActiveForUser(user.id)
    const sources = visible.map(({ id, name, sourceType }) => ({ id, name, sourceType }))
    const models = await listAllActiveModels()

    return { user, sources, models }
}

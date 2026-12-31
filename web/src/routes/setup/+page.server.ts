import { redirect } from '@sveltejs/kit'
import { setupAudienceFor } from '$lib/server/setup'
import { setSetupState } from '$lib/server/setup/state'
import { loadPersonalConnectorOffers } from '$lib/server/personal-connections'
import { sourcesRepository } from '$lib/server/repositories/sources'
import type { OrgProvidedApp } from '$lib/personal-connections'
import { supportsDataSync } from '$lib/types'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals, parent }) => {
    const { audience } = await parent()
    const user = locals.user!
    // Members see which apps their organization already connected for them.
    let providedByOrg: OrgProvidedApp[] = []
    if (audience === 'member') {
        const userSources = (await sourcesRepository.getByUserId(user.id)).filter((source) =>
            supportsDataSync(source.integrationType),
        )
        providedByOrg = (
            await loadPersonalConnectorOffers({
                email: user.email,
                userSources,
                logger: locals.logger,
            })
        ).providedByOrg
    }
    return { providedByOrg }
}

export const actions: Actions = {
    finish: async ({ locals }) => {
        if (!locals.user) throw redirect(302, '/login')
        await setSetupState(setupAudienceFor(locals.user), locals.user.id, 'finished')
        throw redirect(303, '/')
    },
}

import { redirect } from '@sveltejs/kit'
import { setupAudienceFor } from '$lib/server/setup'
import { setSetupState } from '$lib/server/setup/state'
import type { Actions } from './$types'

export const actions: Actions = {
    finish: async ({ locals }) => {
        if (!locals.user) throw redirect(302, '/login')
        await setSetupState(setupAudienceFor(locals.user), locals.user.id, 'finished')
        throw redirect(303, '/')
    },
}

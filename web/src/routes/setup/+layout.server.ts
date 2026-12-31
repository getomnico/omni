import { redirect } from '@sveltejs/kit'
import { listSetupSteps, setupAudienceFor } from '$lib/server/setup'
import { getSetupState, setSetupState } from '$lib/server/setup/state'
import type { LayoutServerLoad } from './$types'

export const load: LayoutServerLoad = async ({ locals, depends }) => {
    if (!locals.user) throw redirect(302, '/login')
    if (!locals.user.isActive) throw redirect(302, '/login?error=account-inactive')

    depends('app:setup')
    const ctx = { user: locals.user, logger: locals.logger }
    const audience = setupAudienceFor(locals.user)
    const steps = await listSetupSteps(ctx, audience)
    if (steps.length === 0) throw redirect(302, '/')

    // Opening setup is what stops the redirect to it, so a person is sent here once.
    if ((await getSetupState(audience, locals.user.id)) === null) {
        await setSetupState(audience, locals.user.id, 'started')
    }

    return {
        audience,
        steps: steps.map(({ step }) => step),
    }
}

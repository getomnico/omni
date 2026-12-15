import { redirect } from '@sveltejs/kit'
import { setupAudienceFor, setupStepDefinitions } from '$lib/server/setup'
import type { PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals, params, parent }) => {
    const { steps } = await parent()
    if (!steps.some((step) => step.id === params.step)) throw redirect(302, '/setup')

    const user = locals.user!
    const definition = setupStepDefinitions().find(
        (candidate) =>
            candidate.id === params.step && candidate.audience === setupAudienceFor(user),
    )
    const data = await definition?.load?.({ user, logger: locals.logger })
    return { stepId: params.step, stepData: data }
}

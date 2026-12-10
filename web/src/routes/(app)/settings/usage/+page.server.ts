import { redirect } from '@sveltejs/kit'
import { loadUsageSummary, rangeFromUrl } from '$lib/usage'
import type { PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals, url, fetch }) => {
    if (!locals.user) {
        throw redirect(302, '/login')
    }
    const days = rangeFromUrl(url)
    return { days, summary: await loadUsageSummary(fetch, 'me', days) }
}

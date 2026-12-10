import { requireAdmin } from '$lib/server/authHelpers'
import { loadUsageSummary, rangeFromUrl } from '$lib/usage'
import type { PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ locals, url, fetch }) => {
    requireAdmin(locals)
    const days = rangeFromUrl(url)
    return { days, summary: await loadUsageSummary(fetch, 'org', days) }
}

import { serviceFetch } from '$lib/server/service-secret'
import { json } from '@sveltejs/kit'
import { getConfig } from '$lib/server/config'
import { usageSummarySchema } from '$lib/usage'
import type { RequestHandler } from './$types.js'

const DATE = /^\d{4}-\d{2}-\d{2}$/
const DAYS = /^\d{1,3}$/

// Returns only the signed-in user's own usage.
export const GET: RequestHandler = async ({ url, locals }) => {
    if (!locals.user) {
        return json({ error: 'Sign in to see usage' }, { status: 401 })
    }

    if (url.searchParams.has('user_id')) {
        return json({ error: "You can't ask for another user's usage" }, { status: 403 })
    }

    const params = new URLSearchParams({ user_id: locals.user.id })
    for (const name of ['start', 'end']) {
        const value = url.searchParams.get(name)
        if (value === null) continue
        if (!DATE.test(value)) {
            return json({ error: `${name} must be a date like 2026-01-31` }, { status: 400 })
        }
        params.set(name, value)
    }
    const days = url.searchParams.get('days')
    if (days !== null) {
        if (!DAYS.test(days)) {
            return json({ error: 'days must be a whole number' }, { status: 400 })
        }
        params.set('days', days)
    }

    const { services } = getConfig()
    const response = await serviceFetch(`${services.aiServiceUrl}/usage/summary?${params}`)
    if (response.status === 400) {
        const body = (await response.json()) as { detail: string }
        return json({ error: body.detail }, { status: 400 })
    }
    if (!response.ok) {
        return json({ error: 'Failed to load usage' }, { status: 502 })
    }

    const summary = usageSummarySchema.safeParse(await response.json())
    if (!summary.success) {
        locals.logger.error('Usage summary from the AI service did not parse', summary.error)
        return json({ error: 'Failed to load usage' }, { status: 502 })
    }
    return json(summary.data)
}

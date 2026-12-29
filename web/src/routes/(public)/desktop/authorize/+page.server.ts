import { error, redirect } from '@sveltejs/kit'
import { authorizeRedirect, createDesktopCode, parseAuthorizeRequest } from '$lib/server/desktop'
import { sessionCanAddFactor } from '$lib/server/two-factor'
import type { Actions, PageServerLoad } from './$types'

const SECOND_STEP_NEEDED =
    'Sign out and sign in again, with your second step, to connect the desktop app.'

/**
 * Only a browser session may allow a device: not an API key, and not a session that skipped a
 * second factor the user has, since the device's sessions count as having passed it.
 */
async function canAllowDevice(locals: App.Locals): Promise<boolean> {
    const { user, session } = locals
    if (!user || !session) return false
    return sessionCanAddFactor(user, session)
}

export const load: PageServerLoad = async ({ url, locals, setHeaders }) => {
    const parsed = parseAuthorizeRequest(url.searchParams)
    if (!parsed.ok) {
        throw error(400, parsed.error)
    }
    if (!locals.user || !locals.session) {
        throw redirect(302, `/login?redirect_to=${encodeURIComponent(url.pathname + url.search)}`)
    }
    if (!(await canAllowDevice(locals))) {
        throw error(403, SECOND_STEP_NEEDED)
    }

    setHeaders({ 'X-Frame-Options': 'DENY', 'Content-Security-Policy': "frame-ancestors 'none'" })
    return { request: parsed.request, email: locals.user.email }
}

async function readRequest(request: Request) {
    const form = await request.formData()
    const parsed = parseAuthorizeRequest({
        get: (name) => {
            const value = form.get(name)
            return typeof value === 'string' ? value : null
        },
    })
    if (!parsed.ok) {
        throw error(400, parsed.error)
    }
    return parsed.request
}

export const actions: Actions = {
    allow: async ({ request, locals }) => {
        const authorizeRequest = await readRequest(request)
        if (!locals.user || !locals.session) {
            throw error(401, 'Sign in to connect the desktop app.')
        }
        if (!(await canAllowDevice(locals))) {
            throw error(403, SECOND_STEP_NEEDED)
        }
        const code = await createDesktopCode(locals.user.id, authorizeRequest)
        throw redirect(303, authorizeRedirect(authorizeRequest, { code }))
    },
    cancel: async ({ request }) => {
        const authorizeRequest = await readRequest(request)
        throw redirect(303, authorizeRedirect(authorizeRequest, { error: 'access_denied' }))
    },
}

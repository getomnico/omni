import { error, redirect } from '@sveltejs/kit'
import { authorizeRedirect, createDesktopCode, parseAuthorizeRequest } from '$lib/server/desktop'
import type { Actions, PageServerLoad } from './$types'

export const load: PageServerLoad = async ({ url, locals, setHeaders }) => {
    const parsed = parseAuthorizeRequest(url.searchParams)
    if (!parsed.ok) {
        throw error(400, parsed.error)
    }
    if (!locals.user) {
        throw redirect(302, `/login?redirect_to=${encodeURIComponent(url.pathname + url.search)}`)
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
        if (!locals.user) {
            throw error(401, 'Sign in to connect the desktop app.')
        }
        const code = await createDesktopCode(locals.user.id, authorizeRequest)
        throw redirect(303, authorizeRedirect(authorizeRequest, { code }))
    },
    cancel: async ({ request }) => {
        const authorizeRequest = await readRequest(request)
        throw redirect(303, authorizeRedirect(authorizeRequest, { error: 'access_denied' }))
    },
}

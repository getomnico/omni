import { serviceFetch } from '$lib/server/service-secret'
import { json } from '@sveltejs/kit'
import { env } from '$env/dynamic/private'
import type { RequestHandler } from './$types.js'

const ULID = /^[0-9A-HJKMNP-TV-Z]{26}$/

/** Image bytes of the user's own upload, for thumbnails in sent chat messages. */
export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    if (!ULID.test(params.id)) {
        return json({ error: 'Not found' }, { status: 404 })
    }

    const url = new URL(`${env.AI_SERVICE_URL}/uploads/${encodeURIComponent(params.id)}/content`)
    url.searchParams.set('user_id', locals.user.id)

    let resp: Response
    try {
        resp = await serviceFetch(url)
    } catch (err) {
        locals.logger.error('Upload content fetch failed', err as Error, { uploadId: params.id })
        return json({ error: 'Upload service unavailable' }, { status: 503 })
    }
    if (resp.status === 404 || resp.status === 415) {
        return json({ error: 'Not found' }, { status: 404 })
    }
    if (!resp.ok || !resp.body) {
        return json({ error: 'Upstream error' }, { status: 502 })
    }

    const contentType = resp.headers.get('Content-Type')
    if (!contentType?.startsWith('image/')) {
        return json({ error: 'Upstream error' }, { status: 502 })
    }

    return new Response(resp.body, {
        headers: {
            'Content-Type': contentType,
            'Content-Disposition': 'inline',
            'X-Content-Type-Options': 'nosniff',
            // Uploads never change, but they belong to one user.
            'Cache-Control': 'private, max-age=86400, immutable',
        },
    })
}

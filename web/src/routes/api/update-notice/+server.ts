import { json } from '@sveltejs/kit'
import { z } from 'zod'
import type { RequestHandler } from './$types'
import { parseReleaseVersion } from '$lib/server/release-version'
import { dismissUpdateNotice } from '$lib/server/update-notice'

const dismissSchema = z
    .object({ version: z.string().refine((value) => parseReleaseVersion(value) !== null) })
    .strict()

export const DELETE: RequestHandler = async ({ request, locals }) => {
    if (!locals.user) return json({ error: 'Unauthorized' }, { status: 401 })
    if (locals.user.role !== 'admin')
        return json({ error: 'Admin access required' }, { status: 403 })

    const body = dismissSchema.safeParse(await request.json().catch(() => null))
    if (!body.success) return json({ error: 'Invalid version' }, { status: 400 })

    await dismissUpdateNotice(locals.user.id, body.data.version)
    return new Response(null, { status: 204 })
}

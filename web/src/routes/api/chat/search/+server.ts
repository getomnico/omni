import { json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { searchChats } from '$lib/server/chat-search'
import { getConfig } from '$lib/server/config'

export const GET: RequestHandler = async ({ url, locals, fetch }) => {
    const logger = locals.logger.child('chat-search')

    if (!locals.user) {
        return json({ error: 'Unauthorized' }, { status: 401 })
    }

    const query = url.searchParams.get('q')?.trim()
    if (!query) {
        return json({ error: 'Query parameter "q" is required' }, { status: 400 })
    }

    try {
        const results = await searchChats(locals.user.id, query, {
            searcherUrl: getConfig().services.searcherUrl,
            fetch,
        })
        return json(results)
    } catch (error) {
        logger.error('Error searching chats', error)
        return json(
            {
                error: 'Search failed',
                details: error instanceof Error ? error.message : 'Unknown error',
            },
            { status: 500 },
        )
    }
}

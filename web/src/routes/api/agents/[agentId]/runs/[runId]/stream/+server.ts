import { serviceFetch } from '$lib/server/service-secret'
import { error, json } from '@sveltejs/kit'
import type { RequestHandler } from './$types.js'
import { getAgentRun, requireAgentAccess } from '$lib/server/db/agents.js'
import { getConfig } from '$lib/server/config.js'

export const GET: RequestHandler = async ({ params, locals }) => {
    if (!locals.user?.id) {
        return json({ error: 'User not authenticated' }, { status: 401 })
    }

    await requireAgentAccess(params.agentId, locals.user)

    const run = await getAgentRun(params.runId)
    if (!run || run.agentId !== params.agentId) {
        throw error(404, 'Run not found')
    }

    const config = getConfig()
    const response = await serviceFetch(
        `${config.services.aiServiceUrl}/agents/${params.agentId}/runs/${run.id}/stream`,
        {
            headers: { 'x-user-id': locals.user.id },
        },
    )

    if (!response.ok || !response.body) {
        return json({ error: 'Failed to connect to stream' }, { status: 502 })
    }

    return new Response(response.body, {
        status: 200,
        headers: {
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache',
            Connection: 'keep-alive',
        },
    })
}

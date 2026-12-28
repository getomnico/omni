import { beforeEach, describe, expect, it, vi } from 'vitest'

const { getAgentRun, requireAgentAccess } = vi.hoisted(() => ({
    getAgentRun: vi.fn(),
    requireAgentAccess: vi.fn(),
}))

vi.mock('$lib/server/db/agents.js', () => ({ getAgentRun, requireAgentAccess }))
vi.mock('$lib/server/config.js', () => ({
    getConfig: () => ({ services: { aiServiceUrl: 'http://ai' } }),
}))

import { GET } from './+server'

const get = (runId: string) =>
    GET({ params: { agentId: 'agent1', runId }, locals: { user: { id: 'user1' } } } as never)

describe('agent run stream', () => {
    const fetchMock = vi.fn()

    beforeEach(() => {
        vi.stubGlobal('fetch', fetchMock.mockReset().mockResolvedValue(new Response('data')))
        getAgentRun.mockReset()
    })

    it("streams the agent's own run", async () => {
        getAgentRun.mockResolvedValue({ id: 'run1', agentId: 'agent1' })
        expect((await get('run1')).status).toBe(200)
        expect(fetchMock.mock.calls[0][0]).toBe('http://ai/agents/agent1/runs/run1/stream')
    })

    it.each([
        ['an unknown run', '../../../usage/summary?', undefined],
        ["another agent's run", 'run2', { id: 'run2', agentId: 'agent2' }],
    ])('refuses %s without calling the AI service', async (_, runId, run) => {
        getAgentRun.mockResolvedValue(run)
        await expect(get(runId)).rejects.toMatchObject({ status: 404 })
        expect(fetchMock).not.toHaveBeenCalled()
    })
})

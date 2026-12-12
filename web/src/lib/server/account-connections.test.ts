import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
    getOrgWide: vi.fn(),
    getByUserAndSource: vi.fn(),
    getOAuthConfigForSource: vi.fn(),
    isProviderConfigured: vi.fn(),
}))

vi.mock('$lib/server/repositories/sources', () => ({
    sourcesRepository: { getOrgWide: mocks.getOrgWide },
}))
vi.mock('$lib/server/repositories/service-credentials', () => ({
    serviceCredentialsRepository: { getByUserAndSource: mocks.getByUserAndSource },
}))
vi.mock('$lib/server/oauth/connectorOAuth', () => ({
    getOAuthConfigForSource: mocks.getOAuthConfigForSource,
    isProviderConfigured: mocks.isProviderConfigured,
}))

import { loadAccountConnections } from './account-connections'
import type { Logger } from '$lib/server/logger'

const logger = { warn: vi.fn() } as unknown as Logger

function source(id: string, sourceType: string, name: string, isActive = true) {
    return { id, sourceType, name, isActive, integrationType: 'connector', config: {} }
}

function oauth(sourceType: string, write: string[]) {
    return { provider: 'p', scopes: { [sourceType]: { read: ['r'], write } } }
}

describe('loadAccountConnections', () => {
    beforeEach(() => {
        vi.resetAllMocks()
        mocks.isProviderConfigured.mockResolvedValue(true)
    })

    it('lists active org sources whose connector can act as the user', async () => {
        mocks.getOrgWide.mockResolvedValue([
            source('s-jira', 'jira', 'Jira'),
            source('s-web', 'web', 'Docs site'),
            source('s-conf', 'confluence', 'Confluence'),
            source('s-off', 'clickup', 'ClickUp', false),
        ])
        mocks.getOAuthConfigForSource.mockImplementation(async (s: { sourceType: string }) =>
            s.sourceType === 'web' ? null : oauth(s.sourceType, ['write']),
        )
        mocks.getByUserAndSource.mockImplementation(async (sourceId: string) =>
            sourceId === 's-jira' ? { principalEmail: 'me@example.com' } : null,
        )

        expect(await loadAccountConnections('u1', logger)).toEqual([
            {
                sourceId: 's-conf',
                sourceType: 'confluence',
                sourceName: 'Confluence',
                connected: false,
                principalEmail: null,
            },
            {
                sourceId: 's-jira',
                sourceType: 'jira',
                sourceName: 'Jira',
                connected: true,
                principalEmail: 'me@example.com',
            },
        ])
    })

    it('leaves out sources without write scopes or without a configured OAuth app', async () => {
        mocks.getOrgWide.mockResolvedValue([
            source('s-read', 'notion', 'Notion'),
            source('s-unset', 'github', 'GitHub'),
        ])
        mocks.getOAuthConfigForSource.mockImplementation(async (s: { sourceType: string }) =>
            oauth(s.sourceType, s.sourceType === 'notion' ? [] : ['repo']),
        )
        mocks.isProviderConfigured.mockResolvedValue(false)

        expect(await loadAccountConnections('u1', logger)).toEqual([])
    })
})

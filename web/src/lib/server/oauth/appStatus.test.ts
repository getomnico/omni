import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Source } from '../db/schema'
import type * as ConnectorOAuth from './connectorOAuth'
import { getOAuthAppStatus } from './appStatus'

const mocks = vi.hoisted(() => ({ manifest: vi.fn(), stored: vi.fn() }))

vi.mock('./connectorOAuth', async (importOriginal) => {
    const actual = await importOriginal<typeof ConnectorOAuth>()
    return {
        ...actual,
        getOAuthConfigForSource: mocks.manifest,
        loadStoredClientConfig: mocks.stored,
    }
})

const source = { id: 'source-1' } as Source
const manifest = { provider: 'acme', token_endpoint_auth_method: 'client_secret_post' }
const dcr = {
    provider: 'acme',
    registration_endpoint: 'https://acme.test/register',
    token_endpoint_auth_method: 'none',
}

describe('getOAuthAppStatus', () => {
    beforeEach(() => {
        mocks.manifest.mockResolvedValue(manifest)
        mocks.stored.mockResolvedValue({})
    })

    it('is ready when the app is added', async () => {
        mocks.stored.mockResolvedValue({ oauth_client_id: 'id', oauth_client_secret: 's' })
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'ready' })
    })

    it('is ready when the connector registers itself', async () => {
        mocks.manifest.mockResolvedValue(dcr)
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'ready' })
    })

    it('is missing when no app is added', async () => {
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'missing', provider: 'acme' })
    })

    it('is missing when registration still needs a token', async () => {
        mocks.manifest.mockResolvedValue({
            ...dcr,
            registration_requires_initial_access_token: true,
        })
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'missing', provider: 'acme' })
    })

    it('does not report a missing app when the check fails', async () => {
        mocks.manifest.mockResolvedValue(null)
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'check_failed' })
        mocks.manifest.mockResolvedValue(manifest)
        mocks.stored.mockRejectedValue(new Error('database down'))
        expect(await getOAuthAppStatus(source)).toEqual({ state: 'check_failed' })
    })
})

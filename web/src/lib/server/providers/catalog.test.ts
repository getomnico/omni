import { describe, expect, it, vi } from 'vitest'

vi.mock('$env/dynamic/private', () => ({ env: { AI_SERVICE_URL: 'http://ai.test' } }))
vi.mock('$lib/server/db/embedding-providers', () => ({ withDraftProvider: vi.fn() }))

import { toConfiguredProviders } from './catalog'
import type { ProviderSpec } from '$lib/types/provider-catalog'

const spec: ProviderSpec = {
    provider_type: 'openai',
    label: 'OpenAI',
    description: 'Embedding models via the OpenAI API.',
    tier: 'core',
    featured: true,
    maintainer: null,
    docs_url: null,
    setup_notice: null,
    fields: [
        {
            key: 'model',
            label: 'Model',
            type: 'text',
            required: true,
            default: null,
            placeholder: null,
            help: null,
        },
        {
            key: 'apiKey',
            label: 'API Key',
            type: 'secret',
            required: true,
            default: null,
            placeholder: null,
            help: null,
        },
    ],
}

const row = {
    id: 'p1',
    name: 'OpenAI',
    providerType: 'openai',
    isCurrent: true,
    config: { model: 'text-embedding-3-small', apiKey: 'sk-secret', legacy: 'x' },
}

describe('toConfiguredProviders', () => {
    it('never sends secret fields to the browser', () => {
        const [provider] = toConfiguredProviders([row], [spec])
        expect(provider.publicConfig).toEqual({ model: 'text-embedding-3-small' })
        expect(provider.storedSecrets).toEqual(['apiKey'])
        expect(JSON.stringify(provider)).not.toContain('sk-secret')
    })

    it('sends no config at all when the provider type is unknown', () => {
        const [provider] = toConfiguredProviders([row], null)
        expect(provider.publicConfig).toEqual({})
        expect(provider.label).toBe('OpenAI')
        expect(JSON.stringify(provider)).not.toContain('sk-secret')
    })
})

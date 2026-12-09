import { render } from 'svelte/server'
import { describe, expect, it } from 'vitest'
import type { ConfiguredProvider, ProviderSpec } from '$lib/types/provider-catalog'
import ProviderCatalog from './provider-catalog.svelte'

function spec(overrides: Partial<ProviderSpec>): ProviderSpec {
    return {
        provider_type: 'acme',
        label: 'Acme',
        description: 'Search results from the Acme index.',
        tier: 'core',
        featured: false,
        maintainer: null,
        docs_url: null,
        setup_notice: null,
        fields: [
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
        ...overrides,
    }
}

const specs: ProviderSpec[] = [
    spec({ provider_type: 'exa', label: 'Exa', featured: true }),
    spec({ provider_type: 'brave', label: 'Brave Search', featured: true }),
    spec({
        provider_type: 'keenable',
        label: 'Keenable',
        tier: 'community',
        maintainer: { name: 'Keenable', contact: 'https://example.com' },
    }),
]

const actions = { add: '?/add', edit: '?/edit', remove: '?/remove', setCurrent: '?/current' }

describe('ProviderCatalog SSR', () => {
    it('shows featured providers, then a searchable list with community tags', () => {
        const { body } = render(ProviderCatalog, {
            props: { specs, catalogError: null, providers: [], actions, noun: 'search provider' },
        })

        expect(body).toContain('Connect a search provider')
        expect(body).toContain('More providers')
        expect(body).toContain('Search providers')
        expect(body).toContain('Community')
        expect(body.indexOf('Exa')).toBeLessThan(body.indexOf('More providers'))
        expect(body.indexOf('More providers')).toBeLessThan(body.indexOf('Keenable'))
    })

    it('moves connected providers out of the catalog', () => {
        const providers: ConfiguredProvider[] = [
            {
                id: 'p1',
                providerType: 'exa',
                label: 'Exa',
                isCurrent: true,
                publicConfig: {},
                storedSecrets: ['apiKey'],
            },
        ]
        const { body } = render(ProviderCatalog, {
            props: { specs, catalogError: null, providers, actions, noun: 'search provider' },
        })

        expect(body).toContain('Current')
        expect(body).toContain('Add another search provider')
        expect(body.split('>Exa<').length - 1).toBe(1)
    })

    it('explains when the catalog cannot be loaded', () => {
        const { body } = render(ProviderCatalog, {
            props: {
                specs: null,
                catalogError: 'Could not reach the AI service',
                providers: [],
                actions,
                noun: 'search provider',
            },
        })

        expect(body).toContain("We couldn't load the list of providers")
    })
})

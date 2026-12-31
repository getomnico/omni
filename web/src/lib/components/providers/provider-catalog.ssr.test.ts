import { render } from 'svelte/server'
import { describe, expect, it } from 'vitest'
import type { ConfiguredProvider, ProviderSpec } from '$lib/types/provider-catalog'
import ProviderCatalog, { type ProviderGroup } from './provider-catalog.svelte'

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

function group(overrides: Partial<ProviderGroup>): ProviderGroup {
    return {
        id: 'web_search',
        label: 'Web search',
        specs,
        catalogError: null,
        providers: [],
        actions,
        ...overrides,
    }
}

describe('ProviderCatalog SSR', () => {
    it('lists featured providers before the rest, each with a Connect button', () => {
        const { body } = render(ProviderCatalog, {
            props: { groups: [group({})] },
        })

        expect(body).toContain('aria-label="Connect Exa"')
        expect(body).not.toContain('Community')
        expect(body).not.toContain('role="tablist"')
        expect(body.indexOf('Exa')).toBeLessThan(body.indexOf('Keenable'))
    })

    it('moves connected providers out of the available list', () => {
        const providers: ConfiguredProvider[] = [
            {
                id: 'p1',
                providerType: 'exa',
                label: 'Exa',
                isCurrent: true,
                managed: false,
                publicConfig: {},
                storedSecrets: ['apiKey'],
            },
        ]
        const { body } = render(ProviderCatalog, {
            props: { groups: [group({ providers })] },
        })

        expect(body).toContain('Current')
        expect(body).not.toContain('aria-label="Connect Exa"')
    })

    it('shows a managed provider without actions and keeps its type available', () => {
        const providers: ConfiguredProvider[] = [
            {
                id: 'p1',
                providerType: 'exa',
                label: 'Included search',
                isCurrent: true,
                managed: true,
                publicConfig: {},
                storedSecrets: ['apiKey'],
            },
        ]
        const { body } = render(ProviderCatalog, {
            props: { groups: [group({ providers })] },
        })

        expect(body).toContain('Included')
        expect(body).not.toContain('aria-label="Actions for Included search"')
        expect(body).toContain('aria-label="Connect Exa"')
    })

    it('titles each section by group when there is more than one', () => {
        const { body } = render(ProviderCatalog, {
            props: { groups: [group({}), group({ id: 'web_fetch', label: 'Web fetch' })] },
        })

        expect(body).toContain('>Web search<')
        expect(body).toContain('>Web fetch<')
    })

    it('explains when the catalog cannot be loaded', () => {
        const { body } = render(ProviderCatalog, {
            props: {
                groups: [group({ specs: null, catalogError: 'Could not reach the AI service' })],
            },
        })

        expect(body).toContain("Couldn't load web search providers")
    })
})

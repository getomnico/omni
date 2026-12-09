import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import * as searchStore from '$lib/server/db/web-search-providers'
import * as fetchStore from '$lib/server/db/web-fetch-providers'
import { getGlobal, setGlobal } from '$lib/server/db/configuration'
import {
    addProvider,
    editProvider,
    fetchProviderCatalog,
    makeProviderCurrent,
    removeProvider,
    toConfiguredProviders,
} from '$lib/server/providers/catalog'
import { fail } from '@sveltejs/kit'

const WEB_ACCESS_POLICY_KEY = 'web_access_policy'

function parseBlocklist(value: string): string[] {
    return value
        .split('\n')
        .map((line) => line.trim().toLowerCase())
        .filter(Boolean)
}

function validateBlocklist(patterns: string[]): string | null {
    for (const pattern of patterns) {
        if (pattern.includes('*') && !pattern.startsWith('*.')) {
            return `Invalid blocklist pattern "${pattern}". Wildcards are only supported as *.example.com.`
        }
        if (pattern.includes('://')) {
            if (!pattern.startsWith('http://') && !pattern.startsWith('https://')) {
                return `Invalid URL prefix "${pattern}". Only http:// and https:// prefixes are supported.`
            }
        }
    }
    return null
}

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)

    const [searchCatalog, fetchCatalog, searchRows, fetchRows, policy] = await Promise.all([
        fetchProviderCatalog('web_search'),
        fetchProviderCatalog('web_fetch'),
        searchStore.listActiveProviders(),
        fetchStore.listActiveProviders(),
        getGlobal(WEB_ACCESS_POLICY_KEY),
    ])
    const blocklist = Array.isArray(policy?.blocklist) ? (policy.blocklist as string[]) : []

    return {
        search: {
            specs: searchCatalog.specs,
            catalogError: searchCatalog.error,
            providers: toConfiguredProviders(searchRows, searchCatalog.specs),
        },
        fetch: {
            specs: fetchCatalog.specs,
            catalogError: fetchCatalog.error,
            providers: toConfiguredProviders(fetchRows, fetchCatalog.specs),
        },
        blocklist,
    }
}

export const actions: Actions = {
    addSearchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return addProvider('web_search', searchStore, await request.formData(), {
            testConnection: false,
        })
    },

    editSearchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return editProvider('web_search', searchStore, await request.formData(), {
            testConnection: false,
        })
    },

    deleteSearchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return removeProvider(searchStore, await request.formData())
    },

    setCurrentSearchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return makeProviderCurrent(searchStore, await request.formData())
    },

    addFetchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return addProvider('web_fetch', fetchStore, await request.formData(), {
            testConnection: false,
        })
    },

    editFetchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return editProvider('web_fetch', fetchStore, await request.formData(), {
            testConnection: false,
        })
    },

    deleteFetchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return removeProvider(fetchStore, await request.formData())
    },

    setCurrentFetchProvider: async ({ request, locals }) => {
        requireAdmin(locals)
        return makeProviderCurrent(fetchStore, await request.formData())
    },

    savePolicy: async ({ request, locals }) => {
        requireAdmin(locals)
        const formData = await request.formData()
        const blocklist = parseBlocklist((formData.get('blocklist') as string) || '')
        const validation = validateBlocklist(blocklist)
        if (validation) return fail(400, { error: validation })
        await setGlobal(WEB_ACCESS_POLICY_KEY, { blocklist })
        return { success: true, message: 'Web access policy updated' }
    },
}

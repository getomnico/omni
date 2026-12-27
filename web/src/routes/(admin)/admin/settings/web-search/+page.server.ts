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
import { emitSettingsChanged, withProviderEvent } from '$lib/server/extensions/admin-events'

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
    addSearchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_search', 'added', searchStore, form, () =>
            addProvider('web_search', searchStore, form, { testConnection: false }),
        )
    },

    editSearchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_search', 'updated', searchStore, form, () =>
            editProvider('web_search', searchStore, form, { testConnection: false }),
        )
    },

    deleteSearchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_search', 'removed', searchStore, form, () =>
            removeProvider(searchStore, form),
        )
    },

    setCurrentSearchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_search', 'madeCurrent', searchStore, form, () =>
            makeProviderCurrent(searchStore, form),
        )
    },

    addFetchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_fetch', 'added', fetchStore, form, () =>
            addProvider('web_fetch', fetchStore, form, { testConnection: false }),
        )
    },

    editFetchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_fetch', 'updated', fetchStore, form, () =>
            editProvider('web_fetch', fetchStore, form, { testConnection: false }),
        )
    },

    deleteFetchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_fetch', 'removed', fetchStore, form, () =>
            removeProvider(fetchStore, form),
        )
    },

    setCurrentFetchProvider: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'web_fetch', 'madeCurrent', fetchStore, form, () =>
            makeProviderCurrent(fetchStore, form),
        )
    },

    savePolicy: async (event) => {
        const { request, locals } = event
        requireAdmin(locals)
        const formData = await request.formData()
        const blocklist = parseBlocklist((formData.get('blocklist') as string) || '')
        const validation = validateBlocklist(blocklist)
        if (validation) return fail(400, { error: validation })
        const before = await getGlobal(WEB_ACCESS_POLICY_KEY)
        await setGlobal(WEB_ACCESS_POLICY_KEY, { blocklist })
        await emitSettingsChanged(event, {
            area: 'workspace',
            setting: WEB_ACCESS_POLICY_KEY,
            before: { blocklist: before?.blocklist ?? [] },
            after: { blocklist },
        })
        return { success: true, message: 'Web access policy updated' }
    },
}

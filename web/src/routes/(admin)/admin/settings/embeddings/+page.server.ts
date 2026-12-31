import type { PageServerLoad, Actions } from './$types'
import { requireAdmin } from '$lib/server/authHelpers'
import * as store from '$lib/server/db/embedding-providers'
import {
    addProvider,
    editProvider,
    fetchProviderCatalog,
    makeProviderCurrent,
    removeProvider,
    testEmbeddingConnection,
    toConfiguredProviders,
} from '$lib/server/providers/catalog'
import { logger } from '$lib/server/logger'
import { env } from '$env/dynamic/private'
import { withProviderEvent } from '$lib/server/extensions/admin-events'

async function triggerReindex() {
    try {
        await fetch(`${env.INDEXER_URL}/admin/reindex-embeddings`, { method: 'POST' })
    } catch (err) {
        logger.error('Failed to trigger re-indexing', err)
    }
}

export const load: PageServerLoad = async ({ locals }) => {
    requireAdmin(locals)

    const [catalog, rows] = await Promise.all([
        fetchProviderCatalog('embedding'),
        store.listActiveProviders(),
    ])

    return {
        specs: catalog.specs,
        catalogError: catalog.error,
        providers: toConfiguredProviders(rows, catalog.specs),
    }
}

export const actions: Actions = {
    add: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        const result = await withProviderEvent(event, 'embedding', 'added', store, form, () =>
            addProvider('embedding', store, form, testEmbeddingConnection),
        )
        if ('success' in result) {
            const created = await store.getProvider(result.providerId)
            if (created?.isCurrent) await triggerReindex()
        }
        return result
    },

    edit: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'embedding', 'updated', store, form, () =>
            editProvider('embedding', store, form, testEmbeddingConnection),
        )
    },

    delete: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        return withProviderEvent(event, 'embedding', 'removed', store, form, () =>
            removeProvider(store, form),
        )
    },

    setCurrent: async (event) => {
        requireAdmin(event.locals)
        const form = await event.request.formData()
        const result = await withProviderEvent(event, 'embedding', 'madeCurrent', store, form, () =>
            makeProviderCurrent(store, form),
        )
        if ('success' in result) {
            await triggerReindex()
            return { ...result, message: 'Embedding provider switched. Re-indexing started.' }
        }
        return result
    },
}

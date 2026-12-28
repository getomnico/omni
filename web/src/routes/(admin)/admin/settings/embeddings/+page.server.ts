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
    add: async ({ request, locals }) => {
        requireAdmin(locals)
        const result = await addProvider(
            'embedding',
            store,
            await request.formData(),
            testEmbeddingConnection,
        )
        if ('success' in result) {
            const created = await store.getProvider(result.providerId)
            if (created?.isCurrent) await triggerReindex()
        }
        return result
    },

    edit: async ({ request, locals }) => {
        requireAdmin(locals)
        return editProvider('embedding', store, await request.formData(), testEmbeddingConnection)
    },

    delete: async ({ request, locals }) => {
        requireAdmin(locals)
        return removeProvider(store, await request.formData())
    },

    setCurrent: async ({ request, locals }) => {
        requireAdmin(locals)
        const result = await makeProviderCurrent(store, await request.formData())
        if ('success' in result) {
            await triggerReindex()
            return { ...result, message: 'Embedding provider switched. Re-indexing started.' }
        }
        return result
    },
}

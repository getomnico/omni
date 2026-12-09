<script lang="ts">
    import ProviderCatalog from '$lib/components/providers/provider-catalog.svelte'
    import type { PageData } from './$types'

    let { data }: { data: PageData } = $props()
</script>

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <div>
            <h1 class="text-3xl font-bold tracking-tight">Embedding Providers</h1>
            <p class="text-muted-foreground mt-2">
                Configure embedding providers for semantic search. Only one provider can be active
                at a time.
            </p>
        </div>

        <ProviderCatalog
            groups={[
                {
                    id: 'embedding',
                    label: 'Embedding',
                    specs: data.specs,
                    catalogError: data.catalogError,
                    providers: data.providers,
                    actions: {
                        add: '?/add',
                        edit: '?/edit',
                        remove: '?/delete',
                        setCurrent: '?/setCurrent',
                    },
                    setCurrentConfirm: (p) => ({
                        title: 'Switch embedding provider?',
                        description: `Omni will switch to ${p.label} and re-index all documents with the new model. This can take a while if you have a lot of documents. Semantic search moves over to the new model gradually while re-indexing runs.`,
                        actionLabel: 'Switch and re-index',
                    }),
                    removeWarning: (p) =>
                        p.isCurrent
                            ? 'This is the current provider, so semantic search stops working until you set another provider as current.'
                            : null,
                },
            ]} />
    </div>
</div>

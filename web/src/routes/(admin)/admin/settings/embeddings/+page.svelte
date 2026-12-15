<script lang="ts">
    import { InlineAlert, PageContainer, PageHeader, SettingsTabs } from '$lib/components/app'
    import ProviderCatalog from '$lib/components/providers/provider-catalog.svelte'
    import type { PageData } from './$types'

    let { data }: { data: PageData } = $props()

    const providerTabs = [
        { label: 'Models', href: '/admin/settings/llm' },
        { label: 'Embeddings', href: '/admin/settings/embeddings' },
        { label: 'Web search', href: '/admin/settings/web-search' },
    ]
</script>

<svelte:head>
    <title>AI providers - Settings</title>
</svelte:head>

<PageContainer width="wide">
    <PageHeader
        title="AI providers"
        description="Models, embeddings and web search that power Omni.">
        {#snippet tabs()}
            <SettingsTabs tabs={providerTabs} label="AI provider sections" />
        {/snippet}
    </PageHeader>

    <div class="space-y-10">
        {#if data.providers.length === 0 && !data.catalogError}
            <InlineAlert
                tone="info"
                title="No embedding provider connected"
                description="Search uses keywords only until one is connected. Connect a provider below." />
        {/if}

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
                        description: `Omni re-embeds all documents with ${p.label}. This can take a while on large indexes, and semantic search is limited until it finishes.`,
                        actionLabel: 'Switch provider',
                    }),
                    removeWarning: (p) =>
                        p.isCurrent
                            ? 'This is the current provider, so semantic search stops working until you set another provider as current.'
                            : null,
                },
            ]} />
    </div>
</PageContainer>

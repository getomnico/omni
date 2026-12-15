<script lang="ts">
    import { enhance } from '$app/forms'
    import type { SubmitFunction } from '@sveltejs/kit'
    import {
        Field,
        PageContainer,
        PageHeader,
        SaveBar,
        Section,
        SettingsTabs,
    } from '$lib/components/app'
    import { Textarea } from '$lib/components/ui/textarea'
    import { toast } from 'svelte-sonner'
    import ProviderCatalog from '$lib/components/providers/provider-catalog.svelte'
    import type { PageData } from './$types'

    let { data }: { data: PageData } = $props()

    const providerTabs = [
        { label: 'Models', href: '/admin/settings/llm' },
        { label: 'Embeddings', href: '/admin/settings/embeddings' },
        { label: 'Web search', href: '/admin/settings/web-search' },
    ]

    const savedBlocklist = $derived(data.blocklist.join('\n'))
    let blocklistDraft = $state<string | null>(null)
    const blocklist = $derived(blocklistDraft ?? savedBlocklist)
    const dirty = $derived(blocklist !== savedBlocklist)
    let saving = $state(false)
    const placeholder = 'example.com\n*.example.com\nhttps://example.com/private'

    const enhanceWithToast: SubmitFunction = () => {
        saving = true
        return async ({ result, update }) => {
            await update()
            saving = false
            if (result.type === 'success') {
                blocklistDraft = null
                toast.success(String(result.data?.message ?? 'Saved'))
            } else if (result.type === 'failure') {
                toast.error(String(result.data?.error ?? 'Something went wrong'))
            }
        }
    }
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
        <ProviderCatalog
            groups={[
                {
                    id: 'web_search',
                    label: 'Web search',
                    specs: data.search.specs,
                    catalogError: data.search.catalogError,
                    providers: data.search.providers,
                    actions: {
                        add: '?/addSearchProvider',
                        edit: '?/editSearchProvider',
                        remove: '?/deleteSearchProvider',
                        setCurrent: '?/setCurrentSearchProvider',
                    },
                    removeWarning: (p) =>
                        p.isCurrent
                            ? "Omni can't search the web until you set another provider as current."
                            : null,
                },
                {
                    id: 'web_fetch',
                    label: 'Web fetch',
                    specs: data.fetch.specs,
                    catalogError: data.fetch.catalogError,
                    providers: data.fetch.providers,
                    actions: {
                        add: '?/addFetchProvider',
                        edit: '?/editFetchProvider',
                        remove: '?/deleteFetchProvider',
                        setCurrent: '?/setCurrentFetchProvider',
                    },
                    removeWarning: (p) =>
                        p.isCurrent
                            ? "Omni can't read web pages until you set another provider as current."
                            : null,
                },
            ]} />

        <form method="POST" action="?/savePolicy" use:enhance={enhanceWithToast}>
            <Section
                title="URL blocklist"
                description="Block exact domains, wildcard domains like *.example.com, or exact http(s) URL prefixes. One per line.">
                <Field label="Blocklist patterns" id="blocklist">
                    {#snippet children({ describedBy })}
                        <Textarea
                            id="blocklist"
                            name="blocklist"
                            rows={8}
                            class="font-mono"
                            value={blocklist}
                            oninput={(event) => (blocklistDraft = event.currentTarget.value)}
                            {placeholder}
                            aria-describedby={describedBy} />
                    {/snippet}
                </Field>
            </Section>
            <SaveBar {dirty} {saving} onDiscard={() => (blocklistDraft = null)} />
        </form>
    </div>
</PageContainer>

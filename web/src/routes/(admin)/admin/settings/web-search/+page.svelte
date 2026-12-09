<script lang="ts">
    import { enhance } from '$app/forms'
    import type { SubmitFunction } from '@sveltejs/kit'
    import { Button } from '$lib/components/ui/button'
    import { Label } from '$lib/components/ui/label'
    import { Textarea } from '$lib/components/ui/textarea'
    import {
        Card,
        CardContent,
        CardDescription,
        CardHeader,
        CardTitle,
    } from '$lib/components/ui/card'
    import { toast } from 'svelte-sonner'
    import ProviderCatalog from '$lib/components/providers/provider-catalog.svelte'
    import type { PageData } from './$types'

    let { data }: { data: PageData } = $props()

    const enhanceWithToast: SubmitFunction = () => {
        return async ({ result, update }) => {
            await update()
            if (result.type === 'success') {
                toast.success(String(result.data?.message ?? 'Saved'))
            } else if (result.type === 'failure') {
                toast.error(String(result.data?.error ?? 'Something went wrong'))
            }
        }
    }
</script>

<div class="h-full overflow-y-auto p-6 py-8 pb-24">
    <div class="mx-auto max-w-screen-lg space-y-8">
        <div>
            <h1 class="text-3xl font-bold tracking-tight">Web Providers</h1>
            <p class="text-muted-foreground mt-2">
                Configure public web search, page fetch providers, and URL access controls for agent
                tools.
            </p>
        </div>

        <section class="space-y-4">
            <div>
                <h2 class="text-xl font-semibold">Providers</h2>
                <p class="text-muted-foreground text-sm">
                    The agent uses the current search provider to search the public web, and the
                    current fetch provider to read a web page.
                </p>
            </div>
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
                                ? "The agent can't search the web until you set another provider as current."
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
                                ? "The agent can't read web pages until you set another provider as current."
                                : null,
                    },
                ]} />
        </section>

        <section class="space-y-4">
            <div>
                <h2 class="text-xl font-semibold">URL Blocklist</h2>
            </div>
            <Card>
                <CardHeader>
                    <CardTitle>Web access policy</CardTitle>
                    <CardDescription>
                        Block exact domains, wildcard domains like *.example.com, or exact http(s)
                        URL prefixes.
                    </CardDescription>
                </CardHeader>
                <CardContent>
                    <form
                        method="POST"
                        action="?/savePolicy"
                        use:enhance={enhanceWithToast}
                        class="space-y-4">
                        <div class="space-y-1.5">
                            <Label for="blocklist">Blocklist patterns</Label>
                            <Textarea
                                id="blocklist"
                                name="blocklist"
                                rows={8}
                                value={data.blocklist.join('\n')}
                                placeholder={'example.com\n*.example.com\nhttps://example.com/private'} />
                        </div>
                        <Button type="submit" class="cursor-pointer">Save policy</Button>
                    </form>
                </CardContent>
            </Card>
        </section>
    </div>
</div>

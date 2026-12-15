<script lang="ts">
    import { onMount } from 'svelte'
    import { goto } from '$app/navigation'
    import { navigating, page } from '$app/state'
    import { resolve } from '$app/paths'
    import {
        Chip,
        EmptyState,
        InlineAlert,
        List,
        ListRow,
        ListSkeleton,
        PageContainer,
        PageHeader,
        Section,
        SourceLogo,
    } from '$lib/components/app'
    import AIAnswer from '$lib/components/ai-answer.svelte'
    import SearchResultItem from '$lib/components/search-results/search-result-item.svelte'
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import * as Pagination from '$lib/components/ui/pagination/index.js'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { Clock, FileText, Search, SearchX } from '@lucide/svelte'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    const MAX_COUNTED_RESULTS = 10_000

    // Create sources lookup map for efficient access
    let sourcesLookup = $derived(
        data.sources
            ? new Map(
                  data.sources.map((s: { id: string; sourceType: string }) => [s.id, s.sourceType]),
              )
            : new Map(),
    )

    let inputQuery = $state(page.url.searchParams.get('q') ?? '')
    let searchQuery = $derived(page.url.searchParams.get('q') ?? '')
    let recentSearches = $state<string[]>([])

    let selectedSourceTypes = $derived(new Set(data.selectedSourceTypes ?? []))

    onMount(async () => {
        if (searchQuery.trim()) return
        const response = await fetch('/api/search/recent')
        if (response.ok) {
            const body: { searches: string[] } = await response.json()
            recentSearches = body.searches
        }
    })

    const sourceDisplayNames: Record<string, string> = {
        google_drive: 'Google Drive',
        gmail: 'Gmail',
        google_chat: 'Google Chat',
        confluence: 'Confluence',
        jira: 'JIRA',
        slack: 'Slack',
        github: 'GitHub',
        local_files: 'Files',
        web: 'Web',
        notion: 'Notion',
        hubspot: 'HubSpot',
        one_drive: 'OneDrive',
        share_point: 'SharePoint',
        outlook: 'Outlook',
        outlook_calendar: 'Outlook Calendar',
        ms_teams: 'Microsoft Teams',
        fireflies: 'Fireflies',
        imap: 'Email',
        clickup: 'ClickUp',
        linear: 'Linear',
    }

    let sourceFacet = $derived(data.searchResults?.facets?.find((f) => f.name === 'source_type'))
    let facetTotal = $derived(sourceFacet?.values.reduce((sum, v) => sum + (v.count ?? 0), 0) ?? 0)

    function sourceName(value: string): string {
        return sourceDisplayNames[value] ?? value
    }

    function selectSource(value: string | null) {
        const url = new URL(page.url)
        url.searchParams.delete('source_type')
        url.searchParams.delete('page')
        if (value) url.searchParams.set('source_type', value)
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() cannot take a query string
        void goto(`${resolve('/search')}${url.search}`, { keepFocus: true })
    }

    let totalPages = $derived(
        data.searchResults ? Math.ceil(data.searchResults.total_count / data.pageSize) : 1,
    )

    function navigateToPage(newPage: number) {
        const url = new URL(page.url)
        if (newPage <= 1) {
            url.searchParams.delete('page')
        } else {
            url.searchParams.set('page', String(newPage))
        }
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() cannot take a query string
        void goto(`${resolve('/search')}${url.search}`)
    }

    function clearSearch() {
        inputQuery = ''
        void goto(resolve('/search'))
    }

    function runSearch(event: SubmitEvent) {
        event.preventDefault()
        const query = inputQuery.trim()
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() cannot take a query string
        if (query) void goto(`${resolve('/search')}?q=${encodeURIComponent(query)}`)
    }

    let resultCount = $derived(
        data.searchResults
            ? data.searchResults.total_count >= MAX_COUNTED_RESULTS
                ? `${MAX_COUNTED_RESULTS.toLocaleString()}+`
                : data.searchResults.total_count.toLocaleString()
            : '0',
    )
</script>

<svelte:head>
    <title>Search · Omni</title>
</svelte:head>

<PageContainer>
    <PageHeader title="Search" titleHidden />

    <form onsubmit={runSearch} role="search" class="relative">
        <Search
            class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
        <Input
            bind:value={inputQuery}
            aria-label="Search everything"
            placeholder="Search everything"
            class="h-10 w-full pl-9" />
    </form>

    {#if searchQuery.trim() && navigating.to}
        <ListSkeleton class="mt-6" />
    {:else if data.error}
        <InlineAlert
            tone="danger"
            title="Couldn't complete the search"
            description="Search is unavailable right now. Try again in a moment."
            details={data.error}
            class="mt-6">
            {#snippet action()}
                <Button variant="outline" size="sm" onclick={() => window.location.reload()}>
                    Retry
                </Button>
            {/snippet}
        </InlineAlert>
    {:else if data.searchResults}
        {#if sourceFacet && (sourceFacet.values.length > 0 || selectedSourceTypes.size > 0)}
            <div class="mt-3 flex flex-wrap gap-2" role="radiogroup" aria-label="Filter by source">
                <Chip
                    radio
                    selected={selectedSourceTypes.size === 0}
                    count={selectedSourceTypes.size === 0 ? facetTotal : undefined}
                    onclick={() => selectSource(null)}>All</Chip>
                {#each sourceFacet.values as facetValue (facetValue.value)}
                    {@const logo = getSourceIconPath(facetValue.value)}
                    <Chip
                        radio
                        selected={selectedSourceTypes.has(facetValue.value)}
                        count={facetValue.count}
                        onclick={() => selectSource(facetValue.value)}>
                        {#snippet icon()}
                            {#if logo}
                                <SourceLogo src={logo} size={4} />
                            {:else}
                                <FileText class="size-4" />
                            {/if}
                        {/snippet}
                        {sourceName(facetValue.value)}
                    </Chip>
                {/each}
            </div>
        {/if}

        {#if data.searchResults.results.length > 0}
            <p class="text-muted-foreground mt-4 text-xs">
                {resultCount}
                {data.searchResults.total_count === 1 ? 'result' : 'results'} · Showing results you have
                access to
            </p>

            {#if data.aiAnswerEnabled && searchQuery.trim() && data.currentPage === 1}
                <AIAnswer
                    class="mt-4"
                    searchRequest={{
                        query: searchQuery,
                        limit: 20,
                        offset: 0,
                        mode: 'hybrid',
                    }} />
            {/if}

            <ul class="divide-border mt-1 divide-y" aria-label="Search results">
                {#each data.searchResults.results as result (result.document.id)}
                    <SearchResultItem {result} {sourcesLookup} />
                {/each}
            </ul>

            {#if totalPages > 1}
                <div class="mt-8">
                    <Pagination.Root
                        count={data.searchResults.total_count}
                        perPage={data.pageSize}
                        page={data.currentPage}
                        onPageChange={(newPage) => navigateToPage(newPage)}
                        siblingCount={1}>
                        {#snippet children({ pages, currentPage })}
                            <Pagination.Content>
                                <Pagination.Item>
                                    <Pagination.Previous />
                                </Pagination.Item>
                                {#each pages as p (p.key)}
                                    {#if p.type === 'ellipsis'}
                                        <Pagination.Item>
                                            <Pagination.Ellipsis />
                                        </Pagination.Item>
                                    {:else}
                                        <Pagination.Item>
                                            <Pagination.Link
                                                page={p}
                                                isActive={currentPage === p.value} />
                                        </Pagination.Item>
                                    {/if}
                                {/each}
                                <Pagination.Item>
                                    <Pagination.Next />
                                </Pagination.Item>
                            </Pagination.Content>
                        {/snippet}
                    </Pagination.Root>
                </div>
            {/if}
        {:else}
            <EmptyState
                icon={SearchX}
                title={`No results for "${searchQuery.trim()}"`}
                description={selectedSourceTypes.size > 0
                    ? 'Nothing matches with this source filter. Try all sources or different words.'
                    : 'Try different words, or check that your sources have finished syncing.'}>
                {#snippet action()}
                    {#if selectedSourceTypes.size > 0}
                        <Button variant="link" onclick={() => selectSource(null)}>
                            Clear filter
                        </Button>
                    {:else}
                        <Button variant="link" onclick={clearSearch}>Clear search</Button>
                    {/if}
                {/snippet}
            </EmptyState>
        {/if}
    {:else if recentSearches.length > 0}
        <Section title="Recent searches" class="mt-8">
            <List label="Recent searches" class="mt-4">
                {#each recentSearches as query (query)}
                    <ListRow
                        title={query}
                        href={`${resolve('/search')}?q=${encodeURIComponent(query)}`}>
                        {#snippet icon()}
                            <Clock class="text-muted-foreground size-5" />
                        {/snippet}
                    </ListRow>
                {/each}
            </List>
        </Section>
    {/if}
</PageContainer>

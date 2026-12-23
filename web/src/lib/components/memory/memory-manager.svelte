<script lang="ts">
    import { onDestroy, untrack } from 'svelte'
    import { goto, invalidateAll } from '$app/navigation'
    import { resolve } from '$app/paths'
    import { page } from '$app/state'
    import { SvelteURLSearchParams } from 'svelte/reactivity'
    import { toast } from 'svelte-sonner'
    import { Ellipsis, History, Pencil, Search, Trash2 } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Select from '$lib/components/ui/select'
    import { ConfirmDialog, EmptyState, InlineAlert, List, Section } from '$lib/components/app'
    import { PERSONAL_MEMORY_FILTER, type Memory } from '$lib/types/memory'
    import type { MemoryPageData } from '$lib/server/memory'
    import { formatDate } from '$lib/utils/datetime'
    import { responseErrorMessage } from '$lib/utils/response-error'
    import MemoryEditor from './memory-editor.svelte'
    import MemoryHistory from './memory-history.svelte'

    interface Props {
        data: MemoryPageData
        projects: { id: string; name: string }[]
        /** Set on a project's page: only that project's entries, with no filter. */
        projectId?: string | null
        /** The project filter chosen on the settings page. */
        projectFilter?: string | null
        timezone: string | null
    }

    let { data, projects, projectId = null, projectFilter = null, timezone }: Props = $props()

    const ALL_PROJECTS = 'all'

    let editing = $state<{ memory: Memory | null } | null>(null)
    let historyOf = $state<Memory | null>(null)
    let deleteTarget = $state<Memory | 'all' | null>(null)
    let deleteOpen = $state(false)
    let search = $state(untrack(() => data.search ?? ''))
    let searchTimer: ReturnType<typeof setTimeout> | undefined
    onDestroy(() => clearTimeout(searchTimer))

    const projectNames = $derived(new Map(projects.map((p) => [p.id, p.name])))
    const scope = $derived(projectId ?? projectFilter)
    const filtered = $derived(Boolean(data.search) || Boolean(projectFilter))
    const empty = $derived(data.core.length === 0 && data.notes.length === 0)
    const filterLabel = $derived(
        !projectFilter
            ? 'All projects'
            : projectFilter === PERSONAL_MEMORY_FILTER
              ? 'Not in a project'
              : (projectNames.get(projectFilter) ?? 'Unknown project'),
    )
    const deleteAllDescription = $derived.by(() => {
        if (scope === PERSONAL_MEMORY_FILTER) {
            return "Omni forgets everything saved outside projects. This can't be undone."
        }
        if (scope) {
            return "Omni forgets everything saved for this project. This can't be undone."
        }
        return "Omni forgets everything it remembers about you, in every project. This can't be undone."
    })

    // A link from a chat names one entry; open it.
    $effect(() => {
        const entry = data.entry
        if (entry) untrack(() => (editing = { memory: entry }))
    })

    function setParams(changes: Record<string, string | null>) {
        const params = new SvelteURLSearchParams(page.url.searchParams)
        for (const [name, value] of Object.entries(changes)) {
            if (value) params.set(name, value)
            else params.delete(name)
        }
        const query = params.size ? `?${params}` : ''
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- same page, new query
        return goto(`${page.url.pathname}${query}`, {
            keepFocus: true,
            noScroll: true,
            replaceState: true,
        })
    }

    function onSearchInput() {
        clearTimeout(searchTimer)
        searchTimer = setTimeout(() => setParams({ q: search.trim(), notes: null }), 250)
    }

    function clearFilters() {
        search = ''
        void setParams({ q: null, project: null, notes: null })
    }

    async function closeEditor() {
        editing = null
        if (page.url.searchParams.has('entry')) await setParams({ entry: null })
    }

    async function afterSave() {
        // Reloading while the URL still names the entry would cancel that change and reopen it.
        await closeEditor()
        toast.success('Saved')
        await invalidateAll()
    }

    async function confirmDelete() {
        const target = deleteTarget
        if (!target) return
        const url =
            target === 'all'
                ? `/api/memories${scope ? `?project=${encodeURIComponent(scope)}` : ''}`
                : `/api/memories/${target.id}`
        const response = await fetch(url, { method: 'DELETE' })
        if (!response.ok) {
            throw new Error(await responseErrorMessage(response, "Couldn't delete"))
        }
        toast.success(target === 'all' ? 'Memories deleted' : 'Memory deleted')
        await invalidateAll()
    }
</script>

{#snippet rows(label: string, entries: Memory[])}
    <List {label}>
        {#each entries as memory (memory.id)}
            <li class="flex items-start gap-3 px-2 py-3">
                <div class="min-w-0 flex-1">
                    <div class="text-sm font-medium break-words">{memory.subject}</div>
                    <p class="line-clamp-3 text-sm break-words whitespace-pre-wrap">
                        {memory.content}
                    </p>
                    <p class="text-muted-foreground mt-1 text-xs">
                        {memory.source === 'user'
                            ? 'Written by you'
                            : memory.source === 'assistant'
                              ? 'Saved by Omni'
                              : 'Imported'}
                        · {formatDate(memory.updatedAt, timezone)}
                        {#if !projectId && memory.projectId}
                            · {projectNames.get(memory.projectId) ?? 'Project'}
                        {/if}
                        {#if memory.expiresAt}
                            · Expires {formatDate(memory.expiresAt, timezone)}
                        {/if}
                        {#if memory.sourceChatId}
                            ·
                            <a
                                href={resolve(`/chat/${memory.sourceChatId}`)}
                                class="text-link focus-visible:ring-ring rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2">
                                From this chat
                            </a>
                        {/if}
                    </p>
                </div>
                <DropdownMenu.Root>
                    <DropdownMenu.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                variant="ghost"
                                size="icon-sm"
                                class="cursor-pointer"
                                aria-label={`Actions for ${memory.subject}`}>
                                <Ellipsis class="size-4" />
                            </Button>
                        {/snippet}
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Content align="end">
                        <DropdownMenu.Item
                            class="cursor-pointer"
                            onclick={() => (editing = { memory })}>
                            <Pencil class="size-4" /> Edit
                        </DropdownMenu.Item>
                        <DropdownMenu.Item
                            class="cursor-pointer"
                            onclick={() => (historyOf = memory)}>
                            <History class="size-4" /> History
                        </DropdownMenu.Item>
                        <DropdownMenu.Separator />
                        <DropdownMenu.Item
                            variant="destructive"
                            class="cursor-pointer"
                            onclick={() => {
                                deleteTarget = memory
                                deleteOpen = true
                            }}>
                            <Trash2 class="size-4" /> Delete
                        </DropdownMenu.Item>
                    </DropdownMenu.Content>
                </DropdownMenu.Root>
            </li>
        {/each}
    </List>
{/snippet}

<div class="space-y-10">
    {#if data.failed}
        <InlineAlert
            tone="danger"
            title="Couldn't load memory"
            description="Check that the AI service is running.">
            {#snippet action()}
                <Button
                    variant="outline"
                    size="sm"
                    class="cursor-pointer"
                    onclick={() => invalidateAll()}>
                    Retry
                </Button>
            {/snippet}
        </InlineAlert>
    {:else}
        {#if data.entryMissing}
            <InlineAlert
                tone="info"
                title="That memory no longer exists"
                description="It may have been deleted or replaced." />
        {/if}

        {#if empty && !filtered}
            <EmptyState
                title="Nothing remembered yet"
                description="Omni saves what you ask it to remember, and useful facts you mention once a chat goes quiet. You can also add things yourself.">
                {#snippet action()}
                    <Button class="cursor-pointer" onclick={() => (editing = { memory: null })}>
                        Add memory
                    </Button>
                {/snippet}
            </EmptyState>
        {:else}
            <div class="flex flex-wrap items-center gap-2">
                <div class="relative min-w-48 flex-1">
                    <Search
                        class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                    <Input
                        type="search"
                        class="pl-9"
                        aria-label="Search memory"
                        placeholder="Search memory"
                        bind:value={search}
                        oninput={onSearchInput} />
                </div>
                {#if !projectId && projects.length > 0}
                    <Select.Root
                        type="single"
                        value={projectFilter ?? ALL_PROJECTS}
                        onValueChange={(value) =>
                            setParams({
                                project: value === ALL_PROJECTS ? null : value,
                                notes: null,
                            })}>
                        <Select.Trigger class="cursor-pointer" aria-label="Filter by project">
                            {filterLabel}
                        </Select.Trigger>
                        <Select.Content align="end">
                            <Select.Item value={ALL_PROJECTS}>All projects</Select.Item>
                            <Select.Item value={PERSONAL_MEMORY_FILTER}>
                                Not in a project
                            </Select.Item>
                            {#each projects as project (project.id)}
                                <Select.Item value={project.id}>{project.name}</Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                {/if}
                <Button class="cursor-pointer" onclick={() => (editing = { memory: null })}>
                    Add memory
                </Button>
            </div>

            {#if empty}
                <EmptyState
                    size="inline"
                    title={data.search ? `No results for "${data.search}"` : 'Nothing here yet'}>
                    {#snippet action()}
                        <Button
                            variant="outline"
                            size="sm"
                            class="cursor-pointer"
                            onclick={clearFilters}>
                            {data.search ? 'Clear search' : 'Show everything'}
                        </Button>
                    {/snippet}
                </EmptyState>
            {:else}
                <Section title="Always remembered" description="Omni reads these in every chat.">
                    {#if data.core.length === 0}
                        <EmptyState size="inline" title="Nothing here yet" />
                    {:else}
                        {@render rows('Always remembered', data.core)}
                    {/if}
                </Section>

                <Section title="Notes" description="Omni looks these up when it needs them.">
                    {#if data.notes.length === 0}
                        <EmptyState size="inline" title="No notes yet" />
                    {:else}
                        {@render rows('Notes', data.notes)}
                    {/if}
                    {#if data.moreNotes}
                        <Button
                            variant="outline"
                            size="sm"
                            class="mt-4 cursor-pointer"
                            onclick={() => setParams({ notes: String(data.moreNotes) })}>
                            Show more
                        </Button>
                    {/if}
                </Section>

                {#if !data.search}
                    <Button
                        variant="destructive-outline"
                        size="sm"
                        class="cursor-pointer"
                        onclick={() => {
                            deleteTarget = 'all'
                            deleteOpen = true
                        }}>
                        Delete all
                    </Button>
                {/if}
            {/if}
        {/if}
    {/if}
</div>

{#if editing}
    {#key editing}
        <MemoryEditor
            memory={editing.memory}
            {projects}
            fixedProjectId={projectId}
            onClose={closeEditor}
            onSaved={afterSave} />
    {/key}
{/if}

{#if historyOf}
    <MemoryHistory
        memory={historyOf}
        {timezone}
        onClose={() => (historyOf = null)}
        onRestored={() => {
            historyOf = null
            toast.success('Restored')
            void invalidateAll()
        }} />
{/if}

<ConfirmDialog
    bind:open={deleteOpen}
    title={deleteTarget === 'all' ? 'Delete all memories?' : `Delete "${deleteTarget?.subject}"?`}
    description={deleteTarget === 'all'
        ? deleteAllDescription
        : "Omni forgets this. This can't be undone."}
    confirmLabel={deleteTarget === 'all' ? 'Delete all memories' : 'Delete memory'}
    destructive
    errorTitle="Couldn't delete"
    onConfirm={confirmDelete} />

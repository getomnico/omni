<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Switch } from '$lib/components/ui/switch'
    import { Input } from '$lib/components/ui/input'
    import { Chip, Field, SaveBar, Section, SettingRow, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Loader2 } from '@lucide/svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import { page } from '$app/state'
    import type { PageProps } from './$types'
    import type { ClickUpSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const config = (data.source.config as ClickUpSourceConfig) || {}

    let enabled = $state(data.source.isActive)
    let spaceFilters = $state<string[]>(
        config.space_filters && Array.isArray(config.space_filters) ? config.space_filters : [],
    )
    let spaceInput = $state('')

    let isSubmitting = $state(false)
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)
    let includeWritePermissions = $state(false)

    let allSpaces: { id: string; name: string; workspace_name?: string }[] | null = null
    let suggestions = $state<{ id: string; name: string; workspace_name?: string }[]>([])
    let showSuggestions = $state(false)
    let isLoadingSpaces = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    let originalSpaceFilters: string[] = [...spaceFilters]

    const actionAuthLabel = $derived(
        data.actionAuth.access === 'read_write'
            ? 'Authorized with read and write permissions'
            : data.actionAuth.access === 'read_only'
              ? 'Authorized with read-only permissions'
              : 'Not authorized',
    )

    const actionOAuthUrl = $derived.by(() => {
        const flow = includeWritePermissions ? 'user_write' : 'user_read'
        const returnTo = encodeURIComponent(page.url.pathname)
        return `/api/oauth/start?source_id=${data.source.id}&flow=${flow}&return_to=${returnTo}`
    })

    function addSpace() {
        const space = spaceInput.trim()
        if (space && !spaceFilters.includes(space)) {
            spaceFilters = [...spaceFilters, space]
            spaceInput = ''
        }
    }

    function removeSpace(space: string) {
        spaceFilters = spaceFilters.filter((s) => s !== space)
    }

    function selectSuggestion(id: string) {
        if (!spaceFilters.includes(id)) {
            spaceFilters = [...spaceFilters, id]
        }
        spaceInput = ''
        suggestions = []
        showSuggestions = false
    }

    async function fetchSpaces() {
        if (allSpaces !== null) return
        isLoadingSpaces = true
        try {
            const res = await fetch(`/api/sources/${data.source.id}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    action: 'search_spaces',
                    params: {},
                }),
            })
            if (res.ok) {
                const body = await res.json()
                const result = body.result
                allSpaces = Array.isArray(result) ? result : (result?.spaces ?? [])
            }
        } catch {
            // Silently fail - user can still type space IDs manually.
        } finally {
            isLoadingSpaces = false
        }
    }

    function filterSpaces(query: string) {
        if (!allSpaces) return
        const q = query.trim().toLowerCase()
        if (!q) {
            suggestions = []
            showSuggestions = false
            return
        }
        suggestions = allSpaces.filter(
            (s) =>
                (s.id.toLowerCase().includes(q) ||
                    s.name.toLowerCase().includes(q) ||
                    (s.workspace_name ?? '').toLowerCase().includes(q)) &&
                !spaceFilters.includes(s.id),
        )
        showSuggestions = suggestions.length > 0
    }

    onMount(() => {
        beforeUnloadHandler = (e: BeforeUnloadEvent) => {
            if (hasUnsavedChanges && !skipUnsavedCheck) {
                e.preventDefault()
                e.returnValue = ''
            }
        }

        window.addEventListener('beforeunload', beforeUnloadHandler)

        return () => {
            if (beforeUnloadHandler) {
                window.removeEventListener('beforeunload', beforeUnloadHandler)
            }
        }
    })

    beforeNavigate(({ cancel }) => {
        if (hasUnsavedChanges && !skipUnsavedCheck) {
            const shouldLeave = confirm(
                'You have unsaved changes. Are you sure you want to leave this page?',
            )
            if (!shouldLeave) {
                cancel()
            }
        }
    })

    $effect(() => {
        const spacesChanged =
            JSON.stringify([...spaceFilters].sort()) !==
            JSON.stringify([...originalSpaceFilters].sort())

        hasUnsavedChanges = enabled !== originalEnabled || spacesChanged
    })
</script>

<svelte:head>
    <title>Configure ClickUp - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        isSubmitting = true
        return async ({ result, update }) => {
            if (result.type === 'redirect') {
                skipUnsavedCheck = true
                hasUnsavedChanges = false

                if (beforeUnloadHandler) {
                    window.removeEventListener('beforeunload', beforeUnloadHandler)
                    beforeUnloadHandler = null
                }
            }

            await update()
            isSubmitting = false
        }
    }}>
    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
    </Section>

    <Section
        title="Spaces"
        description="Select specific ClickUp spaces to index. Leave empty to index all spaces.">
        <Field label="Space filters" id="space-filter">
            {#snippet children({ describedBy })}
                <div class="relative">
                    <div class="flex gap-2">
                        <Input
                            id="space-filter"
                            bind:value={spaceInput}
                            placeholder="Search spaces or enter space ID..."
                            disabled={!enabled}
                            class="flex-1"
                            aria-describedby={describedBy}
                            oninput={(e) => filterSpaces(e.currentTarget.value)}
                            onfocusout={() => {
                                setTimeout(() => (showSuggestions = false), 200)
                            }}
                            onfocus={() => {
                                fetchSpaces()
                                if (suggestions.length > 0) showSuggestions = true
                            }}
                            onkeydown={(e) => {
                                if (e.key === 'Enter') {
                                    e.preventDefault()
                                    addSpace()
                                }
                                if (e.key === 'Escape') {
                                    showSuggestions = false
                                }
                            }} />
                        <Button
                            type="button"
                            variant="outline"
                            onclick={addSpace}
                            disabled={!enabled || !spaceInput.trim()}>
                            Add
                        </Button>
                    </div>
                    {#if showSuggestions}
                        <div
                            class="border-border bg-popover text-popover-foreground absolute z-10 mt-1 w-full rounded-md border shadow-md">
                            <ul class="max-h-48 overflow-y-auto py-1">
                                {#each suggestions as suggestion}
                                    <li>
                                        <button
                                            type="button"
                                            class="hover:bg-accent w-full px-3 py-2 text-left text-sm"
                                            onmousedown={() => selectSuggestion(suggestion.id)}>
                                            <span class="font-medium">{suggestion.name}</span>
                                            <span class="text-muted-foreground ml-2">
                                                {suggestion.id}
                                            </span>
                                            {#if suggestion.workspace_name}
                                                <span class="text-muted-foreground ml-2">
                                                    {suggestion.workspace_name}
                                                </span>
                                            {/if}
                                        </button>
                                    </li>
                                {/each}
                            </ul>
                        </div>
                    {/if}
                    {#if isLoadingSpaces}
                        <div class="text-muted-foreground absolute top-2.5 right-16 text-xs">
                            <Loader2 class="size-3 animate-spin" />
                        </div>
                    {/if}
                </div>
            {/snippet}
        </Field>

        {#if spaceFilters.length > 0}
            <div class="mt-3 flex flex-wrap gap-2">
                {#each spaceFilters as space}
                    <Chip onRemove={() => removeSpace(space)} removeLabel="Remove {space}">
                        {space}
                    </Chip>
                {/each}
            </div>
        {/if}

        {#each spaceFilters as space}
            <input type="hidden" name="spaceFilters" value={space} />
        {/each}
    </Section>

    <Section
        title="ClickUp AI actions"
        description="Indexing uses the API token configured for this source. AI actions use your own ClickUp OAuth authorization, so actions run as you and only have the permissions you grant.">
        <div class="space-y-4">
            <div class="rounded-md border p-3 text-sm">
                <div class="font-medium">{actionAuthLabel}</div>
                {#if data.actionAuth.principalEmail}
                    <div class="text-muted-foreground mt-1">
                        Authorized account: {data.actionAuth.principalEmail}
                    </div>
                {:else}
                    <div class="text-muted-foreground mt-1">
                        Authorize your ClickUp account to let Omni read ClickUp MCP resources and
                        use ClickUp actions in chat and agents.
                    </div>
                {/if}
            </div>

            <SettingRows>
                <SettingRow
                    label="Include write permissions"
                    description="Leave off for read-only access. Turn on to allow Omni to create or update ClickUp tasks, comments, docs, time entries, and other writable objects as you.">
                    <Switch
                        bind:checked={includeWritePermissions}
                        aria-label="Include write permissions" />
                </SettingRow>
            </SettingRows>

            <Button href={actionOAuthUrl}>
                {data.actionAuth.authorized
                    ? 'Update ClickUp authorization'
                    : 'Authorize my ClickUp account'}
            </Button>
        </div>
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            spaceFilters = [...originalSpaceFilters]
            spaceInput = ''
        }} />
</form>

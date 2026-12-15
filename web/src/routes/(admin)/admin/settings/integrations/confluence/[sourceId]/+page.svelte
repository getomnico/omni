<script lang="ts">
    import { enhance } from '$app/forms'
    import { Button } from '$lib/components/ui/button'
    import { Input } from '$lib/components/ui/input'
    import { Chip, Field, InlineAlert, SaveBar, Section, SettingRows } from '$lib/components/app'
    import SourcePauseRow from '$lib/components/sources/source-pause-row.svelte'
    import { Loader2 } from '@lucide/svelte'
    import { onMount } from 'svelte'
    import { beforeNavigate } from '$app/navigation'
    import type { PageProps } from './$types'
    import type { ConfluenceSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const config = (data.source.config as ConfluenceSourceConfig) || {}

    let enabled = $state(data.source.isActive)
    let spaceFilters = $state<string[]>(
        config.space_filters && Array.isArray(config.space_filters) ? config.space_filters : [],
    )
    let spaceInput = $state('')

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let allSpaces: { key: string; name: string }[] | null = null
    let suggestions = $state<{ key: string; name: string }[]>([])
    let showSuggestions = $state(false)
    let isLoadingSpaces = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    let originalSpaceFilters: string[] = [...spaceFilters]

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

    function selectSuggestion(key: string) {
        if (!spaceFilters.includes(key)) {
            spaceFilters = [...spaceFilters, key]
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
                    params: { type: 'confluence' },
                }),
            })
            if (res.ok) {
                const body = await res.json()
                allSpaces = body.result ?? []
            }
        } catch {
            // Silently fail - user can still type manually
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
                (s.key.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)) &&
                !spaceFilters.includes(s.key),
        )
        showSuggestions = suggestions.length > 0
    }

    function validateForm() {
        formErrors = []
        return true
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
            JSON.stringify(spaceFilters.sort()) !== JSON.stringify(originalSpaceFilters.sort())

        hasUnsavedChanges = enabled !== originalEnabled || spacesChanged
    })
</script>

<svelte:head>
    <title>Configure Confluence - {data.source.name}</title>
</svelte:head>

<form
    method="POST"
    class="space-y-10"
    use:enhance={() => {
        if (!validateForm()) {
            return async () => {}
        }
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
    {#if formErrors.length > 0}
        <InlineAlert
            tone="danger"
            title="Couldn't save the configuration"
            description={formErrors.join(' ')} />
    {/if}

    <Section title="Sync">
        <SettingRows>
            <SourcePauseRow bind:enabled />
        </SettingRows>
    </Section>

    <Section title="Spaces" description="Leave empty to index all spaces.">
        <Field label="Space filters" id="space-filter">
            {#snippet children({ describedBy })}
                <div class="relative">
                    <div class="flex gap-2">
                        <Input
                            id="space-filter"
                            bind:value={spaceInput}
                            placeholder="Search spaces or enter key..."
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
                                            onmousedown={() => selectSuggestion(suggestion.key)}>
                                            <span class="font-medium">{suggestion.key}</span>
                                            <span class="text-muted-foreground ml-2"
                                                >{suggestion.name}</span>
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

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            spaceFilters = [...originalSpaceFilters]
            spaceInput = ''
            formErrors = []
        }} />
</form>

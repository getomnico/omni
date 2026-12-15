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
    import type { JiraSourceConfig } from '$lib/types'

    let { data }: PageProps = $props()

    const config = (data.source.config as JiraSourceConfig) || {}

    let enabled = $state(data.source.isActive)
    let projectFilters = $state<string[]>(
        config.project_filters && Array.isArray(config.project_filters)
            ? config.project_filters
            : [],
    )
    let projectInput = $state('')

    let isSubmitting = $state(false)
    let formErrors = $state<string[]>([])
    let hasUnsavedChanges = $state(false)
    let skipUnsavedCheck = $state(false)

    let allProjects: { key: string; name: string }[] | null = null
    let suggestions = $state<{ key: string; name: string }[]>([])
    let showSuggestions = $state(false)
    let isLoadingProjects = $state(false)

    let beforeUnloadHandler: ((e: BeforeUnloadEvent) => void) | null = null

    let originalEnabled = data.source.isActive
    let originalProjectFilters: string[] = [...projectFilters]

    function addProject() {
        const project = projectInput.trim()
        if (project && !projectFilters.includes(project)) {
            projectFilters = [...projectFilters, project]
            projectInput = ''
        }
    }

    function removeProject(project: string) {
        projectFilters = projectFilters.filter((p) => p !== project)
    }

    function selectSuggestion(key: string) {
        if (!projectFilters.includes(key)) {
            projectFilters = [...projectFilters, key]
        }
        projectInput = ''
        suggestions = []
        showSuggestions = false
    }

    async function fetchProjects() {
        if (allProjects !== null) return
        isLoadingProjects = true
        try {
            const res = await fetch(`/api/sources/${data.source.id}/action`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    action: 'search_spaces',
                    params: { type: 'jira' },
                }),
            })
            if (res.ok) {
                const body = await res.json()
                allProjects = body.result ?? []
            }
        } catch {
            // Silently fail - user can still type manually
        } finally {
            isLoadingProjects = false
        }
    }

    function filterProjects(query: string) {
        if (!allProjects) return
        const q = query.trim().toLowerCase()
        if (!q) {
            suggestions = []
            showSuggestions = false
            return
        }
        suggestions = allProjects.filter(
            (p) =>
                (p.key.toLowerCase().includes(q) || p.name.toLowerCase().includes(q)) &&
                !projectFilters.includes(p.key),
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
        const projectsChanged =
            JSON.stringify(projectFilters.sort()) !== JSON.stringify(originalProjectFilters.sort())

        hasUnsavedChanges = enabled !== originalEnabled || projectsChanged
    })
</script>

<svelte:head>
    <title>Configure Jira - {data.source.name}</title>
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

    <Section title="Projects" description="Leave empty to index all projects.">
        <Field label="Project filters" id="project-filter">
            {#snippet children({ describedBy })}
                <div class="relative">
                    <div class="flex gap-2">
                        <Input
                            id="project-filter"
                            bind:value={projectInput}
                            placeholder="Search projects or enter key..."
                            disabled={!enabled}
                            class="flex-1"
                            aria-describedby={describedBy}
                            oninput={(e) => filterProjects(e.currentTarget.value)}
                            onfocusout={() => {
                                setTimeout(() => (showSuggestions = false), 200)
                            }}
                            onfocus={() => {
                                fetchProjects()
                                if (suggestions.length > 0) showSuggestions = true
                            }}
                            onkeydown={(e) => {
                                if (e.key === 'Enter') {
                                    e.preventDefault()
                                    addProject()
                                }
                                if (e.key === 'Escape') {
                                    showSuggestions = false
                                }
                            }} />
                        <Button
                            type="button"
                            variant="outline"
                            onclick={addProject}
                            disabled={!enabled || !projectInput.trim()}>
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
                    {#if isLoadingProjects}
                        <div class="text-muted-foreground absolute top-2.5 right-16 text-xs">
                            <Loader2 class="size-3 animate-spin" />
                        </div>
                    {/if}
                </div>
            {/snippet}
        </Field>

        {#if projectFilters.length > 0}
            <div class="mt-3 flex flex-wrap gap-2">
                {#each projectFilters as project}
                    <Chip onRemove={() => removeProject(project)} removeLabel="Remove {project}">
                        {project}
                    </Chip>
                {/each}
            </div>
        {/if}

        {#each projectFilters as project}
            <input type="hidden" name="projectFilters" value={project} />
        {/each}
    </Section>

    <SaveBar
        dirty={hasUnsavedChanges}
        saving={isSubmitting}
        onDiscard={() => {
            enabled = originalEnabled
            projectFilters = [...originalProjectFilters]
            projectInput = ''
            formErrors = []
        }} />
</form>

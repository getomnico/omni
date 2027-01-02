<script lang="ts">
    import { resolve } from '$app/paths'
    import { Brain } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import type { ToolMessageContent } from '$lib/types/message'
    import type { MemoryInApproval } from '$lib/utils/memory-approval'
    import { DELETE_MEMORY_TOOL_NAME, holdsSavedText, savedMemory } from '$lib/utils/memory-tool'

    let { message }: { message: ToolMessageContent } = $props()

    const deleting = $derived(message.toolUse.name === DELETE_MEMORY_TOOL_NAME)
    const saved = $derived(savedMemory(message))
    // Undo deletes the entry, so it is only offered while the entry is new and unchanged.
    let entryState = $state<'unknown' | 'unchanged' | 'changed' | 'gone'>('unknown')
    let undoing = $state(false)
    const label = $derived(
        message.status === 'running'
            ? deleting
                ? 'Removing from memory'
                : 'Saving to memory'
            : deleting || entryState === 'gone'
              ? 'Removed from memory'
              : 'Saved to memory',
    )
    const href = $derived.by(() => {
        if (!saved || entryState === 'gone') return null
        const page = saved.project_id
            ? resolve(`/projects/${saved.project_id}/memory`)
            : resolve('/settings/memory')
        return `${page}?entry=${saved.id}`
    })

    const entryUrl = (id: string) => `/api/memories/${encodeURIComponent(id)}`

    async function checkEntry() {
        if (!saved?.created) return
        const response = await fetch(entryUrl(saved.id))
        if (response.status === 404) entryState = 'gone'
        if (!response.ok) return
        const entry: MemoryInApproval = await response.json()
        entryState = holdsSavedText(message, entry) ? 'unchanged' : 'changed'
    }

    // The line appears while the call still runs, so this waits for its result.
    let checked = false
    $effect(() => {
        if (checked || !saved) return
        checked = true
        void checkEntry()
    })

    async function undo() {
        if (!saved) return
        undoing = true
        try {
            const response = await fetch(entryUrl(saved.id), { method: 'DELETE' })
            if (!response.ok && response.status !== 404) throw new Error(response.statusText)
            entryState = 'gone'
        } catch (error) {
            console.error('Failed to undo a memory save:', error)
            toast.error("Couldn't undo. Try again.")
        } finally {
            undoing = false
        }
    }
</script>

<div class="not-prose text-muted-foreground flex h-8 items-center gap-1.5 text-sm">
    <Brain class="size-4" aria-hidden="true" />
    {#if href}
        <!-- eslint-disable svelte/no-navigation-without-resolve -- resolved above, plus a query -->
        <a
            {href}
            class="hover:text-foreground focus-visible:ring-ring rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2">
            {label}
        </a>
        <!-- eslint-enable svelte/no-navigation-without-resolve -->
    {:else}
        <span>{label}</span>
    {/if}
    {#if entryState === 'unchanged'}
        <span aria-hidden="true">·</span>
        <button
            type="button"
            onclick={undo}
            disabled={undoing}
            class="hover:text-foreground focus-visible:ring-ring cursor-pointer rounded-sm underline-offset-4 outline-none hover:underline focus-visible:ring-2 disabled:cursor-default">
            Undo
        </button>
    {/if}
</div>

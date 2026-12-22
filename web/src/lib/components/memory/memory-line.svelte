<script lang="ts">
    import { resolve } from '$app/paths'
    import { Brain } from '@lucide/svelte'
    import type { ToolMessageContent } from '$lib/types/message'
    import { DELETE_MEMORY_TOOL_NAME, savedMemory } from '$lib/utils/memory-tool'

    let { message }: { message: ToolMessageContent } = $props()

    const deleting = $derived(message.toolUse.name === DELETE_MEMORY_TOOL_NAME)
    const label = $derived(
        message.status === 'running'
            ? deleting
                ? 'Removing from memory'
                : 'Saving to memory'
            : deleting
              ? 'Removed from memory'
              : 'Saved to memory',
    )
    const saved = $derived(savedMemory(message))
    const href = $derived.by(() => {
        if (!saved) return null
        const page = saved.project_id
            ? resolve(`/projects/${saved.project_id}/memory`)
            : resolve('/settings/memory')
        return `${page}?entry=${saved.id}`
    })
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
</div>

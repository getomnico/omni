<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    interface Props {
        label: string
        description?: string | Snippet
        /** id of the control, so the label is attached to it. */
        for?: string
        class?: string
        children: Snippet
    }

    let { label, description, for: forId, class: className, children }: Props = $props()
</script>

<div data-slot="setting-row" class={cn('flex items-center justify-between gap-6 py-4', className)}>
    <div class="min-w-0">
        {#if forId}
            <label for={forId} class="block text-sm font-medium">{label}</label>
        {:else}
            <div class="text-sm font-medium">{label}</div>
        {/if}
        {#if description}
            <div class="text-muted-foreground text-sm">
                {#if typeof description === 'string'}
                    {description}
                {:else}
                    {@render description()}
                {/if}
            </div>
        {/if}
    </div>
    <div class="flex shrink-0 items-center gap-2">
        {@render children()}
    </div>
</div>

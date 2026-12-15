<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    interface Props {
        label: string
        /** A size-4 or size-5 logo or icon shown before the label. */
        icon?: Snippet
        description?: string | Snippet
        /** id of the control, so the label is attached to it. */
        for?: string
        class?: string
        children: Snippet
    }

    let { label, icon, description, for: forId, class: className, children }: Props = $props()
</script>

<div
    data-slot="setting-row"
    class={cn('flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-4', className)}>
    <!-- min-w-48 lets a wide control wrap under the label on narrow screens -->
    <div class="min-w-48 flex-1">
        <div class="flex items-center gap-2">
            {#if icon}
                {@render icon()}
            {/if}
            {#if forId}
                <label for={forId} class="block text-sm font-medium">{label}</label>
            {:else}
                <div class="text-sm font-medium">{label}</div>
            {/if}
        </div>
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

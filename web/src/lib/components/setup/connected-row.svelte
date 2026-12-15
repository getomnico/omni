<script lang="ts">
    import { Check } from '@lucide/svelte'
    import type { Component, Snippet } from 'svelte'

    interface Props {
        name: string
        /** One line about its state, e.g. when it last synced. */
        meta: string
        icon: string | null
        fallbackIcon: Component<{ class?: string }>
        invertOnDark?: boolean
        action?: Snippet
    }

    let { name, meta, icon, fallbackIcon: Fallback, invertOnDark = false, action }: Props = $props()
</script>

<div class="flex w-full items-center gap-4 rounded-2xl px-4 py-3.5">
    <span class="bg-card flex size-10.5 shrink-0 items-center justify-center rounded-xl border p-2">
        {#if icon}
            <img
                src={icon}
                alt=""
                class="h-full w-full object-contain {invertOnDark ? 'dark:invert' : ''}" />
        {:else}
            <Fallback class="text-muted-foreground h-full w-full" />
        {/if}
    </span>
    <span class="min-w-0 flex-1">
        <span class="flex items-center gap-2 font-medium">
            <span class="truncate">{name}</span>
            <Check class="text-muted-foreground size-4 shrink-0" aria-label="Connected" />
        </span>
        <span class="text-muted-foreground block truncate text-sm">{meta}</span>
    </span>
    {@render action?.()}
</div>

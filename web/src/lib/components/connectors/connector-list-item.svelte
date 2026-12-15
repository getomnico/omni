<script lang="ts">
    import { Plus } from '@lucide/svelte'
    import type { Component } from 'svelte'

    interface Props {
        name: string
        description?: string
        icon: string | null
        fallbackIcon: Component<{ class?: string }>
        /** For black logos that would disappear on a dark background. */
        invertOnDark?: boolean
        /** Without a handler the row is informational and has no add button. */
        onclick?: () => void
        disabled?: boolean
        title?: string
    }

    let {
        name,
        description,
        icon,
        fallbackIcon: Fallback,
        invertOnDark = false,
        onclick,
        disabled,
        title,
    }: Props = $props()
</script>

{#snippet content()}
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
        <span class="block truncate leading-[22px] font-medium">{name}</span>
        {#if description}
            <span class="text-muted-foreground block truncate text-sm">{description}</span>
        {/if}
    </span>
    {#if onclick}
        <span class="mt-[7px] flex h-7 w-7 shrink-0 items-center justify-center rounded-full">
            <Plus class="h-5 w-5" />
        </span>
    {/if}
{/snippet}

{#if onclick}
    <button
        type="button"
        {onclick}
        {disabled}
        {title}
        class="flex w-full items-start gap-4 rounded-2xl px-4 py-3.5 text-left transition-colors {disabled
            ? 'cursor-not-allowed opacity-45'
            : 'hover:bg-foreground/5 cursor-pointer'}">
        {@render content()}
    </button>
{:else}
    <div class="flex w-full items-start gap-4 rounded-2xl px-4 py-3.5 text-left transition-colors">
        {@render content()}
    </div>
{/if}

<script lang="ts">
    import type { Snippet } from 'svelte'
    import type { HTMLButtonAttributes } from 'svelte/elements'
    import { X } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    interface Props extends HTMLButtonAttributes {
        selected?: boolean
        /** Set inside a filter row with role="radiogroup". */
        radio?: boolean
        count?: number
        icon?: Snippet
        /** Shows a remove button; the chip itself is then not a button. */
        onRemove?: () => void
        removeLabel?: string
        children: Snippet
    }

    let {
        selected = false,
        radio = false,
        count,
        icon,
        onRemove,
        removeLabel = 'Remove',
        class: className,
        children,
        ...rest
    }: Props = $props()

    const chipClasses = $derived(
        cn(
            'border-input inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-sm whitespace-nowrap transition-colors duration-150',
            selected && 'bg-accent border-transparent font-medium',
            className,
        ),
    )
</script>

{#snippet content()}
    {#if icon}
        <span class="flex size-4 shrink-0 items-center justify-center">{@render icon()}</span>
    {/if}
    {@render children()}
    {#if count !== undefined}
        <span
            class={cn(
                'font-normal tabular-nums',
                selected ? 'text-muted-foreground' : 'text-faint-foreground',
            )}>{count}</span>
    {/if}
{/snippet}

{#if onRemove}
    <span data-slot="chip" class={chipClasses}>
        {@render content()}
        <button
            type="button"
            class="text-muted-foreground hover:text-foreground focus-visible:ring-ring -mr-1 inline-flex size-4 cursor-pointer items-center justify-center rounded-sm outline-none focus-visible:ring-2"
            aria-label={removeLabel}
            onclick={onRemove}>
            <X class="size-3" />
        </button>
    </span>
{:else}
    <button
        type="button"
        data-slot="chip"
        role={radio ? 'radio' : undefined}
        aria-checked={radio ? selected : undefined}
        aria-pressed={radio ? undefined : selected}
        class={cn(
            chipClasses,
            'hover:bg-accent focus-visible:ring-ring focus-visible:ring-offset-background cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-offset-2',
        )}
        {...rest}>
        {@render content()}
    </button>
{/if}

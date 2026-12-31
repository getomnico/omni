<script lang="ts">
    import type { Snippet } from 'svelte'
    import { ChevronRight, ExternalLink } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    interface Props {
        title: string
        /** One line of facts joined with " · ". */
        meta?: string | Snippet
        /** When set, the whole row links here and ends with a chevron. */
        href?: string
        /** The link leaves Omni: it opens in a new tab and the row ends with an external-link icon. */
        external?: boolean
        /** When set and there is no href, the whole row is a button. */
        onclick?: () => void
        /** Dims the title, for paused or disabled things. */
        muted?: boolean
        icon?: Snippet
        status?: Snippet
        trailing?: Snippet
        class?: string
    }

    let {
        title,
        meta,
        href,
        external = false,
        onclick,
        muted = false,
        icon,
        status,
        trailing,
        class: className,
    }: Props = $props()
</script>

<!--
    A linked or clickable row stretches its title link or button over the whole row, so trailing
    buttons stay valid HTML (no buttons inside an anchor) and remain clickable
    above the link.
-->
<li
    data-slot="list-row"
    class={cn(
        'relative flex min-h-14 items-center gap-3 px-2 py-3',
        (href || onclick) &&
            'hover:bg-muted/50 has-[[data-row-link]:focus-visible]:ring-ring cursor-pointer transition-colors duration-150 has-[[data-row-link]:focus-visible]:ring-2 has-[[data-row-link]:focus-visible]:ring-inset',
        className,
    )}>
    {#if icon}
        <span class="flex size-5 shrink-0 items-center justify-center">{@render icon()}</span>
    {/if}
    <div class="min-w-0 flex-1">
        <div class="flex min-w-0 items-center gap-2">
            {#if href}
                <!-- eslint-disable svelte/no-navigation-without-resolve -- callers pass resolved hrefs -->
                <a
                    {href}
                    target={external ? '_blank' : undefined}
                    rel={external ? 'noopener noreferrer' : undefined}
                    data-row-link
                    class={cn(
                        'truncate text-sm font-medium outline-none after:absolute after:inset-0',
                        muted && 'text-muted-foreground',
                    )}
                    {title}>{title}</a>
                <!-- eslint-enable svelte/no-navigation-without-resolve -->
            {:else if onclick}
                <button
                    type="button"
                    {onclick}
                    data-row-link
                    class={cn(
                        'cursor-pointer truncate text-left text-sm font-medium outline-none after:absolute after:inset-0',
                        muted && 'text-muted-foreground',
                    )}
                    {title}>{title}</button>
            {:else}
                <span
                    class={cn('truncate text-sm font-medium', muted && 'text-muted-foreground')}
                    {title}>{title}</span>
            {/if}
            {#if status}
                <span class="relative flex shrink-0">{@render status()}</span>
            {/if}
        </div>
        {#if meta}
            <div class="text-muted-foreground truncate text-xs">
                {#if typeof meta === 'string'}
                    {meta}
                {:else}
                    {@render meta()}
                {/if}
            </div>
        {/if}
    </div>
    {#if trailing}
        <div class="relative flex shrink-0 items-center gap-2">
            {@render trailing()}
        </div>
    {/if}
    {#if href && external}
        <ExternalLink class="text-faint-foreground size-4 shrink-0" aria-hidden="true" />
    {:else if href}
        <ChevronRight class="text-faint-foreground size-4 shrink-0" aria-hidden="true" />
    {/if}
</li>

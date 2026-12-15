<script lang="ts">
    import type { HTMLAttributes } from 'svelte/elements'
    import { FileText, Globe } from '@lucide/svelte'
    import { cn } from '$lib/utils'
    import { getIconFromSearchResult } from '$lib/utils/icons'

    interface Props extends HTMLAttributes<HTMLElement> {
        title: string
        sourceName: string
        /** Raw URL string used to infer the source's logo. */
        iconHint?: string | null
        /** Opens in a new tab when set to an http(s) URL; otherwise the chip is a button. */
        href?: string | null
        /** Appends the source name to the title, as in the sources row. */
        showSource?: boolean
        onActivate?: (() => void) | null
    }

    let {
        title,
        sourceName,
        iconHint = null,
        href = null,
        showSource = false,
        onActivate = null,
        class: className,
        onclick,
        ...rest
    }: Props = $props()

    const isNavigable = $derived(
        href !== null && (href.startsWith('http://') || href.startsWith('https://')),
    )
    const iconSrc = $derived(iconHint ? getIconFromSearchResult(iconHint) : null)
    const chipClasses = $derived(
        cn(
            'not-prose bg-muted text-muted-foreground font-normal hover:bg-accent hover:text-foreground focus-visible:ring-ring inline-flex h-5 max-w-60 cursor-pointer items-center gap-1 rounded-sm px-1.5 align-middle text-xs whitespace-nowrap no-underline outline-none transition-colors duration-150 focus-visible:ring-2',
            className,
        ),
    )
</script>

{#snippet content()}
    {#if iconSrc}
        <img src={iconSrc} alt="" class="!m-0 size-3 shrink-0 object-contain" />
    {:else if sourceName === 'Web'}
        <Globe class="size-3 shrink-0" />
    {:else}
        <FileText class="size-3 shrink-0" />
    {/if}
    <span class="truncate">{title}{showSource ? ` · ${sourceName}` : ''}</span>
{/snippet}

{#if isNavigable}
    <a
        {...rest}
        role={undefined}
        {href}
        {title}
        target="_blank"
        rel="noreferrer noopener"
        data-slot="citation-chip"
        class={chipClasses}
        {onclick}>
        {@render content()}
    </a>
{:else}
    <button
        {...rest}
        type="button"
        {title}
        data-slot="citation-chip"
        class={cn(chipClasses, 'cursor-pointer')}
        onclick={(event: MouseEvent) => {
            if (typeof onclick === 'function')
                onclick(event as MouseEvent & { currentTarget: EventTarget & HTMLElement })
            onActivate?.()
        }}>
        {@render content()}
    </button>
{/if}

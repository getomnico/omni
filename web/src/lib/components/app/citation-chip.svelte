<script lang="ts" module>
    /** A chip opens its href only when that is an http(s) URL; otherwise it is plain text. */
    export function isNavigableCitation(href: string | null): boolean {
        return href !== null && (href.startsWith('http://') || href.startsWith('https://'))
    }
</script>

<script lang="ts">
    import type { HTMLAttributes } from 'svelte/elements'
    import { FileText, Globe } from '@lucide/svelte'
    import { cn } from '$lib/utils'
    import SourceLogo from './source-logo.svelte'

    interface Props extends HTMLAttributes<HTMLElement> {
        title: string
        sourceName: string
        iconSrc?: string | null
        /** Opens in a new tab when set to an http(s) URL; otherwise the chip is plain text. */
        href?: string | null
        /** Makes a chip without a link a button, e.g. to preview a stored email. */
        onActivate?: (() => void) | null
    }

    let {
        title,
        sourceName,
        iconSrc = null,
        href = null,
        onActivate = null,
        class: className,
        ...rest
    }: Props = $props()

    const isNavigable = $derived(isNavigableCitation(href))
    const chipClasses = $derived(
        cn(
            'not-prose bg-muted text-muted-foreground font-normal inline-flex h-5 max-w-60 items-center gap-1 rounded-sm px-1.5 align-middle text-xs whitespace-nowrap no-underline outline-none',
            (isNavigable || onActivate) &&
                'hover:bg-accent hover:text-foreground focus-visible:ring-ring cursor-pointer transition-colors duration-150 focus-visible:ring-2',
            className,
        ),
    )
</script>

{#snippet content()}
    {#if iconSrc}
        <SourceLogo src={iconSrc} size={3} class="!m-0" />
    {:else if sourceName === 'Web'}
        <Globe class="size-3 shrink-0" />
    {:else}
        <FileText class="size-3 shrink-0" />
    {/if}
    <span class="truncate">{title}</span>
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
        class={chipClasses}>
        {@render content()}
    </a>
{:else if onActivate}
    <button
        {...rest}
        type="button"
        {title}
        data-slot="citation-chip"
        class={chipClasses}
        onclick={onActivate}>
        {@render content()}
    </button>
{:else}
    <span {...rest} {title} data-slot="citation-chip" class={chipClasses}>
        {@render content()}
    </span>
{/if}

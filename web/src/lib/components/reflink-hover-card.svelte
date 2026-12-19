<script lang="ts">
    import * as HoverCard from '$lib/components/ui/hover-card'
    import { FileText, Globe } from '@lucide/svelte'
    import CitationChip from './app/citation-chip.svelte'
    import SourceLogo from './app/source-logo.svelte'

    type Props = {
        href: string | null
        title: string
        snippet?: string
        iconSrc?: string | null
        /** Connector display name (e.g. "Files", "Web", "Gmail"). */
        sourceName: string
        /** Location label (e.g. "Pages 3–5", "Document excerpt"). */
        locationLabel?: string | null
        /** Click handler for a source without a link, e.g. to preview a stored email. */
        onActivate?: (() => void) | null
    }

    let {
        href,
        title,
        snippet,
        iconSrc = null,
        sourceName,
        locationLabel = null,
        onActivate = null,
    }: Props = $props()

    // Remove markdown annotations, reduce consecutive whitespace to a single space, truncate to 80 chars
    function sanitizeCitedText(text: string) {
        // Remove markdown formatting
        let sanitized = text
            // Remove bold/italic markers
            .replace(/\*\*([^*]+)\*\*/g, '$1') // **bold**
            .replace(/\*([^*]+)\*/g, '$1') // *italic*
            .replace(/__([^_]+)__/g, '$1') // __bold__
            .replace(/_([^_]+)_/g, '$1') // _italic_
            // Remove links [text](url)
            .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
            // Remove inline code
            .replace(/`([^`]+)`/g, '$1')
            // Remove headers
            .replace(/^#+\s+/gm, '')
            // Replace multiple ellipses with single ellipsis
            .replace(/\.{2,}/g, '... ')
            // Reduce consecutive whitespace to single space
            .replace(/\s+/g, ' ')
            // Trim
            .trim()

        // Truncate to 80 chars with ellipsis
        if (sanitized.length > 80) {
            sanitized = sanitized.substring(0, 80) + '...'
        }

        return sanitized
    }
</script>

<HoverCard.Root>
    <HoverCard.Content>
        <div class="flex flex-col gap-1">
            <div class="flex items-center gap-1">
                {#if iconSrc}
                    <SourceLogo src={iconSrc} size={4} class="!m-0" />
                {:else if sourceName === 'Web'}
                    <Globe class="text-muted-foreground h-4 w-4 flex-shrink-0" />
                {:else}
                    <FileText class="text-muted-foreground h-4 w-4 flex-shrink-0" />
                {/if}
                <h4 class="text-muted-foreground text-xs font-semibold">
                    {sourceName}
                </h4>
            </div>
            <h4 class="truncate overflow-hidden text-sm font-semibold">
                {title}
            </h4>
            {#if locationLabel}
                <p class="text-muted-foreground/70 text-xs">
                    {locationLabel}
                </p>
            {/if}
            <div class="text-muted-foreground overflow-hidden text-xs whitespace-break-spaces">
                {sanitizeCitedText(snippet || '')}
            </div>
        </div>
    </HoverCard.Content>
    <HoverCard.Trigger {title}>
        {#snippet child({ props })}
            <CitationChip
                {...props}
                {href}
                {title}
                {sourceName}
                {iconSrc}
                {onActivate}
                class="ml-0.5" />
        {/snippet}
    </HoverCard.Trigger>
</HoverCard.Root>

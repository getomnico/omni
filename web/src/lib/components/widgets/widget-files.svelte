<script lang="ts">
    import { FileText } from '@lucide/svelte'
    import type { FilesElement } from '$lib/widgets/schema'

    type Props = { element: FilesElement }
    let { element }: Props = $props()

    function safeUrl(url: string | null | undefined): string | null {
        if (!url) return null
        if (url.startsWith('/') && !url.startsWith('//')) return url
        try {
            const parsed = new URL(url)
            return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? url : null
        } catch {
            return null
        }
    }
</script>

{#snippet card(file: FilesElement['items'][number])}
    <div class="bg-muted flex size-9 shrink-0 items-center justify-center rounded-md">
        <FileText class="text-muted-foreground size-4" />
    </div>
    <div class="min-w-0">
        <div class="truncate text-sm font-medium">{file.title}</div>
        {#if file.source || file.subtitle}
            <div class="text-muted-foreground truncate text-xs">
                {[file.source, file.subtitle].filter(Boolean).join(' · ')}
            </div>
        {/if}
    </div>
{/snippet}

<div class="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-2">
    {#each element.items as file, i (i)}
        {@const href = safeUrl(file.url)}
        {#if href}
            <!-- eslint-disable svelte/no-navigation-without-resolve -- document links point outside the app -->
            <a
                {href}
                target="_blank"
                rel="noopener noreferrer"
                class="bg-background/40 hover:bg-accent flex items-center gap-3 rounded-lg border p-3 no-underline transition-colors">
                {@render card(file)}
            </a>
            <!-- eslint-enable svelte/no-navigation-without-resolve -->
        {:else}
            <div class="bg-background/40 flex items-center gap-3 rounded-lg border p-3">
                {@render card(file)}
            </div>
        {/if}
    {/each}
</div>

<script lang="ts">
    import { ExternalLink, FileText } from '@lucide/svelte'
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

{#snippet row(file: FilesElement['items'][number])}
    <FileText class="text-muted-foreground size-5 shrink-0" />
    <div class="min-w-0 flex-1">
        <div class="truncate text-sm font-medium" title={file.title}>{file.title}</div>
        {#if file.source || file.subtitle}
            <div class="text-muted-foreground truncate text-sm">
                {[file.source, file.subtitle].filter(Boolean).join(' · ')}
            </div>
        {/if}
    </div>
{/snippet}

<ul class="-my-3 flex flex-col divide-y">
    {#each element.items as file, i (i)}
        {@const href = safeUrl(file.url)}
        <li>
            {#if href}
                <!-- eslint-disable svelte/no-navigation-without-resolve -- document links point outside the app -->
                <a
                    {href}
                    target="_blank"
                    rel="noopener noreferrer"
                    class="group/file focus-visible:ring-ring flex items-center gap-3 rounded-md py-3 no-underline outline-none focus-visible:ring-2">
                    {@render row(file)}
                    <ExternalLink
                        class="text-muted-foreground group-hover/file:text-foreground size-4 shrink-0 transition-colors duration-150" />
                </a>
                <!-- eslint-enable svelte/no-navigation-without-resolve -->
            {:else}
                <div class="flex items-center gap-3 py-3">{@render row(file)}</div>
            {/if}
        </li>
    {/each}
</ul>

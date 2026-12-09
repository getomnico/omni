<script lang="ts">
    import { Server } from '@lucide/svelte'
    import exaIcon from '$lib/images/icons/exa.png'
    import serperIcon from '$lib/images/icons/serper.png'
    import braveIcon from '$lib/images/icons/brave.png'
    import firecrawlIcon from '$lib/images/icons/firecrawl.png'
    import openaiIcon from '$lib/images/icons/openai.svg'
    import awsIcon from '$lib/images/icons/aws.svg'
    import jinaIcon from '$lib/images/icons/jina.svg'
    import cohereIcon from '$lib/images/icons/cohere.svg'

    let { providerType, label }: { providerType: string; label: string } = $props()

    // Logos are only bundled for core providers. Every other provider gets a
    // lettered tile, so adding one never needs a frontend change.
    const icons: Record<string, string> = {
        exa: exaIcon,
        serper: serperIcon,
        brave: braveIcon,
        firecrawl: firecrawlIcon,
        openai: openaiIcon,
        bedrock: awsIcon,
        jina: jinaIcon,
        cohere: cohereIcon,
    }

    let icon = $derived(icons[providerType] ?? null)
</script>

<div
    class="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-slate-200/70 bg-white/95 shadow-sm">
    {#if icon}
        <img src={icon} alt={label} class="h-7 w-7 object-contain" />
    {:else if providerType === 'local'}
        <Server class="h-6 w-6 text-slate-700" />
    {:else}
        <span class="text-lg font-semibold text-slate-600" aria-hidden="true">
            {label.charAt(0).toUpperCase()}
        </span>
    {/if}
</div>

<script lang="ts">
    import { cn } from '$lib/utils'
    import type { MetricsElement } from '$lib/widgets/schema'

    type Props = { element: MetricsElement }
    let { element }: Props = $props()

    const SENTIMENT_CLASS = {
        positive: 'text-success-foreground',
        negative: 'text-destructive',
        neutral: 'text-foreground',
    } as const
</script>

<div class="grid grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] gap-3">
    {#each element.items as metric, i (i)}
        <div class="bg-background/40 flex flex-col gap-0.5 rounded-lg border p-3.5">
            <div class="text-muted-foreground text-sm">{metric.label}</div>
            <div class="text-2xl leading-tight font-semibold tabular-nums">{metric.value}</div>
            {#if metric.delta || metric.caption}
                <div class="text-muted-foreground text-sm">
                    {#if metric.delta}
                        <span
                            class={cn(
                                'font-medium tabular-nums',
                                SENTIMENT_CLASS[metric.sentiment ?? 'neutral'],
                            )}>{metric.delta}</span>
                    {/if}
                    {#if metric.caption}<span>{metric.caption}</span>{/if}
                </div>
            {/if}
        </div>
    {/each}
</div>

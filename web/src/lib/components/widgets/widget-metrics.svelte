<script lang="ts">
    import { cn } from '$lib/utils'
    import { metricsLayout } from '$lib/widgets/layout'
    import type { MetricsElement } from '$lib/widgets/schema'

    type Props = { element: MetricsElement }
    let { element }: Props = $props()

    const SENTIMENT_CLASS = {
        positive: 'text-success-foreground',
        negative: 'text-danger-foreground',
        neutral: 'text-foreground',
    } as const

    let layout = $derived(metricsLayout(element.items))
</script>

<!-- Label, value and note each share a row track, so the values line up when labels wrap. -->
<div class={cn('grid gap-x-6 gap-y-6', layout.columns)}>
    {#each element.items as metric, i (i)}
        <div class={cn('row-span-3 grid min-w-0 grid-rows-subgrid gap-y-1', layout.item)}>
            <div class="text-muted-foreground self-end text-sm">{metric.label}</div>
            <div class={cn('font-semibold tracking-tight tabular-nums', layout.value)}>
                {metric.value}
            </div>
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
        </div>
    {/each}
</div>

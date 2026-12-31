<script lang="ts">
    import { AreaChart, BarChart, LineChart, PieChart } from 'layerchart'
    import { scalePoint } from 'd3-scale'
    import * as Chart from '$lib/components/ui/chart'
    import type { ChartElement } from '$lib/widgets/schema'
    import { categoryAxis } from '$lib/widgets/layout'

    type Props = { element: ChartElement }
    let { element }: Props = $props()

    const PALETTE = [
        'var(--chart-1)',
        'var(--chart-2)',
        'var(--chart-3)',
        'var(--chart-4)',
        'var(--chart-5)',
    ]
    const compact = new Intl.NumberFormat(undefined, {
        notation: 'compact',
        maximumFractionDigits: 1,
    })

    let series = $derived(
        element.series.map((s, i) => ({
            key: s.key,
            label: s.label ?? s.key,
            color: PALETTE[i % PALETTE.length],
        })),
    )
    let config = $derived(
        Object.fromEntries(series.map((s) => [s.key, { label: s.label, color: s.color }])),
    )
    let pieConfig = $derived(
        Object.fromEntries(
            element.data.map((row, i) => [
                String(row[element.x_key]),
                { label: String(row[element.x_key]), color: PALETTE[i % PALETTE.length] },
            ]),
        ),
    )
    let barLayout = $derived<'stack' | 'group'>(element.stacked ? 'stack' : 'group')
    let areaLayout = $derived<'stack' | 'overlap'>(element.stacked ? 'stack' : 'overlap')
    let showLegend = $derived(series.length > 1)

    function formatValue(value: unknown): string {
        if (typeof value !== 'number') return String(value)
        return `${element.value_prefix ?? ''}${value.toLocaleString()}${element.value_suffix ?? ''}`
    }

    function formatAxis(value: unknown): string {
        if (typeof value !== 'number') return String(value)
        // A suffix often already names a scale ("M", "k"), and compact notation would add a
        // second one, as in "1.5KM".
        const digits = element.value_suffix ? value.toLocaleString() : compact.format(value)
        return `${element.value_prefix ?? ''}${digits}${element.value_suffix ?? ''}`
    }

    // layerchart leaves 20px for the y axis labels, so longer ones spill out of the card. Size
    // the gutter from the widest label the data can produce, at ~7px per character.
    let yAxisWidth = $derived.by(() => {
        const values = element.data.flatMap((row) =>
            series.map((s) => row[s.key]).filter((v): v is number => typeof v === 'number'),
        )
        return (Math.max(0, ...values.map((v) => formatAxis(v).length)) + 1) * 7 + 8
    })

    const PADDING_RIGHT = 8
    const LABEL_LINE_HEIGHT = 12
    let width = $state(0)
    let categories = $derived(
        categoryAxis(
            element.data.map((row) => String(row[element.x_key])),
            width - yAxisWidth - PADDING_RIGHT,
        ),
    )
    let chartPadding = $derived({
        top: 8,
        right: PADDING_RIGHT,
        bottom: (showLegend ? 56 : 24) + (categories.lines - 1) * LABEL_LINE_HEIGHT,
        left: yAxisWidth,
    })

    function formatCategory(value: unknown): string {
        const label = String(value)
        const { maxLength } = categories
        if (maxLength === null || label.length <= maxLength) return label
        return `${label.slice(0, maxLength - 1).trimEnd()}…`
    }

    let axisProps = $derived({
        yAxis: { format: formatAxis },
        xAxis: {
            format: formatCategory,
            ticks: element.data
                .map((row) => row[element.x_key])
                .filter((value) => categories.ticks.includes(String(value))),
            // With a width, layerchart shortens a label to one line unless told not to.
            tickLabelProps:
                categories.wrapWidth === null
                    ? undefined
                    : { width: categories.wrapWidth, truncate: false },
        },
    })
</script>

{#snippet tooltipRow({
    value,
    name,
    item,
}: {
    value: unknown
    name: string
    item: { color?: string }
})}
    <div class="flex w-full items-center gap-2">
        <span class="size-2.5 shrink-0 rounded-xs" style:background={item.color}></span>
        <span class="text-muted-foreground flex-1">{name}</span>
        <span class="text-foreground font-mono font-medium tabular-nums">{formatValue(value)}</span>
    </div>
{/snippet}

<figure class="m-0 flex flex-col gap-4" bind:clientWidth={width}>
    {#if element.title}
        <figcaption class="text-base font-semibold">{element.title}</figcaption>
    {/if}
    {#if element.kind === 'pie'}
        <Chart.Container config={pieConfig} class="mx-auto aspect-square h-64">
            <PieChart
                data={element.data}
                key={element.x_key}
                label={element.x_key}
                value={series[0].key}
                c={element.x_key}
                cRange={element.data.map((_, i) => PALETTE[i % PALETTE.length])}
                innerRadius={0.6}
                padding={8}>
                {#snippet tooltip()}
                    <Chart.Tooltip hideLabel formatter={tooltipRow} />
                {/snippet}
            </PieChart>
        </Chart.Container>
        <ul class="text-muted-foreground flex flex-wrap justify-center gap-x-4 gap-y-1 text-sm">
            {#each element.data as row, i (i)}
                <li class="flex items-center gap-1.5">
                    <span
                        class="size-2.5 shrink-0 rounded-xs"
                        style:background={PALETTE[i % PALETTE.length]}></span>
                    <span>{row[element.x_key]}</span>
                </li>
            {/each}
        </ul>
    {:else}
        <Chart.Container {config} class="aspect-auto h-64 w-full">
            {#if element.kind === 'bar'}
                <BarChart
                    data={element.data}
                    padding={chartPadding}
                    x={element.x_key}
                    {series}
                    seriesLayout={barLayout}
                    legend={showLegend}
                    props={{
                        ...axisProps,
                        bars: {
                            stroke: 'none',
                            radius: 4,
                            rounded: element.stacked ? 'edge' : 'top',
                        },
                    }}>
                    {#snippet tooltip()}
                        <Chart.Tooltip formatter={tooltipRow} />
                    {/snippet}
                </BarChart>
            {:else if element.kind === 'line'}
                <LineChart
                    data={element.data}
                    padding={chartPadding}
                    x={element.x_key}
                    xScale={scalePoint().padding(0.3)}
                    yBaseline={null}
                    yNice
                    {series}
                    legend={showLegend}
                    props={axisProps}>
                    {#snippet tooltip()}
                        <Chart.Tooltip formatter={tooltipRow} />
                    {/snippet}
                </LineChart>
            {:else}
                <AreaChart
                    data={element.data}
                    padding={chartPadding}
                    x={element.x_key}
                    xScale={scalePoint().padding(0.3)}
                    {series}
                    seriesLayout={areaLayout}
                    legend={showLegend}
                    props={{ ...axisProps, area: { fillOpacity: 0.3 } }}>
                    {#snippet tooltip()}
                        <Chart.Tooltip formatter={tooltipRow} />
                    {/snippet}
                </AreaChart>
            {/if}
        </Chart.Container>
    {/if}
</figure>

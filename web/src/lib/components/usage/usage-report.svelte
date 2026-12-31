<script lang="ts">
    import { goto } from '$app/navigation'
    import { resolve } from '$app/paths'
    import * as ToggleGroup from '$lib/components/ui/toggle-group'
    import {
        DataTable,
        EmptyState,
        Section,
        StatTile,
        type DataTableColumn,
    } from '$lib/components/app'
    import { formatProviderName } from '$lib/utils/providers.js'
    import { USAGE_RANGES, totalTokens, type UsageSummary, type UsageTotals } from '$lib/usage'

    interface Props {
        summary: UsageSummary
        days: number
    }

    let { summary, days }: Props = $props()

    const full = new Intl.NumberFormat()
    const compact = new Intl.NumberFormat(undefined, {
        notation: 'compact',
        maximumFractionDigits: 1,
    })
    const percent = new Intl.NumberFormat(undefined, {
        style: 'percent',
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
    })
    const longDate = new Intl.DateTimeFormat(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        timeZone: 'UTC',
    })
    const shortDate = new Intl.DateTimeFormat(undefined, {
        month: 'short',
        day: 'numeric',
        timeZone: 'UTC',
    })

    // Days are plain dates in the AI service's time zone; reading them as UTC
    // keeps the browser's zone from moving them by a day.
    function day(iso: string): Date {
        return new Date(`${iso}T00:00:00Z`)
    }

    function hitRate(usage: UsageTotals): string {
        return usage.cache_hit_rate === null ? '–' : percent.format(usage.cache_hit_rate)
    }

    let rangeValue = $derived(String(days))

    function selectRange(value: string) {
        if (!value) {
            rangeValue = String(days)
            return
        }
        // eslint-disable-next-line svelte/no-navigation-without-resolve -- resolved base plus a query string
        void goto(`${resolve('/settings/usage')}?days=${value}`)
    }

    const total = $derived(totalTokens(summary.totals))
    const peak = $derived(Math.max(...summary.daily.map((d) => totalTokens(d.usage)), 0))

    function barHeight(tokens: number): number {
        return tokens === 0 ? 0 : Math.max((tokens / peak) * 100, 1)
    }

    const peakDay = $derived(
        summary.daily.reduce((best, d) =>
            totalTokens(d.usage) > totalTokens(best.usage) ? d : best,
        ).day,
    )

    const axisTicks = $derived([1, 0.75, 0.5, 0.25, 0].map((fraction) => peak * fraction))

    const modelColumns: DataTableColumn[] = [
        { key: 'model', label: 'Model' },
        { key: 'calls', label: 'Calls', align: 'right' },
        { key: 'input', label: 'Input', align: 'right' },
        { key: 'output', label: 'Output', align: 'right' },
        { key: 'cacheReads', label: 'Cache reads', align: 'right' },
        { key: 'cacheWrites', label: 'Cache writes', align: 'right' },
        { key: 'hitRate', label: 'Cache hit rate', align: 'right' },
    ]

    type ModelRow = (typeof modelRows)[number]

    function modelCell(row: ModelRow, key: string): string {
        switch (key) {
            case 'calls':
                return full.format(row.usage.request_count)
            case 'input':
                return full.format(row.usage.input_tokens)
            case 'output':
                return full.format(row.usage.output_tokens)
            case 'cacheReads':
                return full.format(row.usage.cache_read_tokens)
            case 'cacheWrites':
                return full.format(row.usage.cache_creation_tokens)
            case 'hitRate':
                return hitRate(row.usage)
            default:
                throw new Error(`Unknown usage column: ${key}`)
        }
    }

    const stats = $derived([
        { label: 'Input', value: summary.totals.input_tokens },
        { label: 'Output', value: summary.totals.output_tokens },
        { label: 'Cache reads', value: summary.totals.cache_read_tokens },
        { label: 'Cache writes', value: summary.totals.cache_creation_tokens },
    ])

    const modelRows = $derived(
        summary.by_model.map((m) => ({
            key: `${m.kind}:${m.provider_type}:${m.model_name}`,
            label: m.model_name ?? 'Unknown model',
            detail: `${formatProviderName(m.provider_type)}${m.kind === 'embedding' ? ' · embeddings' : ''}`,
            usage: m.usage,
        })),
    )
</script>

<div class="space-y-10">
    <section aria-label="Totals">
        <div class="flex flex-wrap items-center justify-between gap-4">
            <p class="text-muted-foreground text-sm">
                {longDate.format(day(summary.start))} to {longDate.format(day(summary.end))}
                <span class="text-faint-foreground">· days in {summary.time_zone}</span>
            </p>
            <ToggleGroup.Root
                type="single"
                value={rangeValue}
                onValueChange={selectRange}
                aria-label="Range"
                class="border-input inline-flex h-8 gap-0.5 rounded-md border p-0.5">
                {#each USAGE_RANGES as range (range)}
                    <ToggleGroup.Item
                        value={String(range)}
                        class="text-muted-foreground hover:text-foreground data-[state=on]:bg-accent data-[state=on]:text-accent-foreground min-h-0 cursor-pointer rounded-sm px-3 text-sm font-medium">
                        {range} days
                    </ToggleGroup.Item>
                {/each}
            </ToggleGroup.Root>
        </div>
        <div class="mt-4 grid gap-4 sm:grid-cols-3">
            <StatTile label="Tokens" value={compact.format(total)} />
            <StatTile label="Model calls" value={full.format(summary.totals.request_count)} />
            <StatTile label="Cache hit rate" value={hitRate(summary.totals)} />
        </div>
    </section>

    <Section title="Tokens per day">
        <div class="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {#each stats as stat (stat.label)}
                <span>
                    {stat.label}
                    <span class="text-foreground font-medium tabular-nums">
                        {full.format(stat.value)}
                    </span>
                </span>
            {/each}
        </div>
        {#if total === 0}
            <EmptyState
                size="inline"
                title="No usage yet"
                description="Tokens show up here after your first chat." />
        {:else}
            <figure
                class="mt-6 flex gap-3"
                aria-label="Tokens per day, peak {compact.format(peak)} tokens">
                <div
                    class="text-faint-foreground flex h-40 flex-col justify-between text-right text-xs tabular-nums"
                    aria-hidden="true">
                    {#each axisTicks as tick (tick)}
                        <span class="leading-none">{compact.format(tick)}</span>
                    {/each}
                </div>
                <div class="min-w-0 flex-1">
                    <div class="relative flex h-40 items-end gap-1">
                        <div
                            class="pointer-events-none absolute inset-0 flex flex-col justify-between"
                            aria-hidden="true">
                            {#each axisTicks as tick (tick)}
                                <div class="border-border border-t"></div>
                            {/each}
                        </div>
                        {#each summary.daily as entry (entry.day)}
                            {@const tokens = totalTokens(entry.usage)}
                            <div
                                class="relative flex h-full flex-1 items-end"
                                title="{longDate.format(day(entry.day))}: {full.format(
                                    tokens,
                                )} tokens, {full.format(entry.usage.request_count)} calls">
                                <div
                                    class="bg-chart-1 w-full rounded-t-sm"
                                    style="height: {barHeight(tokens)}%">
                                </div>
                            </div>
                        {/each}
                    </div>
                    <div
                        class="text-faint-foreground mt-2 flex justify-between text-xs tabular-nums">
                        <span>{shortDate.format(day(summary.start))}</span>
                        <span>
                            Peak {compact.format(peak)}{peakDay
                                ? ` on ${shortDate.format(day(peakDay))}`
                                : ''}
                        </span>
                        <span>{shortDate.format(day(summary.end))}</span>
                    </div>
                </div>
            </figure>
        {/if}
    </Section>

    <Section title="By model">
        <DataTable
            label="Usage by model"
            columns={modelColumns}
            rows={modelRows}
            rowKey={(row) => row.key}>
            {#snippet cell(row, column)}
                {#if column.key === 'model'}
                    <span class="flex items-baseline gap-2">
                        <span class="font-mono text-sm">{row.label}</span>
                        <span class="text-muted-foreground text-sm">{row.detail}</span>
                    </span>
                {:else}
                    {modelCell(row, column.key)}
                {/if}
            {/snippet}
            {#snippet empty()}
                <EmptyState
                    size="inline"
                    title="No model calls in this period"
                    description="Try a longer range." />
            {/snippet}
        </DataTable>
    </Section>
</div>

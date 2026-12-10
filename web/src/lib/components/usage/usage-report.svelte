<script lang="ts">
    import * as Card from '$lib/components/ui/card'
    import { Button } from '$lib/components/ui/button'
    import { formatProviderName } from '$lib/utils/providers.js'
    import { USAGE_RANGES, totalTokens, type UsageSummary, type UsageTotals } from '$lib/usage'

    interface Props {
        summary: UsageSummary
        days: number
        showPurpose: boolean
    }

    let { summary, days, showPurpose }: Props = $props()

    const full = new Intl.NumberFormat()
    const compact = new Intl.NumberFormat(undefined, {
        notation: 'compact',
        maximumFractionDigits: 1,
    })
    const percent = new Intl.NumberFormat(undefined, {
        style: 'percent',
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

    function purposeLabel(purpose: string): string {
        const words = purpose.replaceAll('_', ' ')
        return words.charAt(0).toUpperCase() + words.slice(1)
    }

    const total = $derived(totalTokens(summary.totals))
    const peak = $derived(Math.max(...summary.daily.map((d) => totalTokens(d.usage)), 0))

    const stats = $derived([
        { label: 'Input', value: summary.totals.input_tokens },
        { label: 'Output', value: summary.totals.output_tokens },
        { label: 'Cache reads', value: summary.totals.cache_read_tokens },
        { label: 'Cache writes', value: summary.totals.cache_creation_tokens },
    ])

    const tables = $derived([
        {
            title: 'By model',
            firstColumn: 'Model',
            rows: summary.by_model.map((m) => ({
                key: `${m.kind}:${m.provider_type}:${m.model_name}`,
                label: m.model_name ?? 'Unknown model',
                detail: `${formatProviderName(m.provider_type)}${m.kind === 'embedding' ? ' · embeddings' : ''}`,
                usage: m.usage,
            })),
        },
        ...(showPurpose
            ? [
                  {
                      title: 'By purpose',
                      firstColumn: 'Purpose',
                      rows: summary.by_purpose.map((p) => ({
                          key: p.purpose,
                          label: purposeLabel(p.purpose),
                          detail: null,
                          usage: p.usage,
                      })),
                  },
              ]
            : []),
    ])
</script>

<div class="space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
        <p class="text-muted-foreground text-sm">
            {longDate.format(day(summary.start))} to {longDate.format(day(summary.end))}
            <span class="text-muted-foreground/70">· days in {summary.time_zone}</span>
        </p>
        <div class="flex gap-1">
            {#each USAGE_RANGES as range (range)}
                <Button
                    href="?days={range}"
                    size="sm"
                    variant={range === days ? 'secondary' : 'ghost'}
                    class="cursor-pointer">
                    {range} days
                </Button>
            {/each}
        </div>
    </div>

    <div class="grid gap-4 sm:grid-cols-3">
        <Card.Root>
            <Card.Header>
                <Card.Description>Tokens</Card.Description>
                <Card.Title class="text-3xl tabular-nums" title={full.format(total)}>
                    {compact.format(total)}
                </Card.Title>
            </Card.Header>
        </Card.Root>
        <Card.Root>
            <Card.Header>
                <Card.Description>Model calls</Card.Description>
                <Card.Title class="text-3xl tabular-nums">
                    {full.format(summary.totals.request_count)}
                </Card.Title>
            </Card.Header>
        </Card.Root>
        <Card.Root>
            <Card.Header>
                <Card.Description>Cache hit rate</Card.Description>
                <Card.Title class="text-3xl tabular-nums">{hitRate(summary.totals)}</Card.Title>
            </Card.Header>
        </Card.Root>
    </div>

    <Card.Root>
        <Card.Header>
            <Card.Title>Tokens per day</Card.Title>
            <Card.Description>
                <span class="flex flex-wrap gap-x-4 gap-y-1">
                    {#each stats as stat (stat.label)}
                        <span>
                            {stat.label}
                            <span class="text-foreground tabular-nums">
                                {full.format(stat.value)}
                            </span>
                        </span>
                    {/each}
                </span>
            </Card.Description>
        </Card.Header>
        <Card.Content>
            {#if total === 0}
                <p class="text-muted-foreground py-12 text-center text-sm">
                    No model calls in this period.
                </p>
            {:else}
                <div class="flex h-48 items-end gap-px">
                    {#each summary.daily as entry (entry.day)}
                        {@const tokens = totalTokens(entry.usage)}
                        <div
                            class="group relative flex h-full flex-1 items-end"
                            title="{longDate.format(day(entry.day))}: {full.format(
                                tokens,
                            )} tokens, {full.format(entry.usage.request_count)} calls">
                            <div
                                class="bg-primary/80 group-hover:bg-primary w-full rounded-t-sm"
                                style="height: {tokens === 0
                                    ? 0
                                    : Math.max((tokens / peak) * 100, 1)}%">
                            </div>
                        </div>
                    {/each}
                </div>
                <div class="text-muted-foreground mt-2 flex justify-between text-xs">
                    <span>{shortDate.format(day(summary.start))}</span>
                    <span>Peak {compact.format(peak)} tokens</span>
                    <span>{shortDate.format(day(summary.end))}</span>
                </div>
            {/if}
        </Card.Content>
    </Card.Root>

    {#each tables as table (table.title)}
        <Card.Root>
            <Card.Header>
                <Card.Title>{table.title}</Card.Title>
            </Card.Header>
            <Card.Content class="overflow-x-auto">
                {#if table.rows.length === 0}
                    <p class="text-muted-foreground text-sm">No model calls in this period.</p>
                {:else}
                    <table class="w-full text-sm">
                        <thead>
                            <tr class="text-muted-foreground border-b text-left">
                                <th class="py-2 pr-4 font-medium">{table.firstColumn}</th>
                                <th class="px-3 py-2 text-right font-medium">Calls</th>
                                <th class="px-3 py-2 text-right font-medium">Input</th>
                                <th class="px-3 py-2 text-right font-medium">Output</th>
                                <th class="px-3 py-2 text-right font-medium">Cache reads</th>
                                <th class="px-3 py-2 text-right font-medium">Cache writes</th>
                                <th class="py-2 pl-3 text-right font-medium">Cache hit rate</th>
                            </tr>
                        </thead>
                        <tbody>
                            {#each table.rows as row (row.key)}
                                <tr class="border-b last:border-0">
                                    <td class="py-2 pr-4">
                                        <div class="font-medium">{row.label}</div>
                                        {#if row.detail}
                                            <div class="text-muted-foreground text-xs">
                                                {row.detail}
                                            </div>
                                        {/if}
                                    </td>
                                    <td class="px-3 py-2 text-right tabular-nums">
                                        {full.format(row.usage.request_count)}
                                    </td>
                                    <td class="px-3 py-2 text-right tabular-nums">
                                        {full.format(row.usage.input_tokens)}
                                    </td>
                                    <td class="px-3 py-2 text-right tabular-nums">
                                        {full.format(row.usage.output_tokens)}
                                    </td>
                                    <td class="px-3 py-2 text-right tabular-nums">
                                        {full.format(row.usage.cache_read_tokens)}
                                    </td>
                                    <td class="px-3 py-2 text-right tabular-nums">
                                        {full.format(row.usage.cache_creation_tokens)}
                                    </td>
                                    <td class="py-2 pl-3 text-right tabular-nums">
                                        {hitRate(row.usage)}
                                    </td>
                                </tr>
                            {/each}
                        </tbody>
                    </table>
                {/if}
            </Card.Content>
        </Card.Root>
    {/each}
</div>

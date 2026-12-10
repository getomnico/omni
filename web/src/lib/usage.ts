import { z } from 'zod'

const usageTotalsSchema = z.object({
    request_count: z.number().int(),
    input_tokens: z.number().int(),
    output_tokens: z.number().int(),
    cache_read_tokens: z.number().int(),
    cache_creation_tokens: z.number().int(),
    cache_hit_rate: z.number().nullable(),
})

export const usageSummarySchema = z.object({
    time_zone: z.string(),
    start: z.iso.date(),
    end: z.iso.date(),
    totals: usageTotalsSchema,
    by_model: z.array(
        z.object({
            kind: z.string(),
            model_name: z.string().nullable(),
            provider_type: z.string(),
            usage: usageTotalsSchema,
        }),
    ),
    by_purpose: z.array(z.object({ purpose: z.string(), usage: usageTotalsSchema })),
    daily: z.array(z.object({ day: z.iso.date(), usage: usageTotalsSchema })),
})

export type UsageTotals = z.infer<typeof usageTotalsSchema>
export type UsageSummary = z.infer<typeof usageSummarySchema>

export type UsageScope = 'me' | 'org'

export function totalTokens(usage: UsageTotals): number {
    return (
        usage.input_tokens +
        usage.output_tokens +
        usage.cache_read_tokens +
        usage.cache_creation_tokens
    )
}

export const USAGE_RANGES = [7, 30, 90] as const
const DEFAULT_RANGE = 30

export function rangeFromUrl(url: URL): number {
    const days = Number(url.searchParams.get('days'))
    return USAGE_RANGES.find((range) => range === days) ?? DEFAULT_RANGE
}

export async function loadUsageSummary(
    fetch: typeof globalThis.fetch,
    scope: UsageScope,
    days: number,
): Promise<UsageSummary> {
    const params = new URLSearchParams({ scope, days: String(days) })
    const response = await fetch(`/api/usage/summary?${params}`)
    if (!response.ok) {
        throw new Error(`Usage summary request failed with status ${response.status}`)
    }
    return usageSummarySchema.parse(await response.json())
}

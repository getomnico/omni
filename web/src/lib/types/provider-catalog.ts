import { z } from 'zod'

export const PROVIDER_KINDS = ['web_search', 'web_fetch', 'embedding'] as const
export type ProviderKind = (typeof PROVIDER_KINDS)[number]

export const providerFieldSchema = z.object({
    key: z.string(),
    label: z.string(),
    type: z.enum(['text', 'secret', 'url', 'number']),
    required: z.boolean(),
    default: z.union([z.string(), z.number()]).nullable(),
    placeholder: z.string().nullable(),
    help: z.string().nullable(),
})
export type ProviderField = z.infer<typeof providerFieldSchema>

export const providerSpecSchema = z.object({
    provider_type: z.string(),
    label: z.string(),
    description: z.string(),
    tier: z.enum(['core', 'community']),
    featured: z.boolean(),
    maintainer: z.object({ name: z.string(), contact: z.string() }).nullable(),
    docs_url: z.string().nullable(),
    setup_notice: z.string().nullable(),
    fields: z.array(providerFieldSchema),
})
export type ProviderSpec = z.infer<typeof providerSpecSchema>

export const providerCatalogSchema = z.array(providerSpecSchema)

export const configValueSchema = z.union([z.string(), z.number(), z.boolean(), z.null()])
export type ConfigValue = z.infer<typeof configValueSchema>
export type ProviderConfigValues = Record<string, ConfigValue>

export const validateConfigResponseSchema = z.object({
    ok: z.boolean(),
    error: z.string().nullable(),
    config: z.record(z.string(), configValueSchema).nullable(),
})

export const testConnectionResponseSchema = z.object({
    ok: z.boolean(),
    error: z.string().nullable(),
})

/** A saved provider row as sent to the browser: secret fields are removed. */
export interface ConfiguredProvider {
    id: string
    providerType: string
    label: string
    isCurrent: boolean
    /** Set by the deployment; shown without edit or remove. */
    managed: boolean
    publicConfig: ProviderConfigValues
    storedSecrets: string[]
}

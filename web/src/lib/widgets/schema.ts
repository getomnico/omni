// The render_widget element spec. omni-ai validates the same shape in
// services/ai/tools/widget_schema.py; keep the two in step.
import { z } from 'zod'
import type { ToolMessageContent } from '$lib/types/message'
import { parseArtifactResult, type ParsedArtifact } from '$lib/utils/artifacts'

export const RENDER_WIDGET_TOOL_NAME = 'render_widget'

const shortText = z.string().min(1).max(200)
const fieldId = z.string().regex(/^[a-z][a-z0-9_]{0,63}$/)
const cell = z.union([z.string(), z.number(), z.boolean(), z.null()])

const textElement = z.object({ type: z.literal('text'), markdown: z.string().min(1) })

const metric = z.object({
    label: shortText,
    value: z.string().min(1),
    delta: z.string().min(1).nullish(),
    sentiment: z.enum(['positive', 'negative', 'neutral']).nullish(),
    caption: shortText.nullish(),
})
const metricsElement = z.object({ type: z.literal('metrics'), items: z.array(metric).min(1) })

const chartElement = z.object({
    type: z.literal('chart'),
    kind: z.enum(['bar', 'line', 'area', 'pie']),
    title: shortText.nullish(),
    x_key: shortText,
    series: z.array(z.object({ key: shortText, label: shortText.nullish() })).min(1),
    data: z.array(z.record(z.string(), cell)).min(1),
    stacked: z.boolean().default(false),
    value_prefix: z.string().nullish(),
    value_suffix: z.string().nullish(),
})

const tableElement = z.object({
    type: z.literal('table'),
    title: shortText.nullish(),
    columns: z
        .array(
            z.object({
                key: shortText,
                label: shortText,
                align: z.enum(['left', 'right']).nullish(),
            }),
        )
        .min(1),
    rows: z.array(z.record(z.string(), cell)),
    page_size: z.number().int().min(5).max(50).default(10),
})

const progressElement = z.object({
    type: z.literal('progress'),
    label: shortText,
    value: z.number(),
    max: z.number().positive().default(100),
    caption: shortText.nullish(),
})

const filesElement = z.object({
    type: z.literal('files'),
    items: z
        .array(
            z.object({
                title: shortText,
                url: z.string().min(1).nullish(),
                source: shortText.nullish(),
                subtitle: shortText.nullish(),
            }),
        )
        .min(1),
})

const buttonsElement = z.object({
    type: z.literal('buttons'),
    items: z.array(z.object({ label: z.string().min(1), prompt: z.string().min(1) })).min(1),
})

const sectionChild = z.discriminatedUnion('type', [
    textElement,
    metricsElement,
    chartElement,
    tableElement,
    progressElement,
    filesElement,
    buttonsElement,
])

const sectionElement = z.object({
    type: z.literal('section'),
    title: shortText,
    open: z.boolean().default(false),
    elements: z.array(sectionChild).min(1),
})

const option = z.object({ value: z.string().min(1), label: shortText })
const fieldBase = {
    id: fieldId,
    label: shortText,
    description: z.string().min(1).nullish(),
    required: z.boolean().default(false),
}
const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

const formField = z.discriminatedUnion('type', [
    z.object({
        ...fieldBase,
        type: z.literal('text'),
        placeholder: shortText.nullish(),
        default: z.string().nullish(),
        multiline: z.boolean().default(false),
    }),
    z.object({
        ...fieldBase,
        type: z.literal('select'),
        options: z.array(option).min(1),
        default: z.string().nullish(),
    }),
    z.object({
        ...fieldBase,
        type: z.literal('radio'),
        options: z.array(option).min(2),
        default: z.string().nullish(),
    }),
    z.object({
        ...fieldBase,
        type: z.literal('segmented'),
        options: z.array(option).min(2),
        default: z.string().nullish(),
    }),
    z.object({
        ...fieldBase,
        type: z.literal('checkboxes'),
        options: z.array(option).min(1),
        default: z.array(z.string()).default([]),
    }),
    z.object({ ...fieldBase, type: z.literal('checkbox'), default: z.boolean().default(false) }),
    z.object({ ...fieldBase, type: z.literal('switch'), default: z.boolean().default(false) }),
    z.object({
        ...fieldBase,
        type: z.literal('slider'),
        min: z.number(),
        max: z.number(),
        step: z.number().positive().default(1),
        default: z.number().nullish(),
        value_suffix: z.string().nullish(),
    }),
    z.object({
        ...fieldBase,
        type: z.literal('date'),
        default: isoDate.nullish(),
        min: isoDate.nullish(),
        max: isoDate.nullish(),
    }),
])

const formElement = z.object({
    type: z.literal('form'),
    id: fieldId,
    title: shortText.nullish(),
    description: z.string().min(1).nullish(),
    fields: z.array(formField).min(1),
    submit_label: z.string().min(1).default('Submit'),
})

const widgetElement = z.discriminatedUnion('type', [
    textElement,
    metricsElement,
    chartElement,
    tableElement,
    progressElement,
    filesElement,
    buttonsElement,
    sectionElement,
    formElement,
])

export const widgetSpecSchema = z.object({
    title: shortText.nullish(),
    elements: z.array(widgetElement).min(1),
})

export type WidgetSpec = z.infer<typeof widgetSpecSchema>
export type WidgetElement = z.infer<typeof widgetElement>
export type SectionChild = z.infer<typeof sectionChild>
export type MetricsElement = z.infer<typeof metricsElement>
export type ChartElement = z.infer<typeof chartElement>
export type TableElement = z.infer<typeof tableElement>
export type FilesElement = z.infer<typeof filesElement>
export type ButtonsElement = z.infer<typeof buttonsElement>
export type ProgressElement = z.infer<typeof progressElement>
export type SectionElement = z.infer<typeof sectionElement>
export type FormElement = z.infer<typeof formElement>
export type FormField = z.infer<typeof formField>
export type FieldOption = z.infer<typeof option>
export type TableCell = z.infer<typeof cell>

export function parseWidgetSpec(input: unknown): WidgetSpec | null {
    const parsed = widgetSpecSchema.safeParse(input)
    return parsed.success ? parsed.data : null
}

export type WidgetResult = { kind: 'elements' } | { kind: 'component'; artifact: ParsedArtifact }

const componentResultSchema = z.object({ kind: z.literal('component'), artifact: z.unknown() })

/** What a finished render_widget call shows; null while running or after a failure. */
export function parseWidgetResult(message: ToolMessageContent): WidgetResult | null {
    if (message.toolUse.name !== RENDER_WIDGET_TOOL_NAME || message.status !== 'completed') {
        return null
    }
    if (!message.toolUse.input?.component_path) return { kind: 'elements' }
    const text = message.actionResult?.text
    if (!text) return null
    let json: unknown
    try {
        json = JSON.parse(text)
    } catch {
        return null
    }
    const result = componentResultSchema.safeParse(json)
    if (!result.success) return null
    const artifact = parseArtifactResult(JSON.stringify(result.data.artifact))
    return artifact ? { kind: 'component', artifact } : null
}

import { z } from 'zod'
import type { ProcessedMessage } from '$lib/types/message'
import {
    parseWidgetSpec,
    RENDER_WIDGET_TOOL_NAME,
    type FormElement,
    type FormField,
} from './schema'

// A submitted form travels to the model as an ordinary user message, so the
// answers stay in the transcript and need no new message type end to end.
const fieldValueSchema = z.union([
    z.string(),
    z.number(),
    z.boolean(),
    z.array(z.string()),
    z.null(),
])
const valuesSchema = z.record(z.string(), fieldValueSchema)

export type FieldValue = z.infer<typeof fieldValueSchema>
export type FormValues = z.infer<typeof valuesSchema>

export type WidgetResponse = {
    widgetId: string
    formId: string
    values: FormValues
}

const RESPONSE_PATTERN =
    /^<widget_response widget_id="([A-Za-z0-9_-]{1,128})" form_id="([a-z][a-z0-9_]{0,63})">\n([\s\S]*)\n<\/widget_response>$/

export function formatWidgetResponse(response: WidgetResponse): string {
    return [
        `<widget_response widget_id="${response.widgetId}" form_id="${response.formId}">`,
        JSON.stringify(response.values),
        '</widget_response>',
    ].join('\n')
}

export function parseWidgetResponse(text: string): WidgetResponse | null {
    const match = RESPONSE_PATTERN.exec(text.trim())
    if (!match) return null
    let json: unknown
    try {
        json = JSON.parse(match[3])
    } catch {
        return null
    }
    const values = valuesSchema.safeParse(json)
    if (!values.success) return null
    return { widgetId: match[1], formId: match[2], values: values.data }
}

export function widgetFormKey(widgetId: string, formId: string): string {
    return `${widgetId}:${formId}`
}

export function collectWidgetForms(messages: ProcessedMessage[]): Map<string, FormElement> {
    const forms = new Map<string, FormElement>()
    for (const message of messages) {
        if (message.role !== 'assistant') continue
        for (const block of message.content) {
            if (block.type !== 'tool' || block.toolUse.name !== RENDER_WIDGET_TOOL_NAME) continue
            const spec = parseWidgetSpec(block.toolUse.input)
            for (const element of spec?.elements ?? []) {
                if (element.type === 'form') {
                    forms.set(widgetFormKey(block.toolUse.id, element.id), element)
                }
            }
        }
    }
    return forms
}

export function collectWidgetResponses(messages: ProcessedMessage[]): Map<string, FormValues> {
    const responses = new Map<string, FormValues>()
    for (const message of messages) {
        if (message.role !== 'user') continue
        for (const block of message.content) {
            if (block.type !== 'text') continue
            const response = parseWidgetResponse(block.text)
            if (response) {
                responses.set(widgetFormKey(response.widgetId, response.formId), response.values)
            }
        }
    }
    return responses
}

export function initialFieldValue(field: FormField): FieldValue {
    switch (field.type) {
        case 'checkboxes':
            return [...field.default]
        case 'checkbox':
        case 'switch':
            return field.default
        case 'slider':
            return field.default ?? field.min
        default:
            return field.default ?? null
    }
}

export function isFieldEmpty(value: FieldValue): boolean {
    if (value === null) return true
    if (typeof value === 'string') return value.trim().length === 0
    if (Array.isArray(value)) return value.length === 0
    return false
}

/** A human-readable form of an answer, using the field's option labels. */
export function displayFieldValue(field: FormField | undefined, value: FieldValue): string {
    if (value === null || (Array.isArray(value) && value.length === 0)) return '—'
    if (typeof value === 'boolean') return value ? 'Yes' : 'No'
    if (field && 'options' in field) {
        const labelOf = (v: string) => field.options.find((o) => o.value === v)?.label ?? v
        if (Array.isArray(value)) return value.map(labelOf).join(', ')
        if (typeof value === 'string') return labelOf(value)
    }
    if (field?.type === 'slider' && typeof value === 'number') {
        return `${value}${field.value_suffix ?? ''}`
    }
    if (field?.type === 'date' && typeof value === 'string') {
        const date = new Date(`${value}T00:00:00`)
        if (!Number.isNaN(date.getTime())) {
            return date.toLocaleDateString(undefined, {
                weekday: 'short',
                month: 'short',
                day: 'numeric',
                year: 'numeric',
            })
        }
    }
    return Array.isArray(value) ? value.join(', ') : String(value)
}

export type AnsweredField = { label: string; values: string[] }

/** What the user filled in, and how many fields they left blank. */
export function summarizeResponse(
    response: WidgetResponse,
    form: FormElement | null,
): { answered: AnsweredField[]; blankCount: number } {
    const entries: { label: string; field?: FormField; value: FieldValue }[] = form
        ? form.fields.map((field) => ({
              label: field.label,
              field,
              value: response.values[field.id] ?? null,
          }))
        : Object.entries(response.values).map(([key, value]) => ({ label: key, value }))
    const answered = entries
        .filter(({ value }) => !isFieldEmpty(value))
        .map(({ label, field, value }) => ({
            label,
            values: Array.isArray(value)
                ? value.map((item) => displayFieldValue(field, [item]))
                : [displayFieldValue(field, value)],
        }))
    return { answered, blankCount: entries.length - answered.length }
}

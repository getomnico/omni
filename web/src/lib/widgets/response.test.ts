import { describe, expect, it } from 'vitest'
import type { ProcessedMessage, ToolMessageContent } from '$lib/types/message'
import {
    collectWidgetForms,
    collectWidgetResponses,
    displayFieldValue,
    formatWidgetResponse,
    parseWidgetResponse,
    summarizeResponse,
    widgetFormKey,
} from './response'
import { parseWidgetSpec, type FormField } from './schema'

const FORM_INPUT = {
    elements: [
        {
            type: 'form',
            id: 'digest',
            title: 'SLA digest',
            fields: [
                {
                    id: 'how_often',
                    label: 'How often',
                    type: 'segmented',
                    options: [
                        { value: 'daily', label: 'Daily' },
                        { value: 'weekly', label: 'Weekly' },
                    ],
                },
                { id: 'start', label: 'Start on', type: 'date' },
            ],
        },
    ],
}

function message(
    role: 'user' | 'assistant',
    content: ProcessedMessage['content'],
): ProcessedMessage {
    return {
        id: 0,
        sourceMessageIds: [],
        renderKey: role,
        origMessageId: role,
        role,
        content,
    }
}

describe('widget responses', () => {
    it('round-trips form answers through the message text', () => {
        const response = {
            widgetId: 'toolu_01ABC',
            formId: 'digest',
            values: { how_often: 'weekly', channels: ['email'], urgent: true, note: null },
        }

        const text = formatWidgetResponse(response)

        expect(text.startsWith('<widget_response widget_id="toolu_01ABC" form_id="digest">')).toBe(
            true,
        )
        expect(parseWidgetResponse(text)).toEqual(response)
    })

    it('treats ordinary text as an ordinary message', () => {
        expect(parseWidgetResponse('Can you also include phone tickets?')).toBeNull()
        expect(
            parseWidgetResponse(
                '<widget_response widget_id="x" form_id="digest">\nnot json\n</widget_response>',
            ),
        ).toBeNull()
        expect(
            parseWidgetResponse(
                '<widget_response widget_id="x" form_id="digest">\n{"a":{"b":1}}\n</widget_response>',
            ),
        ).toBeNull()
    })

    it('links answers in user messages to the forms that asked for them', () => {
        const widget: ToolMessageContent = {
            id: 1,
            type: 'tool',
            status: 'completed',
            toolUse: { id: 'toolu_1', name: 'render_widget', input: FORM_INPUT },
        }
        const answer = formatWidgetResponse({
            widgetId: 'toolu_1',
            formId: 'digest',
            values: { how_often: 'daily', start: '2026-12-14' },
        })
        const messages = [
            message('assistant', [widget]),
            message('user', [{ id: 2, type: 'text', text: answer }]),
        ]

        const key = widgetFormKey('toolu_1', 'digest')
        expect(collectWidgetForms(messages).get(key)?.title).toBe('SLA digest')
        expect(collectWidgetResponses(messages).get(key)).toEqual({
            how_often: 'daily',
            start: '2026-12-14',
        })
    })

    it('shows answers with their option labels', () => {
        const spec = parseWidgetSpec(FORM_INPUT)
        const form = spec?.elements[0]
        if (form?.type !== 'form') throw new Error('expected a form')
        const [howOften] = form.fields as FormField[]

        expect(displayFieldValue(howOften, 'weekly')).toBe('Weekly')
        expect(displayFieldValue(undefined, ['a', 'b'])).toBe('a, b')
        expect(displayFieldValue(undefined, true)).toBe('Yes')
        expect(displayFieldValue(undefined, null)).toBe('—')
    })
})

describe('summarizeResponse', () => {
    const form = parseWidgetSpec({
        elements: [
            {
                type: 'form',
                id: 'trip',
                fields: [
                    {
                        id: 'packing',
                        label: 'Packing',
                        type: 'checkboxes',
                        options: [
                            { value: 'bag', label: 'Day backpack' },
                            { value: 'hat', label: 'Sun hat' },
                        ],
                    },
                    { id: 'flights', label: 'Flights', type: 'text' },
                    { id: 'notify', label: 'Notify me', type: 'switch' },
                ],
            },
        ],
    })?.elements[0]
    if (form?.type !== 'form') throw new Error('expected a form')

    it('lists answers by option label and counts the blanks', () => {
        const values = { packing: ['bag', 'hat'], flights: ' ', notify: false }
        expect(summarizeResponse({ widgetId: 'w', formId: 'trip', values }, form)).toEqual({
            answered: [
                { label: 'Packing', values: ['Day backpack', 'Sun hat'] },
                { label: 'Notify me', values: ['No'] },
            ],
            blankCount: 1,
        })
    })

    it('falls back to field ids when the form is gone', () => {
        const values = { packing: ['bag'], flights: null }
        expect(summarizeResponse({ widgetId: 'w', formId: 'trip', values }, null)).toEqual({
            answered: [{ label: 'packing', values: ['bag'] }],
            blankCount: 1,
        })
    })
})

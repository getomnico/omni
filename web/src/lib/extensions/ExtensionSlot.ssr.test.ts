import { render } from 'svelte/server'
import { describe, expect, it, vi } from 'vitest'
import ExtensionSlot from './ExtensionSlot.svelte'
import TestChatSlot from './test-fixtures/TestChatSlot.svelte'
import type { OmniExtension } from './types'

const props = {
    chatId: 'chat-1',
    assistantMessageIds: ['a1', 'a2'],
    lastAssistantMessageId: 'a2',
    isBusy: false,
    submitFeedback: vi.fn(async () => true),
}

describe('ExtensionSlot SSR', () => {
    it('renders nothing when no extension fills the slot', () => {
        const { body } = render(ExtensionSlot, {
            props: { name: 'chat.afterMessages', props, extensions: [{ id: 'x' }] },
        })
        expect(body.replace(/<!--[^>]*-->/g, '').trim()).toBe('')
    })

    it('renders each filling extension with the props and its own data', () => {
        const extensions: OmniExtension[] = [
            { id: 'one', slots: { 'chat.afterMessages': TestChatSlot } },
            { id: 'none' },
            { id: 'two', slots: { 'chat.afterMessages': TestChatSlot } },
        ]
        const { body } = render(ExtensionSlot, {
            props: {
                name: 'chat.afterMessages',
                props,
                extensions,
                extensionData: { one: 'data-one' },
            },
        })
        expect(body).toContain('chat-1|a1,a2|a2|false|data-one')
        expect(body).toContain('chat-1|a1,a2|a2|false|none')
    })
})

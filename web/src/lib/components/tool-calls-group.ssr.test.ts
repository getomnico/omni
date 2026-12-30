import { render } from 'svelte/server'
import { describe, expect, it } from 'vitest'
import type { MessageContent } from '$lib/types/message'
import ToolCallsGroup from './tool-calls-group.svelte'

const content: MessageContent = [
    { id: 0, type: 'text', text: 'I checked the source.' },
    {
        id: 1,
        type: 'tool',
        status: 'completed',
        batchId: 'assistant-1',
        toolUse: {
            id: 'tool-1',
            name: 'search',
            input: { query: 'pipeline' },
        },
        toolResult: {
            toolUseId: 'tool-1',
            content: [],
        },
    },
    { id: 2, type: 'text', text: 'Here is the answer.' },
]

describe('ToolCallsGroup SSR', () => {
    it('renders completed work inside the final summary accordion', () => {
        const { body } = render(ToolCallsGroup, {
            props: {
                content,
                isStreaming: false,
                stripThinkingContent: (text: string) => text,
            },
        })

        expect(body).toContain('Worked for 0s')
        expect(body).toContain('Here is the answer.')
    })

    it('counts and labels changes that ran without asking', () => {
        const { body } = render(ToolCallsGroup, {
            props: {
                content: [
                    {
                        id: 0,
                        type: 'tool',
                        status: 'completed',
                        batchId: 'assistant-1',
                        toolUse: { id: 'tool-1', name: 'jira__create_issue', input: {} },
                        automaticApproval: { source: 'model_check', reason: 'You asked for it.' },
                    },
                    { id: 1, type: 'text', text: 'Done.' },
                ],
                isStreaming: false,
                stripThinkingContent: (text: string) => text,
            },
        })

        expect(body).toContain('1 change auto-approved')
    })

    function artifactContent(artifactJson: string): MessageContent {
        return [
            {
                id: 0,
                type: 'tool',
                status: 'completed',
                batchId: 'assistant-1',
                toolUse: {
                    id: 'tool-artifact',
                    name: 'present_artifact',
                    input: { path: 'report.pdf', title: 'Report' },
                },
                actionResult: {
                    toolUseId: 'tool-artifact',
                    text: artifactJson,
                },
            },
            { id: 1, type: 'text', text: 'Here you go.' },
        ]
    }

    it('renders a non-image artifact as a chip with download', () => {
        const { body } = render(ToolCallsGroup, {
            props: {
                content: artifactContent(
                    JSON.stringify({
                        url: '/api/chat/chat-1/artifacts/report.pdf',
                        title: 'Quarterly Report',
                        content_type: 'application/pdf',
                        size_bytes: 2048,
                    }),
                ),
                isStreaming: false,
                stripThinkingContent: (text: string) => text,
            },
        })

        expect(body).toContain('Quarterly Report')
        expect(body).toContain('href="/api/chat/chat-1/artifacts/report.pdf"')
        expect(body).not.toContain('<img')
        expect(body).not.toContain('2 KB')
    })

    it('renders an image artifact inline', () => {
        const { body } = render(ToolCallsGroup, {
            props: {
                content: artifactContent(
                    JSON.stringify({
                        url: '/api/chat/chat-1/artifacts/chart.png',
                        title: 'Sales Chart',
                        content_type: 'image/png',
                        size_bytes: 4096,
                    }),
                ),
                isStreaming: false,
                stripThinkingContent: (text: string) => text,
            },
        })

        expect(body).toContain('src="/api/chat/chat-1/artifacts/chart.png"')
        expect(body).toContain('Sales Chart')
    })

    it('renders a requested HTML component in a sandboxed inline frame', () => {
        const { body } = render(ToolCallsGroup, {
            props: {
                content: artifactContent(
                    JSON.stringify({
                        url: '/api/chat/chat-1/artifacts/chart.html',
                        title: 'Interactive Sales Chart',
                        content_type: 'text/html',
                        size_bytes: 4096,
                        display_mode: 'inline',
                        inline_height: 500,
                    }),
                ),
                isStreaming: false,
                stripThinkingContent: (text: string) => text,
            },
        })

        expect(body).toContain('<iframe')
        expect(body).toContain('src="/api/chat/chat-1/artifacts/chart.html"')
        expect(body).toContain('sandbox="allow-scripts allow-downloads"')
        expect(body).not.toContain('allow-same-origin')
        expect(body).toContain('height: 500px')
    })

    it('keeps an answered question between the steps before and after it', () => {
        const step = (id: number, name: string, input: object, answer: string) => ({
            id,
            type: 'tool' as const,
            status: 'completed' as const,
            batchId: `assistant-${id}`,
            toolUse: { id: `tool-${id}`, name, input },
            actionResult: { toolUseId: `tool-${id}`, text: answer },
        })
        const { body } = render(ToolCallsGroup, {
            props: {
                content: [
                    step(0, 'read_file', { path: 'before.txt' }, 'ok'),
                    step(
                        1,
                        'ask_user_question',
                        { question: 'Which one?', options: [{ label: 'A' }, { label: 'B' }] },
                        JSON.stringify({ selected: ['A'] }),
                    ),
                    step(2, 'run_bash', { command: 'after-command' }, 'ok'),
                ],
                isStreaming: true,
                stripThinkingContent: (text: string) => text,
            },
        })

        const question = body.indexOf('Which one?')
        expect(question).toBeGreaterThan(body.indexOf('before.txt'))
        expect(body.indexOf('after-command')).toBeGreaterThan(question)
    })
})

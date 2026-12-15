import { createRawSnippet } from 'svelte'
import { render } from 'svelte/server'
import { describe, expect, it } from 'vitest'
import DataTable, { type DataTableColumn } from './data-table.svelte'
import EmptyState from './empty-state.svelte'
import InlineAlert from './inline-alert.svelte'
import List from './list.svelte'
import ListRow from './list-row.svelte'
import PageContainer from './page-container.svelte'
import PageHeader from './page-header.svelte'
import StatusBadge from './status-badge.svelte'

function html(markup: string) {
    return createRawSnippet(() => ({ render: () => markup }))
}

describe('app components SSR', () => {
    it('renders a page header with one h1, description and actions', () => {
        const { body } = render(PageHeader, {
            props: {
                title: 'Sources',
                description: 'Apps Omni indexes.',
                actions: html('<button>Add source</button>'),
            },
        })

        expect(body.match(/<h1/g)).toHaveLength(1)
        expect(body).toContain('Sources')
        expect(body).toContain('Apps Omni indexes.')
        expect(body).toContain('Add source')
    })

    it('renders a hidden title as screen-reader text only', () => {
        const { body } = render(PageHeader, {
            props: { title: 'Search', titleHidden: true, description: 'Not shown' },
        })

        expect(body).toContain('sr-only')
        expect(body).not.toContain('Not shown')
    })

    it('uses the two container widths', () => {
        const narrow = render(PageContainer, {
            props: { width: 'narrow', children: html('<p>x</p>') },
        })
        const wide = render(PageContainer, { props: { children: html('<p>x</p>') } })

        expect(narrow.body).toContain('max-w-3xl')
        expect(wide.body).toContain('max-w-5xl')
    })

    it('gives each status tone its tinted fill and no dot', () => {
        const { body } = render(StatusBadge, { props: { tone: 'danger', label: 'Sync failed' } })

        expect(body).toContain('bg-danger')
        expect(body).toContain('Sync failed')
        expect(body).not.toContain('rounded-full')
    })

    it('renders a page empty state with its icon tile and action', () => {
        const { body } = render(EmptyState, {
            props: {
                title: 'Give your work a home',
                description: 'Projects keep chats and files together.',
                action: html('<button>New project</button>'),
            },
        })

        expect(body).toContain('Give your work a home')
        expect(body).toContain('New project')
        expect(body).toContain('py-16')
    })

    it('keeps raw error details collapsed in an inline alert', () => {
        const { body } = render(InlineAlert, {
            props: {
                tone: 'danger',
                title: "Couldn't reach GitHub",
                details: '{"status": 502}',
            },
        })

        expect(body).toContain("Couldn't reach GitHub")
        expect(body).toContain('Details')
        expect(body).not.toContain('502')
    })

    it('stretches a linked row title over the row without nesting buttons in the link', () => {
        const { body } = render(List, {
            props: {
                children: createRawSnippet(() => ({
                    render: () => '<li>placeholder</li>',
                })),
            },
        })
        expect(body).toContain('divide-y')

        const row = render(ListRow, {
            props: {
                title: 'Slack',
                meta: 'Synced 12 min ago',
                href: '/admin/settings/integrations/slack',
                trailing: html('<button>Sync now</button>'),
            },
        })

        expect(row.body).toContain('after:absolute after:inset-0')
        expect(row.body).not.toMatch(/<a[^>]*>[^]*<button[^]*<\/a>/)
    })

    it('renders table rows, and the empty snippet when there are none', () => {
        const columns: DataTableColumn[] = [
            { key: 'name', label: 'Name' },
            { key: 'count', label: 'Documents', align: 'right' },
        ]
        const rows = [{ id: '1', name: 'Slack', count: 1271 }]
        const cell = createRawSnippet(
            (row: () => (typeof rows)[number], column: () => DataTableColumn) => ({
                render: () =>
                    `<span>${column().key === 'name' ? row().name : String(row().count)}</span>`,
            }),
        )

        const filled = render(DataTable<(typeof rows)[number]>, {
            props: { columns, rows, rowKey: (r) => r.id, cell, label: 'Sources' },
        })
        expect(filled.body).toContain('Slack')
        expect(filled.body).toContain('1271')
        expect(filled.body).toContain('tabular-nums')

        const empty = render(DataTable<(typeof rows)[number]>, {
            props: {
                columns,
                rows: [],
                rowKey: (r) => r.id,
                cell,
                label: 'Sources',
                empty: html('<div>No sources yet</div>'),
            },
        })
        expect(empty.body).toContain('No sources yet')
        expect(empty.body).toContain('Documents')
    })
})

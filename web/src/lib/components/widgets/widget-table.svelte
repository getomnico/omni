<script lang="ts">
    import { ArrowDown, ArrowUp } from '@lucide/svelte'
    import * as Table from '$lib/components/ui/table'
    import { Input } from '$lib/components/ui/input'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import { formatNumber } from '$lib/utils/number-format'
    import type { TableCell, TableElement } from '$lib/widgets/schema'
    import { sortValues } from '$lib/widgets/sort'

    type Props = { element: TableElement }
    let { element }: Props = $props()

    type Sort = { key: string; direction: 'asc' | 'desc' }

    let sort = $state<Sort | null>(null)
    let filter = $state('')
    let page = $state(0)

    let numericColumns = $derived(
        new Set(
            element.columns
                .filter((column) => {
                    const values = element.rows
                        .map((row) => row[column.key])
                        .filter((v) => v !== null && v !== undefined)
                    return values.length > 0 && values.every((v) => typeof v === 'number')
                })
                .map((column) => column.key),
        ),
    )
    let filterable = $derived(element.rows.length > element.page_size)
    let filtered = $derived.by(() => {
        const needle = filter.trim().toLowerCase()
        if (!needle) return element.rows
        return element.rows.filter((row) =>
            element.columns.some((column) =>
                formatCell(row[column.key]).toLowerCase().includes(needle),
            ),
        )
    })
    let sorted = $derived.by(() => {
        if (!sort) return filtered
        const { key, direction } = sort
        const factor = direction === 'asc' ? 1 : -1
        const valueOf = sortValues(element.rows.map((row) => row[key]))
        return [...filtered].sort((a, b) => factor * compareCells(valueOf(a[key]), valueOf(b[key])))
    })
    let pageCount = $derived(Math.max(1, Math.ceil(sorted.length / element.page_size)))
    let currentPage = $derived(Math.min(page, pageCount - 1))
    let visibleRows = $derived(
        sorted.slice(currentPage * element.page_size, (currentPage + 1) * element.page_size),
    )

    // Only text this long may wrap. Dates, amounts and codes stay on one line and the
    // table scrolls instead.
    const WRAP_LENGTH = 28
    let wrappingColumns = $derived(
        new Set(
            element.columns
                .filter((column) =>
                    element.rows.some((row) => formatCell(row[column.key]).length > WRAP_LENGTH),
                )
                .map((column) => column.key),
        ),
    )

    let scroller = $state<HTMLDivElement | null>(null)
    let hasMore = $state(false)

    function updateHasMore() {
        if (!scroller) return
        hasMore = scroller.scrollLeft + scroller.clientWidth < scroller.scrollWidth - 1
    }

    $effect(() => {
        if (!scroller) return
        const observer = new ResizeObserver(updateHasMore)
        observer.observe(scroller)
        for (const child of scroller.children) observer.observe(child)
        return () => observer.disconnect()
    })

    // The table runs to the card's edges, so its outer cells carry the card's padding.
    const EDGE_CELL = 'first:pl-4 last:pr-4 @lg:first:pl-6 @lg:last:pr-6'
    const FIRST_CELL = '@lg:bg-card @lg:sticky @lg:left-0 @lg:z-10'

    function compareCells(a: TableCell | undefined, b: TableCell | undefined): number {
        if (a === b) return 0
        if (a === null || a === undefined) return 1
        if (b === null || b === undefined) return -1
        if (typeof a === 'number' && typeof b === 'number') return a - b
        return String(a).localeCompare(String(b), undefined, { numeric: true })
    }

    function formatCell(value: TableCell | undefined): string {
        if (value === null || value === undefined) return ''
        if (typeof value === 'number') return formatNumber(value)
        if (typeof value === 'boolean') return value ? 'Yes' : 'No'
        return value
    }

    function toggleSort(key: string) {
        if (sort?.key !== key) sort = { key, direction: numericColumns.has(key) ? 'desc' : 'asc' }
        else sort = { key, direction: sort.direction === 'asc' ? 'desc' : 'asc' }
        page = 0
    }

    function alignOf(key: string, align: 'left' | 'right' | null | undefined): 'left' | 'right' {
        return align ?? (numericColumns.has(key) ? 'right' : 'left')
    }
</script>

<div class="flex flex-col gap-3">
    {#if element.title || filterable}
        <div class="flex flex-wrap items-center justify-between gap-2">
            {#if element.title}<div class="text-base font-semibold">{element.title}</div>{/if}
            {#if filterable}
                <Input
                    bind:value={filter}
                    oninput={() => (page = 0)}
                    placeholder="Filter rows…"
                    aria-label="Filter rows"
                    class="h-8 w-56 text-sm" />
            {/if}
        </div>
    {/if}
    <div
        bind:this={scroller}
        onscroll={updateHasMore}
        class={cn('-mx-4 overflow-x-auto last:-mb-3 @lg:-mx-6', hasMore && 'mask-r-from-90%')}>
        <table class="w-full text-sm">
            <Table.Header>
                <Table.Row class="hover:bg-transparent">
                    {#each element.columns as column, c (column.key)}
                        {@const align = alignOf(column.key, column.align)}
                        <Table.Head
                            class={cn(
                                EDGE_CELL,
                                c === 0 && FIRST_CELL,
                                align === 'right' && 'text-right',
                            )}
                            aria-sort={sort?.key === column.key
                                ? sort.direction === 'asc'
                                    ? 'ascending'
                                    : 'descending'
                                : undefined}>
                            <button
                                type="button"
                                class={cn(
                                    'hover:text-foreground inline-flex cursor-pointer items-center gap-1',
                                    sort?.key === column.key && 'text-foreground',
                                )}
                                onclick={() => toggleSort(column.key)}>
                                {column.label}
                                {#if sort?.key === column.key}
                                    {#if sort.direction === 'asc'}
                                        <ArrowUp class="size-3" />
                                    {:else}
                                        <ArrowDown class="size-3" />
                                    {/if}
                                {/if}
                            </button>
                        </Table.Head>
                    {/each}
                </Table.Row>
            </Table.Header>
            <Table.Body>
                {#each visibleRows as row, i (i)}
                    <Table.Row class="hover:bg-transparent">
                        {#each element.columns as column, c (column.key)}
                            <Table.Cell
                                class={cn(
                                    'py-3',
                                    EDGE_CELL,
                                    c === 0 && ['font-medium', FIRST_CELL],
                                    wrappingColumns.has(column.key) && 'min-w-56 whitespace-normal',
                                    alignOf(column.key, column.align) === 'right' &&
                                        'text-right tabular-nums',
                                )}>{formatCell(row[column.key])}</Table.Cell>
                        {/each}
                    </Table.Row>
                {:else}
                    <Table.Row class="hover:bg-transparent">
                        <Table.Cell
                            colspan={element.columns.length}
                            class="text-muted-foreground text-center">No rows</Table.Cell>
                    </Table.Row>
                {/each}
            </Table.Body>
        </table>
    </div>
    {#if pageCount > 1}
        <div class="text-muted-foreground flex items-center justify-between gap-2 text-sm">
            <span>
                {currentPage * element.page_size + 1}–{Math.min(
                    (currentPage + 1) * element.page_size,
                    sorted.length,
                )} of {sorted.length}
            </span>
            <div class="flex gap-1.5">
                <Button
                    variant="outline"
                    size="sm"
                    class="cursor-pointer"
                    disabled={currentPage === 0}
                    onclick={() => (page = currentPage - 1)}>Previous</Button>
                <Button
                    variant="outline"
                    size="sm"
                    class="cursor-pointer"
                    disabled={currentPage >= pageCount - 1}
                    onclick={() => (page = currentPage + 1)}>Next</Button>
            </div>
        </div>
    {/if}
</div>

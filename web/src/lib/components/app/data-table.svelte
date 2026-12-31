<script lang="ts" module>
    export interface DataTableColumn {
        key: string
        label: string
        align?: 'left' | 'right'
        sortable?: boolean
        /** Extra classes for this column's cells, such as a width. */
        class?: string
    }

    export interface DataTableSort {
        key: string
        direction: 'asc' | 'desc'
    }

    export interface DataTablePagination {
        /** 1-based index of the first row shown. */
        from: number
        to: number
        total: number
        onPrevious: () => void
        onNext: () => void
    }
</script>

<script lang="ts" generics="T">
    import type { Snippet } from 'svelte'
    import { ArrowDown, ArrowUp } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import TableSkeleton from './skeletons/table-skeleton.svelte'
    import Delayed from './delayed.svelte'

    interface Props {
        columns: DataTableColumn[]
        rows: T[]
        rowKey: (row: T) => string
        /** Renders one cell. Use the identity style for the first column. */
        cell: Snippet<[T, DataTableColumn]>
        /** A MoreHorizontal menu for the row, in its own trailing column. */
        rowMenu?: Snippet<[T]>
        onRowClick?: (row: T) => void
        /** Accessible name for the row action, such as the person's name. */
        rowLabel?: (row: T) => string
        isSelected?: (row: T) => boolean
        sort?: DataTableSort
        onSort?: (key: string) => void
        pagination?: DataTablePagination
        loading?: boolean
        /** Search, filters and the primary action, above the table. */
        toolbar?: Snippet
        /** An inline EmptyState, shown in place of the body. */
        empty?: Snippet
        label: string
        class?: string
    }

    let {
        columns,
        rows,
        rowKey,
        cell,
        rowMenu,
        onRowClick,
        rowLabel,
        isSelected,
        sort,
        onSort,
        pagination,
        loading = false,
        toolbar,
        empty,
        label,
        class: className,
    }: Props = $props()

    const columnCount = $derived(columns.length + (rowMenu ? 1 : 0))

    function onRowKeydown(event: KeyboardEvent, row: T) {
        if (!onRowClick) return
        if (event.target !== event.currentTarget) return
        if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            onRowClick(row)
        }
    }

    function onRowClickEvent(event: MouseEvent, row: T) {
        if (!onRowClick) return
        if (
            event.target instanceof Element &&
            event.target.closest('button, a, input, [role="menuitem"]')
        ) {
            return
        }
        onRowClick(row)
    }
</script>

<div data-slot="data-table" class={cn(className)}>
    {#if toolbar}
        <div class="mb-4 flex items-center gap-2">
            {@render toolbar()}
        </div>
    {/if}

    {#if loading}
        <Delayed>
            <TableSkeleton columns={columns.map((c) => c.label)} />
        </Delayed>
    {:else}
        <div class="border-border overflow-hidden rounded-lg border">
            <div class="relative overflow-x-auto">
                <table class="w-full text-sm" aria-label={label}>
                    <thead>
                        <tr class="border-border h-10 border-b">
                            {#each columns as column (column.key)}
                                {@const sorted = sort?.key === column.key}
                                <th
                                    scope="col"
                                    aria-sort={sorted
                                        ? sort?.direction === 'asc'
                                            ? 'ascending'
                                            : 'descending'
                                        : undefined}
                                    class={cn(
                                        'px-4 text-xs font-medium whitespace-nowrap',
                                        column.align === 'right' ? 'text-right' : 'text-left',
                                        sorted ? 'text-foreground' : 'text-muted-foreground',
                                        column.class,
                                    )}>
                                    {#if column.sortable && onSort}
                                        <button
                                            type="button"
                                            class="hover:text-foreground focus-visible:ring-ring inline-flex cursor-pointer items-center gap-1 rounded-sm outline-none focus-visible:ring-2"
                                            onclick={() => onSort(column.key)}>
                                            {column.label}
                                            {#if sorted}
                                                {#if sort?.direction === 'asc'}
                                                    <ArrowUp class="size-3" aria-hidden="true" />
                                                {:else}
                                                    <ArrowDown class="size-3" aria-hidden="true" />
                                                {/if}
                                            {/if}
                                        </button>
                                    {:else}
                                        {column.label}
                                    {/if}
                                </th>
                            {/each}
                            {#if rowMenu}
                                <th scope="col" class="w-10 pr-1 pl-0">
                                    <span class="sr-only">Actions</span>
                                </th>
                            {/if}
                        </tr>
                    </thead>
                    <tbody>
                        {#if rows.length === 0}
                            <tr>
                                <td colspan={columnCount}>
                                    {@render empty?.()}
                                </td>
                            </tr>
                        {:else}
                            {#each rows as row (rowKey(row))}
                                <tr
                                    class={cn(
                                        'border-border h-12 border-b transition-colors duration-150 last:border-0',
                                        onRowClick &&
                                            'hover:bg-muted/50 focus-visible:ring-ring cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-inset',
                                        isSelected?.(row) && 'bg-accent',
                                    )}
                                    tabindex={onRowClick ? 0 : undefined}
                                    aria-label={onRowClick ? rowLabel?.(row) : undefined}
                                    onclick={onRowClick
                                        ? (event: MouseEvent) => onRowClickEvent(event, row)
                                        : undefined}
                                    onkeydown={onRowClick
                                        ? (event: KeyboardEvent) => onRowKeydown(event, row)
                                        : undefined}>
                                    {#each columns as column (column.key)}
                                        <td
                                            class={cn(
                                                'px-4 whitespace-nowrap',
                                                column.align === 'right' &&
                                                    'text-right tabular-nums',
                                                column.class,
                                            )}>
                                            {@render cell(row, column)}
                                        </td>
                                    {/each}
                                    {#if rowMenu}
                                        <td class="w-10 pr-1 pl-0">
                                            {@render rowMenu(row)}
                                        </td>
                                    {/if}
                                </tr>
                            {/each}
                        {/if}
                    </tbody>
                </table>
            </div>
            {#if pagination && rows.length > 0}
                <div
                    class="border-border text-muted-foreground flex h-12 items-center justify-between border-t px-4 text-sm tabular-nums">
                    <span>{pagination.from} to {pagination.to} of {pagination.total}</span>
                    <div class="flex items-center gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={pagination.from <= 1}
                            onclick={pagination.onPrevious}>Previous</Button>
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={pagination.to >= pagination.total}
                            onclick={pagination.onNext}>Next</Button>
                    </div>
                </div>
            {/if}
        </div>
    {/if}
</div>

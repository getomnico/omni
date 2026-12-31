<script lang="ts">
    import { Skeleton } from '$lib/components/ui/skeleton'
    import { cn } from '$lib/utils'

    interface Props {
        /** The real header labels, so the table does not jump when it loads. */
        columns: string[]
        rows?: number
        class?: string
    }

    let { columns, rows = 5, class: className }: Props = $props()

    const barWidths = ['w-40', 'w-24', 'w-32', 'w-20', 'w-28']
</script>

<div
    role="status"
    aria-label="Loading"
    class={cn('border-border overflow-hidden rounded-lg border', className)}>
    <table class="w-full text-sm">
        <thead>
            <tr class="border-border h-10 border-b">
                {#each columns as column (column)}
                    <th
                        class="text-muted-foreground px-4 text-left text-xs font-medium whitespace-nowrap">
                        {column}
                    </th>
                {/each}
            </tr>
        </thead>
        <tbody>
            {#each [...Array(rows).keys()] as row (row)}
                <tr class="border-border h-12 border-b last:border-0">
                    {#each columns as column, col (column)}
                        <td class="px-4">
                            <Skeleton class={cn('h-4', barWidths[col % barWidths.length])} />
                        </td>
                    {/each}
                </tr>
            {/each}
        </tbody>
    </table>
</div>

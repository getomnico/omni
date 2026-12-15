<script lang="ts">
    import { page } from '$app/state'
    import { DataTable, EmptyState, StatusBadge, type DataTableColumn } from '$lib/components/app'
    import { formatSyncRunDate, formatSyncRunDuration } from '$lib/utils/sources'
    import type { StatusTone } from '$lib/components/app'
    import type { SyncRun } from '$lib/server/db/schema'

    let { runs = [] }: { runs?: SyncRun[] } = $props()

    const columns: DataTableColumn[] = [
        { key: 'status', label: 'Status' },
        { key: 'type', label: 'Type' },
        { key: 'started', label: 'Started' },
        { key: 'duration', label: 'Duration', align: 'right' },
        { key: 'counts', label: 'Scanned / updated', align: 'right' },
    ]

    const statusTones: Record<string, { tone: StatusTone; label: string }> = {
        completed: { tone: 'neutral', label: 'Completed' },
        running: { tone: 'info', label: 'Running' },
        failed: { tone: 'danger', label: 'Failed' },
        cancelled: { tone: 'neutral', label: 'Cancelled' },
    }

    function statusFor(run: SyncRun): { tone: StatusTone; label: string } {
        return statusTones[run.status.toLowerCase()] ?? { tone: 'neutral', label: run.status }
    }
</script>

<DataTable {columns} rows={runs} rowKey={(run) => run.id} label="Sync history">
    {#snippet cell(run, column)}
        {#if column.key === 'status'}
            {@const status = statusFor(run)}
            <StatusBadge
                tone={status.tone}
                label={status.label}
                spinning={status.tone === 'info'}
                tooltip={run.errorMessage ?? undefined} />
        {:else if column.key === 'type'}
            <span class="capitalize">{run.syncType}</span>
        {:else if column.key === 'started'}
            {formatSyncRunDate(run.startedAt, page.data.user?.configuration)}
        {:else if column.key === 'duration'}
            {formatSyncRunDuration(run.startedAt, run.completedAt)}
        {:else if run.status.toLowerCase() === 'failed'}
            <span class="text-muted-foreground">-</span>
        {:else}
            {(run.documentsScanned ?? 0).toLocaleString()} / {(
                run.documentsUpdated ?? 0
            ).toLocaleString()}
        {/if}
    {/snippet}
    {#snippet empty()}
        <EmptyState size="inline" title="No sync runs yet" />
    {/snippet}
</DataTable>

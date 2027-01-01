<script lang="ts">
    import { page } from '$app/state'
    import { DataTable, EmptyState, StatusBadge, type DataTableColumn } from '$lib/components/app'
    import { formatSyncRunDate, formatSyncRunDuration } from '$lib/utils/sources'
    import { formatNumber } from '$lib/utils/number-format'
    import { formatRelativeTime } from '$lib/utils/source-status'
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

    // A completed run is the healthy state, so its status cell stays blank.
    const statusTones: Record<string, { tone: StatusTone; label: string } | null> = {
        completed: null,
        running: { tone: 'info', label: 'Running' },
        failed: { tone: 'danger', label: 'Failed' },
        cancelled: { tone: 'neutral', label: 'Cancelled' },
    }

    function statusFor(run: SyncRun): { tone: StatusTone; label: string } | null {
        const key = run.status.toLowerCase()
        return key in statusTones ? statusTones[key] : { tone: 'neutral', label: run.status }
    }

    const RELATIVE_LIMIT_MS = 7 * 24 * 60 * 60 * 1000

    function isRecent(value: Date | string): boolean {
        return Date.now() - new Date(value).getTime() < RELATIVE_LIMIT_MS
    }
</script>

<DataTable {columns} rows={runs} rowKey={(run) => run.id} label="Sync history">
    {#snippet cell(run, column)}
        {#if column.key === 'status'}
            {@const status = statusFor(run)}
            {#if status}
                <StatusBadge
                    tone={status.tone}
                    label={status.label}
                    spinning={status.tone === 'info'}
                    tooltip={run.errorMessage ?? undefined} />
            {/if}
        {:else if column.key === 'type'}
            <span class="capitalize">{run.syncType}</span>
        {:else if column.key === 'started'}
            {@const absolute = formatSyncRunDate(run.startedAt, page.data.user?.configuration)}
            {#if isRecent(run.startedAt)}
                <span class="whitespace-nowrap" title={absolute}
                    >{formatRelativeTime(run.startedAt)}</span>
            {:else}
                <span class="whitespace-nowrap">{absolute}</span>
            {/if}
        {:else if column.key === 'duration'}
            {formatSyncRunDuration(run.startedAt, run.completedAt)}
        {:else if run.status.toLowerCase() === 'failed'}
            <span class="text-muted-foreground">-</span>
        {:else}
            {formatNumber(run.documentsScanned ?? 0)} / {formatNumber(run.documentsUpdated ?? 0)}
        {/if}
    {/snippet}
    {#snippet empty()}
        <EmptyState size="inline" title="No sync runs yet" />
    {/snippet}
</DataTable>

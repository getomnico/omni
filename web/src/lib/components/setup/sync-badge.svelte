<script lang="ts">
    import { StatusBadge } from '$lib/components/app'
    import type { SyncStatus } from './sync-summary'

    let { status }: { status: SyncStatus } = $props()
</script>

{#if status.badge}
    <StatusBadge
        tone={status.badge.tone}
        label={status.badge.label}
        spinning={status.badge.spinning} />
{/if}

<script lang="ts">
    import { onMount } from 'svelte'
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import { EmptyState, InlineAlert, List } from '$lib/components/app'
    import type { Memory, MemoryRevision } from '$lib/types/memory'
    import { formatDateTime } from '$lib/utils/datetime'
    import { responseErrorMessage } from '$lib/utils/response-error'

    interface Props {
        memory: Memory
        timezone: string | null
        onClose: () => void
        onRestored: () => void
    }

    let { memory, timezone, onClose, onRestored }: Props = $props()

    let revisions = $state<MemoryRevision[] | null>(null)
    let error = $state<string | null>(null)
    let restoring = $state<string | null>(null)

    onMount(async () => {
        try {
            const response = await fetch(`/api/memories/${memory.id}/revisions`)
            if (!response.ok) {
                error = await responseErrorMessage(response, "Couldn't load the history")
                return
            }
            const body: { revisions: MemoryRevision[] } = await response.json()
            revisions = body.revisions
        } catch {
            error = "Couldn't reach the server. Try again."
        }
    })

    async function restore(revision: MemoryRevision) {
        restoring = revision.id
        error = null
        try {
            const response = await fetch(
                `/api/memories/${memory.id}/revisions/${revision.id}/restore`,
                { method: 'POST' },
            )
            if (response.ok) onRestored()
            else error = await responseErrorMessage(response, "Couldn't restore that version")
        } catch {
            error = "Couldn't reach the server. Try again."
        } finally {
            restoring = null
        }
    }
</script>

<Dialog.Root
    open
    onOpenChange={(open) => {
        if (!open) onClose()
    }}>
    <Dialog.Content class="max-h-[80vh] overflow-y-auto sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title>History of “{memory.subject}”</Dialog.Title>
            <Dialog.Description>Earlier versions, newest first.</Dialog.Description>
        </Dialog.Header>
        {#if error}
            <InlineAlert tone="danger" title={error} />
        {/if}
        {#if revisions?.length === 0}
            <EmptyState size="inline" title="No earlier versions" />
        {:else if revisions}
            <List label="Earlier versions">
                {#each revisions as revision (revision.id)}
                    <li class="flex items-start gap-3 px-2 py-3">
                        <div class="min-w-0 flex-1">
                            <div class="text-sm font-medium break-words">{revision.subject}</div>
                            <p class="text-sm break-words whitespace-pre-wrap">
                                {revision.content}
                            </p>
                            <p class="text-muted-foreground mt-1 text-xs">
                                {formatDateTime(revision.writtenAt, timezone)}
                            </p>
                        </div>
                        <Button
                            variant="outline"
                            size="sm"
                            class="cursor-pointer"
                            loading={restoring === revision.id}
                            disabled={restoring !== null}
                            onclick={() => restore(revision)}>
                            Restore
                        </Button>
                    </li>
                {/each}
            </List>
        {/if}
    </Dialog.Content>
</Dialog.Root>

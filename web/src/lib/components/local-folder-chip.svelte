<script lang="ts">
    import { Folder } from '@lucide/svelte'
    import type { ChatFolderStatus } from '$lib/desktop/folders'

    type Props = {
        label: string
        status?: ChatFolderStatus
        onDetach?: () => void
    }

    let { label, status = 'ready', onDetach }: Props = $props()

    const STATUS_TEXT: Record<ChatFolderStatus, string | null> = {
        ready: null,
        offline: 'Device offline',
        removed: 'Folder removed',
        'other-device': 'On another computer',
        browser: null,
    }

    let statusText = $derived(STATUS_TEXT[status])
</script>

<div
    class="bg-muted/80 border-primary/20 inline-flex max-w-full items-center gap-1.5 self-start rounded-lg border px-3 py-1.5 text-sm"
    data-testid="local-folder-chip">
    <Folder class="text-muted-foreground size-4 shrink-0" />
    <span class="max-w-48 truncate font-medium" title={label}>{label}</span>
    {#if statusText}
        <span class="text-muted-foreground shrink-0 text-xs">· {statusText}</span>
    {/if}
    {#if onDetach}
        <button
            type="button"
            aria-label="Detach folder"
            class="text-muted-foreground hover:text-foreground cursor-pointer"
            onclick={(e) => {
                e.stopPropagation()
                onDetach()
            }}>×</button>
    {/if}
</div>

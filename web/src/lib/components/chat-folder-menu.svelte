<script lang="ts">
    import { ChevronDown, Folder, FolderPlus } from '@lucide/svelte'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import StatusBadge from '$lib/components/app/status-badge.svelte'
    import { cn } from '$lib/utils'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import type { ChatFolder } from '$lib/desktop/folders'
    import ChatFolderMenuItems from '$lib/components/chat-folder-menu-items.svelte'

    type Props = {
        folder: ChatFolder | null
        /** What the button says before a folder is chosen. */
        emptyLabel: string
        onChoose: (folder: ChatFolder | null) => void
        class?: string
    }

    let { folder, emptyLabel, onChoose, class: className }: Props = $props()

    let open = $state(false)
    const status = $derived(folder ? chatFolders.statusOf(folder) : 'ready')
    const STATUS_LABEL = { offline: 'App not connected', removed: 'Folder removed' } as const
</script>

<DropdownMenu.Root bind:open>
    <DropdownMenu.Trigger
        class={cn(
            'text-muted-foreground hover:text-foreground hover:bg-accent flex h-7 min-w-0 cursor-pointer items-center gap-1.5 rounded-md px-2 text-sm font-normal transition-colors duration-150',
            open && 'bg-accent text-foreground',
            className,
        )}
        title={folder?.label}>
        {#if folder}
            <Folder class="size-4 shrink-0" />
            <span class="min-w-0 truncate">{folder.label}</span>
            {#if status !== 'ready'}
                <StatusBadge
                    tone="warning"
                    icon={null}
                    label={STATUS_LABEL[status]}
                    class="shrink-0" />
            {/if}
            <ChevronDown class="size-3.5 shrink-0" />
        {:else}
            <FolderPlus class="size-4 shrink-0" />
            <span class="truncate">{emptyLabel}</span>
        {/if}
    </DropdownMenu.Trigger>
    <DropdownMenu.Content
        align="start"
        class="w-72 data-[state=closed]:animate-none data-[state=open]:animate-none">
        <ChatFolderMenuItems {folder} {onChoose} close={() => (open = false)} />
    </DropdownMenu.Content>
</DropdownMenu.Root>

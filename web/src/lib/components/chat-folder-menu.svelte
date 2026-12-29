<script lang="ts">
    import { Check, ChevronDown, Folder, FolderPlus, X } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import StatusBadge from '$lib/components/app/status-badge.svelte'
    import { cn } from '$lib/utils'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import { folderBridge, pickAndShareFolder, type ChatFolder } from '$lib/desktop/folders'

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
    const appFolders = $derived(chatFolders.appFolders ?? [])
    const shared = $derived(folder ? chatFolders.sharedFolder(folder) : null)
    const openSettings = $derived(folderBridge()?.openSettings)

    const STATUS_LABEL = { offline: 'App not connected', removed: 'Folder removed' } as const

    $effect(() => {
        if (open) void chatFolders.refresh()
    })

    async function addFolder() {
        try {
            const added = await pickAndShareFolder()
            if (!added) return
            // Otherwise the list from before the pick marks the new folder as removed.
            await chatFolders.refresh()
            onChoose(added)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Could not add the folder')
        }
    }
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
        <DropdownMenu.Label class="truncate">
            {folder ? `Working in ${folder.label}` : 'Work in a folder'}
        </DropdownMenu.Label>
        {#each appFolders as choice (choice.rootId)}
            <DropdownMenu.Item onclick={() => onChoose(choice)} title={choice.label}>
                <Folder />
                <span class="min-w-0 flex-1 truncate">{choice.label}</span>
                {#if choice.rootId === folder?.rootId}
                    <Check class="text-foreground" />
                {/if}
            </DropdownMenu.Item>
        {/each}
        {#if shared && (shared.readOnly || !shared.allowCommands)}
            <div class="text-muted-foreground px-2 pb-1.5 text-xs">
                {shared.readOnly
                    ? 'This folder is read-only, so Omni can only read files and can’t run commands.'
                    : 'Commands are off for this folder, so Omni can read and change files but can’t run commands.'}
                {#if openSettings}
                    <button
                        type="button"
                        class="text-foreground cursor-pointer underline underline-offset-2"
                        onclick={() => {
                            open = false
                            openSettings()
                        }}>
                        Change in Local folders
                    </button>
                {/if}
            </div>
        {/if}
        {#if chatFolders.appFolders === null}
            <div class="text-muted-foreground px-2 py-1.5 text-sm">
                The app isn't connected to this workspace.
            </div>
        {/if}
        <DropdownMenu.Item onclick={addFolder}>
            <FolderPlus />
            Add folder…
        </DropdownMenu.Item>
        {#if folder}
            <DropdownMenu.Separator />
            <DropdownMenu.Item onclick={() => onChoose(null)}>
                <X />
                Stop using this folder
            </DropdownMenu.Item>
        {/if}
    </DropdownMenu.Content>
</DropdownMenu.Root>

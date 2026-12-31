<script lang="ts">
    import { Check, Folder, FolderPlus, X } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import { folderBridge, pickAndShareFolder, type ChatFolder } from '$lib/desktop/folders'

    type Props = {
        folder: ChatFolder | null
        onChoose: (folder: ChatFolder | null) => void
        /** Closes the menu these items are in. */
        close: () => void
    }

    let { folder, onChoose, close }: Props = $props()

    const appFolders = $derived(chatFolders.appFolders ?? [])
    const shared = $derived(folder ? chatFolders.sharedFolder(folder) : null)
    const openSettings = $derived(folderBridge()?.openSettings)

    // The items render only while the menu is open.
    $effect(() => {
        void chatFolders.refresh()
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
                    close()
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

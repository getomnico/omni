<script lang="ts">
    import { FolderOpen, FolderPlus, Check } from '@lucide/svelte'
    import { toast } from 'svelte-sonner'
    import { buttonVariants } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import * as Popover from '$lib/components/ui/popover'
    import {
        folderBridge,
        listAttachableFolders,
        pickAndShareFolder,
        type AttachableFolder,
    } from '$lib/desktop/folders'

    type Props = {
        selectedRootId: string | null
        onSelect: (folder: AttachableFolder) => void | Promise<void>
        disabled?: boolean
    }

    let { selectedRootId, onSelect, disabled = false }: Props = $props()

    let open = $state(false)
    let folders = $state<AttachableFolder[]>([])
    let loading = $state(false)

    async function refresh() {
        loading = true
        try {
            folders = await listAttachableFolders()
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Could not load your folders')
        } finally {
            loading = false
        }
    }

    $effect(() => {
        if (open) void refresh()
    })

    async function choose(folder: AttachableFolder) {
        open = false
        await onSelect(folder)
    }

    async function addFolder() {
        try {
            const folder = await pickAndShareFolder()
            if (folder) await choose(folder)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Could not add the folder')
        }
    }
</script>

{#if folderBridge()}
    <Popover.Root bind:open>
        <Popover.Trigger
            class={cn(
                buttonVariants({ variant: 'ghost', size: 'icon-sm' }),
                'text-muted-foreground cursor-pointer',
            )}
            {disabled}
            title="Work in a folder"
            aria-label="Work in a folder"
            onclick={(e) => e.stopPropagation()}>
            <FolderOpen class="size-4" />
        </Popover.Trigger>
        <Popover.Content align="start" class="w-64 p-1">
            <div class="text-muted-foreground px-2 py-1.5 text-xs">Work in a folder</div>
            {#each folders as folder (folder.rootId)}
                <button
                    type="button"
                    class="hover:bg-muted flex w-full cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm"
                    onclick={() => choose(folder)}>
                    <FolderOpen class="text-muted-foreground size-4 shrink-0" />
                    <span class="min-w-0 flex-1 truncate">{folder.label}</span>
                    {#if folder.rootId === selectedRootId}
                        <Check class="size-4 shrink-0" />
                    {/if}
                </button>
            {:else}
                <div class="text-muted-foreground px-2 py-1.5 text-sm">
                    {loading ? 'Loading…' : 'No folders yet.'}
                </div>
            {/each}
            <button
                type="button"
                class="hover:bg-muted flex w-full cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm"
                onclick={addFolder}>
                <FolderPlus class="text-muted-foreground size-4 shrink-0" />
                Add folder…
            </button>
        </Popover.Content>
    </Popover.Root>
{/if}

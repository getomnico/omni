<script lang="ts">
    import { FileText, Loader2, X } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    interface Props {
        filename?: string
        uploading?: boolean
        /** Local object URL of an attached image; shows a thumbnail instead of a file tile. */
        previewUrl?: string
        onRemove?: () => void
    }

    let { filename, uploading = false, previewUrl, onRemove }: Props = $props()
    let loading = $derived(uploading || filename === undefined)
    let extension = $derived(fileExtension(filename))

    function fileExtension(name: string | undefined): string | null {
        const dot = name?.lastIndexOf('.') ?? -1
        if (!name || dot <= 0 || dot === name.length - 1) return null
        return name.slice(dot + 1).toUpperCase()
    }
</script>

{#if previewUrl}
    <div
        class="border-input bg-muted relative size-16 shrink-0 overflow-hidden rounded-lg border"
        title={filename}>
        <img src={previewUrl} alt={filename ?? 'Attached image'} class="size-full object-cover" />
        {#if loading}
            <div class="bg-background/60 absolute inset-0 grid place-items-center">
                <Loader2 class="text-muted-foreground size-4 animate-spin" />
            </div>
        {/if}
        {#if onRemove}
            <button
                type="button"
                aria-label={filename ? `Remove ${filename}` : 'Remove image'}
                class="bg-background/80 text-muted-foreground hover:text-foreground border-input focus-visible:ring-ring absolute top-1 right-1 grid size-5 cursor-pointer place-items-center rounded-full border outline-none focus-visible:ring-2"
                onclick={onRemove}>
                <X class="size-3" />
            </button>
        {/if}
    </div>
{:else}
    <div
        class={cn(
            'border-input bg-muted relative flex h-16 w-52 shrink-0 items-center gap-2.5 rounded-lg border p-2',
            onRemove && 'pr-7',
        )}
        title={filename}>
        <div
            class="bg-background border-input text-muted-foreground grid size-10 shrink-0 place-items-center rounded-md border">
            {#if loading}
                <Loader2 class="size-4 animate-spin" />
            {:else}
                <FileText class="size-5" />
            {/if}
        </div>
        <div class="min-w-0 flex-1">
            <div class="truncate text-sm font-medium">{filename ?? 'Uploading…'}</div>
            {#if extension}
                <div class="text-muted-foreground text-xs">{extension}</div>
            {/if}
        </div>
        {#if onRemove}
            <button
                type="button"
                aria-label={filename ? `Remove ${filename}` : 'Remove file'}
                class="bg-background/80 text-muted-foreground hover:text-foreground border-input focus-visible:ring-ring absolute top-1 right-1 grid size-5 cursor-pointer place-items-center rounded-full border outline-none focus-visible:ring-2"
                onclick={onRemove}>
                <X class="size-3" />
            </button>
        {/if}
    </div>
{/if}

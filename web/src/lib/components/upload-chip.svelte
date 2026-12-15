<script lang="ts">
    import { Loader2, X } from '@lucide/svelte'
    import * as Tooltip from '$lib/components/ui/tooltip'

    interface Props {
        filename?: string
        uploading?: boolean
        /** Local object URL of an attached image; shows a thumbnail instead of the name. */
        previewUrl?: string
        onRemove?: () => void
    }

    let { filename, uploading = false, previewUrl, onRemove }: Props = $props()
    let loading = $derived(uploading || filename === undefined)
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
        class="bg-muted/80 border-primary/20 flex flex-row items-center justify-between rounded-lg border px-4 py-3 text-sm shadow-sm">
        <div class="flex min-w-0 items-center gap-2">
            {#if loading}
                <Loader2 class="text-muted-foreground size-4 shrink-0 animate-spin" />
            {/if}
            {#if filename}
                <Tooltip.Provider delayDuration={300}>
                    <Tooltip.Root>
                        <Tooltip.Trigger>
                            {#snippet child({ props })}
                                <div
                                    {...props}
                                    class="max-w-48 truncate pr-4 font-medium break-all">
                                    {filename}
                                </div>
                            {/snippet}
                        </Tooltip.Trigger>
                        <Tooltip.Content class="max-w-sm break-all">
                            {filename}
                        </Tooltip.Content>
                    </Tooltip.Root>
                </Tooltip.Provider>
            {/if}
        </div>
        {#if onRemove}
            <button
                aria-label="Remove"
                class="text-muted-foreground hover:text-foreground cursor-pointer"
                onclick={onRemove}>×</button>
        {/if}
    </div>
{/if}

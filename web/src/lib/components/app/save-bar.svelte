<script lang="ts">
    import type { Snippet } from 'svelte'
    import { Button } from '$lib/components/ui/button'

    interface Props {
        /** The bar renders only while the form has unsaved changes. */
        dirty: boolean
        saving?: boolean
        onDiscard: () => void
        /** Extra actions beside "Save changes", such as "Test connection". */
        actions?: Snippet
    }

    let { dirty, saving = false, onDiscard, actions }: Props = $props()
</script>

{#if dirty}
    <div
        data-slot="save-bar"
        role="region"
        aria-label="Unsaved changes"
        class="bg-popover border-border sticky bottom-4 z-10 mt-8 flex items-center justify-between gap-4 rounded-lg border px-4 py-3 shadow-sm">
        <span class="text-muted-foreground text-sm">Unsaved changes</span>
        <div class="flex items-center gap-2">
            {@render actions?.()}
            <Button type="button" variant="ghost" disabled={saving} onclick={onDiscard}
                >Discard</Button>
            <Button type="submit" loading={saving}>Save changes</Button>
        </div>
    </div>
{/if}

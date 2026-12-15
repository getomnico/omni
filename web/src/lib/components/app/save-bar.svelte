<script lang="ts">
    import type { Snippet } from 'svelte'
    import { Button } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'

    interface Props {
        /** The bar only appears while the form has unsaved edits. */
        dirty: boolean
        saving?: boolean
        onDiscard: () => void
        /** Submits the surrounding form when omitted. */
        onSave?: () => void
        /** Secondary actions that sit left of Discard, such as "Send test email". */
        extra?: Snippet
        class?: string
    }

    let { dirty, saving = false, onDiscard, onSave, extra, class: className }: Props = $props()
</script>

{#if dirty}
    <div
        data-slot="save-bar"
        role="region"
        aria-label="Unsaved changes"
        class={cn(
            'border-border bg-popover sticky bottom-4 z-10 mt-8 flex items-center justify-between gap-4 rounded-lg border px-4 py-3 shadow-sm',
            className,
        )}>
        <span class="text-sm font-medium">Unsaved changes</span>
        <div class="flex items-center gap-2">
            {#if extra}
                {@render extra()}
            {/if}
            <Button variant="ghost" onclick={onDiscard} disabled={saving}>Discard</Button>
            <Button type={onSave ? 'button' : 'submit'} onclick={onSave} loading={saving}>
                Save changes
            </Button>
        </div>
    </div>
{/if}

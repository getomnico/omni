<script lang="ts">
    import type { Snippet } from 'svelte'
    import { cn } from '$lib/utils'

    interface Props {
        label: string
        /** id of the control inside, so the label and messages attach to it. */
        id: string
        optional?: boolean
        help?: string
        error?: string
        class?: string
        children: Snippet<[{ describedBy: string | undefined; invalid: boolean }]>
    }

    let { label, id, optional = false, help, error, class: className, children }: Props = $props()

    const messageId = $derived(error || help ? `${id}-message` : undefined)
</script>

<div data-slot="field" class={cn('flex flex-col gap-1.5', className)}>
    <label for={id} class="text-sm font-medium">
        {label}
        {#if optional}
            <span class="text-muted-foreground font-normal">(optional)</span>
        {/if}
    </label>
    {@render children({ describedBy: messageId, invalid: Boolean(error) })}
    {#if error}
        <p id={messageId} class="text-danger-foreground text-sm">{error}</p>
    {:else if help}
        <p id={messageId} class="text-muted-foreground text-sm">{help}</p>
    {/if}
</div>

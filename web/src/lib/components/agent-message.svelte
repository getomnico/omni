<script lang="ts">
    import { MessageSquare } from '@lucide/svelte'
    import { cn } from '$lib/utils'

    type Props = {
        label: string
        text: string
        failed?: boolean
        error?: string | null
    }

    let { label, text, failed = false, error = null }: Props = $props()
</script>

<div class="not-prose my-1.5 text-sm" data-testid="agent-message">
    <div class="text-muted-foreground flex h-6 items-center gap-2 text-xs">
        <MessageSquare class="h-3.5 w-3.5 shrink-0" />
        <span class="truncate">{label}</span>
    </div>
    <div
        class={cn(
            'bg-muted/50 ml-[22px] rounded-lg px-3 py-2 text-[13px] whitespace-pre-wrap',
            failed && 'opacity-60',
        )}>
        {text}
    </div>
    {#if failed && error}
        <p class="text-destructive mt-1 ml-[22px] text-xs">{error}</p>
    {/if}
</div>

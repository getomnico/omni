<script lang="ts">
    import { cn } from '$lib/utils'
    import { localEditPreview } from '$lib/utils/local-edit'

    type Props = {
        toolName: string
        input: Record<string, unknown>
    }

    let { toolName, input }: Props = $props()

    let preview = $derived(localEditPreview(toolName, input))
</script>

{#if preview}
    <div class="mt-1.5">
        <div class="text-sm font-medium break-all">{preview.path}</div>
        <pre
            class="bg-muted mt-1.5 max-h-64 overflow-auto rounded-md py-1.5 text-xs leading-relaxed"
            data-testid="local-edit-diff">{#each preview.lines as line, index (index)}<span
                    class={cn(
                        'block px-2.5 break-words whitespace-pre-wrap',
                        line.kind === 'removed' && 'bg-red-500/15 text-red-700 dark:text-red-300',
                        line.kind === 'added' &&
                            'bg-green-500/15 text-green-700 dark:text-green-300',
                    )}>{line.kind === 'removed' ? '- ' : '+ '}{line.text}</span
                >{/each}</pre>
    </div>
{/if}

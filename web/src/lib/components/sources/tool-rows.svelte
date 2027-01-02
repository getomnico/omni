<script lang="ts">
    import { StatusBadge } from '$lib/components/app'
    import { cn } from '$lib/utils'

    interface Props {
        read: string[]
        write: string[]
        writesAllowed: boolean
    }

    let { read, write, writesAllowed }: Props = $props()
</script>

{#snippet row(label: string, tools: string[], off: boolean)}
    <div data-slot="tool-row" class="flex flex-wrap items-baseline gap-x-6 gap-y-1 py-4">
        <div class="flex w-32 shrink-0 items-center gap-2">
            <div class="text-sm font-medium">{label}</div>
            {#if off}
                <StatusBadge tone="neutral" label="Off" />
            {/if}
        </div>
        <ul class={cn('min-w-48 flex-1 text-sm leading-6', off && 'opacity-60')}>
            {#each tools as tool, index (index)}
                <li class="text-muted-foreground inline">
                    {tool}{#if index < tools.length - 1}<span aria-hidden="true">{' · '}</span>{/if}
                </li>
            {/each}
        </ul>
    </div>
{/snippet}

{#if read.length > 0}
    {@render row('Can read', read, false)}
{/if}
{#if write.length > 0}
    {@render row('Can change', write, !writesAllowed)}
{/if}

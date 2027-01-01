<script lang="ts">
    import { cn } from '$lib/utils'
    import type { FormElement } from '$lib/widgets/schema'
    import { summarizeResponse, type WidgetResponse } from '$lib/widgets/response'

    type Props = {
        response: WidgetResponse
        // Null when the widget that asked is no longer in this branch.
        form: FormElement | null
        queued: boolean
    }
    let { response, form, queued }: Props = $props()

    const VISIBLE_VALUES = 6

    let summary = $derived(summarizeResponse(response, form))
    let expanded = $state(false)
</script>

<div
    class={cn(
        queued ? 'bg-chat-queued-message/40' : 'bg-muted',
        'text-foreground flex w-fit max-w-full min-w-56 flex-col gap-3 rounded-xl px-4 py-3 text-sm break-words',
    )}>
    <div class="font-medium">{form?.title ?? 'Form answers'}</div>
    {#if summary.answered.length > 0}
        <dl class="flex flex-col gap-3">
            {#each summary.answered as row, i (i)}
                {@const visible = expanded ? row.values : row.values.slice(0, VISIBLE_VALUES)}
                <div>
                    <dt class="text-muted-foreground">{row.label}</dt>
                    {#each visible as value, v (v)}
                        <dd class="mt-0.5 whitespace-pre-wrap">{value}</dd>
                    {/each}
                    {#if visible.length < row.values.length}
                        <dd class="mt-0.5">
                            <button
                                type="button"
                                class="text-link cursor-pointer hover:underline"
                                onclick={() => (expanded = true)}>
                                Show {row.values.length - visible.length} more
                            </button>
                        </dd>
                    {/if}
                </div>
            {/each}
        </dl>
    {/if}
    {#if summary.blankCount > 0}
        <div class="text-muted-foreground">
            {summary.answered.length > 0 ? `${summary.blankCount} left blank` : 'Nothing filled in'}
        </div>
    {/if}
</div>

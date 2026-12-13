<script lang="ts">
    import { cn } from '$lib/utils'
    import type { FormElement } from '$lib/widgets/schema'
    import { displayFieldValue, type WidgetResponse } from '$lib/widgets/response'

    type Props = {
        response: WidgetResponse
        // Null when the widget that asked is no longer in this branch.
        form: FormElement | null
        queued: boolean
    }
    let { response, form, queued }: Props = $props()

    let rows = $derived(
        form
            ? form.fields.map((field) => ({
                  label: field.label,
                  value: displayFieldValue(field, response.values[field.id] ?? null),
              }))
            : Object.entries(response.values).map(([key, value]) => ({
                  label: key,
                  value: displayFieldValue(undefined, value),
              })),
    )
</script>

<div
    class={cn(
        queued ? 'bg-chat-queued-message/40' : 'bg-secondary',
        'text-secondary-foreground flex w-fit min-w-56 flex-col gap-2 rounded-2xl px-5 py-3.5 text-sm',
    )}>
    <div class="text-muted-foreground text-xs font-medium">
        {form?.title ?? 'Form answers'}
    </div>
    <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        {#each rows as row, i (i)}
            <dt class="text-muted-foreground">{row.label}</dt>
            <dd class="m-0 whitespace-pre-wrap">{row.value}</dd>
        {/each}
    </dl>
</div>

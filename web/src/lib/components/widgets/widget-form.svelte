<script lang="ts">
    import { Check } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { Label } from '$lib/components/ui/label'
    import { getWidgetHost } from '$lib/widgets/context'
    import type { FormElement, FormField } from '$lib/widgets/schema'
    import {
        formatWidgetResponse,
        initialFieldValue,
        isFieldEmpty,
        type FormValues,
    } from '$lib/widgets/response'
    import { hasLongOption } from '$lib/widgets/layout'
    import WidgetField from './widget-field.svelte'

    type Props = { element: FormElement; widgetId: string }
    let { element, widgetId }: Props = $props()

    const host = getWidgetHost()
    // These controls carry their label beside the box.
    const SELF_LABELLED: ReadonlySet<string> = new Set(['checkbox', 'switch'])

    // Side by side, two lists of different lengths leave a hole under the shorter one.
    function spansRow(field: FormField): boolean {
        if (field.type === 'text') return field.multiline
        if (field.type === 'radio' || field.type === 'checkboxes') {
            return hasLongOption(field.options)
        }
        return field.type === 'segmented' && field.options.length > 3
    }

    // Seeded once from the spec; the user's edits live here until submit.
    // svelte-ignore state_referenced_locally
    let values = $state<FormValues>(
        Object.fromEntries(element.fields.map((field) => [field.id, initialFieldValue(field)])),
    )
    let showErrors = $state(false)
    let sending = $state(false)

    let submitted = $derived(host?.responseFor(widgetId, element.id) ?? null)
    let missing = $derived(
        new Set(
            element.fields
                .filter((field) => field.required && isFieldEmpty(values[field.id] ?? null))
                .map((field) => field.id),
        ),
    )

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        if (!host || sending) return
        if (missing.size > 0) {
            showErrors = true
            return
        }
        sending = true
        try {
            await host.sendMessage(
                formatWidgetResponse({
                    widgetId,
                    formId: element.id,
                    values: $state.snapshot(values),
                }),
            )
        } finally {
            sending = false
        }
    }
</script>

{#if submitted}
    <div class="text-muted-foreground flex items-center gap-2 text-sm">
        <Check class="size-4" />
        {element.title ?? 'Form'} submitted
    </div>
{:else}
    <form class="flex flex-col gap-6" onsubmit={submit} novalidate>
        {#if element.title || element.description}
            <div>
                {#if element.title}<div class="text-base font-semibold">{element.title}</div>{/if}
                {#if element.description}
                    <div class="text-muted-foreground mt-1 text-sm">{element.description}</div>
                {/if}
            </div>
        {/if}
        <div class="grid gap-6 @lg:grid-cols-2">
            {#each element.fields as field (field.id)}
                {@const controlId = `${widgetId}-${element.id}-${field.id}`}
                {@const invalid = showErrors && missing.has(field.id)}
                <div class={spansRow(field) ? 'col-span-full' : 'min-w-0'}>
                    {#if !SELF_LABELLED.has(field.type)}
                        <Label
                            for={controlId}
                            id={`${controlId}-label`}
                            class="mb-2 block leading-5">
                            {field.label}{#if field.required}<span
                                    class="text-muted-foreground"
                                    aria-hidden="true">
                                    *</span
                                >{/if}
                        </Label>
                    {/if}
                    <WidgetField
                        {field}
                        bind:value={values[field.id]}
                        {controlId}
                        disabled={!host || sending}
                        {invalid} />
                    {#if invalid}
                        <div class="text-danger-foreground mt-1.5 text-sm">Required</div>
                    {:else if field.description}
                        <div class="text-muted-foreground mt-1.5 text-sm">{field.description}</div>
                    {/if}
                </div>
            {/each}
        </div>
        <div class="flex justify-end">
            <Button type="submit" class="cursor-pointer" disabled={!host || sending}>
                {element.submit_label}
            </Button>
        </div>
    </form>
{/if}

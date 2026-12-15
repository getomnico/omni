<script lang="ts">
    import { Button } from '$lib/components/ui/button/index.js'
    import { Input } from '$lib/components/ui/input/index.js'
    import { Switch } from '$lib/components/ui/switch/index.js'
    import { Textarea } from '$lib/components/ui/textarea/index.js'
    import { Field, InlineAlert, SettingRow, UnsavedChangesGuard } from '$lib/components/app'

    export interface SkillFormValues {
        name: string
        description: string
        instructions: string
        isPublic: boolean
    }

    interface Props {
        initial: SkillFormValues
        submitLabel: string
        cancelHref: string
        /** Resolves on success. Throw to show the message above the form. */
        onSubmit: (values: SkillFormValues) => Promise<void>
    }

    let { initial, submitLabel, cancelHref, onSubmit }: Props = $props()

    let name = $state(initial.name)
    let description = $state(initial.description)
    let instructions = $state(initial.instructions)
    let isPublic = $state(initial.isPublic)
    let touched = $state({ name: false, description: false, instructions: false })
    let submitted = $state(false)
    let saving = $state(false)
    let failure = $state<string | null>(null)

    const dirty = $derived(
        name !== initial.name ||
            description !== initial.description ||
            instructions !== initial.instructions ||
            isPublic !== initial.isPublic,
    )

    const errors = $derived({
        name: name.trim() ? undefined : 'Enter a name for the skill.',
        description: description.trim() ? undefined : 'Describe what the skill does.',
        instructions: instructions.trim()
            ? undefined
            : 'Write the instructions Omni should follow.',
    })

    function shown(field: keyof typeof errors): string | undefined {
        return touched[field] || submitted ? errors[field] : undefined
    }

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        submitted = true
        if (errors.name || errors.description || errors.instructions) return
        saving = true
        failure = null
        try {
            await onSubmit({
                name: name.trim(),
                description: description.trim(),
                instructions: instructions.trim(),
                isPublic,
            })
        } catch (error) {
            failure = error instanceof Error ? error.message : String(error)
        } finally {
            saving = false
        }
    }
</script>

<!-- A successful save navigates away while still saving, so the guard stands down then. -->
<UnsavedChangesGuard {dirty} bypass={saving} />

<form onsubmit={submit} class="flex flex-col gap-4" novalidate>
    {#if failure}
        <InlineAlert tone="danger" title="Couldn't save the skill" description={failure} />
    {/if}

    <Field label="Name" id="skill-name" error={shown('name')}>
        {#snippet children({ describedBy, invalid })}
            <Input
                id="skill-name"
                bind:value={name}
                placeholder="Weekly status report"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onblur={() => (touched.name = true)} />
        {/snippet}
    </Field>

    <Field
        label="Description"
        id="skill-description"
        help="Omni reads this to decide when to use the skill."
        error={shown('description')}>
        {#snippet children({ describedBy, invalid })}
            <Input
                id="skill-description"
                bind:value={description}
                maxlength={500}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onblur={() => (touched.description = true)} />
        {/snippet}
    </Field>

    <Field label="Instructions" id="skill-instructions" error={shown('instructions')}>
        {#snippet children({ describedBy, invalid })}
            <Textarea
                id="skill-instructions"
                bind:value={instructions}
                class="field-sizing-content min-h-64 resize-none font-mono"
                placeholder="Describe the task, what tools to use, and how to format the response."
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onblur={() => (touched.instructions = true)} />
        {/snippet}
    </Field>

    <SettingRow
        label="Share with everyone"
        description="Adds the skill to the public library."
        for="skill-public">
        <Switch id="skill-public" bind:checked={isPublic} />
    </SettingRow>

    <div class="mt-2 flex justify-end gap-2">
        <Button variant="outline" href={cancelHref}>Cancel</Button>
        <Button type="submit" loading={saving}>{submitLabel}</Button>
    </div>
</form>

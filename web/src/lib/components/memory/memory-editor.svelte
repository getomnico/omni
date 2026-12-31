<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import * as Select from '$lib/components/ui/select'
    import * as ToggleGroup from '$lib/components/ui/toggle-group'
    import { Input } from '$lib/components/ui/input'
    import { Textarea } from '$lib/components/ui/textarea'
    import { Field, InlineAlert } from '$lib/components/app'
    import {
        MEMORY_CONTENT_MAX_CHARS,
        MEMORY_SUBJECT_MAX_CHARS,
        PERSONAL_MEMORY_FILTER,
        type Memory,
        type MemoryKind,
    } from '$lib/types/memory'
    import { responseErrorMessage } from '$lib/utils/response-error'

    interface Props {
        /** The entry being edited, or null for a new one. */
        memory: Memory | null
        projects: { id: string; name: string }[]
        /** Project a new entry belongs to; null lets the user choose when there are projects. */
        fixedProjectId: string | null
        onClose: () => void
        onSaved: () => void
    }

    let { memory, projects, fixedProjectId, onClose, onSaved }: Props = $props()

    // The editor is mounted afresh for every entry, so the fields only need initial values.
    let kind = $state<MemoryKind>(memory?.kind ?? 'note')
    let subject = $state(memory?.subject ?? '')
    let content = $state(memory?.content ?? '')
    let project = $state(fixedProjectId ?? PERSONAL_MEMORY_FILTER)
    let saving = $state(false)
    let error = $state<string | null>(null)

    const maxChars = $derived(MEMORY_CONTENT_MAX_CHARS[kind])
    const tooLong = $derived(content.trim().length > maxChars)
    const projectLabel = $derived(
        projects.find((p) => p.id === project)?.name ?? 'Not in a project',
    )

    async function save(event: SubmitEvent) {
        event.preventDefault()
        if (!subject.trim() || !content.trim()) {
            error = 'Add a subject and the text to remember.'
            return
        }
        if (tooLong) {
            error = `Keep it under ${maxChars} characters.`
            return
        }
        saving = true
        error = null
        const fields = { kind, subject, content }
        try {
            const response = memory
                ? await fetch(`/api/memories/${memory.id}`, {
                      method: 'PUT',
                      headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify(fields),
                  })
                : await fetch('/api/memories', {
                      method: 'POST',
                      headers: { 'Content-Type': 'application/json' },
                      body: JSON.stringify({
                          ...fields,
                          projectId: project === PERSONAL_MEMORY_FILTER ? null : project,
                      }),
                  })
            if (response.ok) onSaved()
            else error = await responseErrorMessage(response, "Couldn't save the memory")
        } catch {
            error = "Couldn't reach the server. Try again."
        } finally {
            saving = false
        }
    }
</script>

<Dialog.Root
    open
    onOpenChange={(open) => {
        if (!open) onClose()
    }}>
    <Dialog.Content class="sm:max-w-lg">
        <Dialog.Header>
            <Dialog.Title>{memory ? 'Edit memory' : 'Add memory'}</Dialog.Title>
        </Dialog.Header>
        <form class="space-y-4" onsubmit={save} novalidate>
            {#if error}
                <InlineAlert tone="danger" title="Couldn't save" description={error} />
            {/if}
            <Field label="Subject" id="memory-subject">
                <Input
                    id="memory-subject"
                    bind:value={subject}
                    maxlength={MEMORY_SUBJECT_MAX_CHARS}
                    autocomplete="off"
                    placeholder="How I like reports" />
            </Field>
            <Field
                label="Text"
                id="memory-content"
                help={`${content.trim().length} of ${maxChars} characters`}
                error={tooLong ? `Keep it under ${maxChars} characters.` : undefined}>
                {#snippet children({ describedBy, invalid })}
                    <Textarea
                        id="memory-content"
                        bind:value={content}
                        rows={5}
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field
                label="Type"
                id="memory-kind"
                help={kind === 'core'
                    ? 'Omni reads this at the start of every chat.'
                    : 'Omni looks this up when it needs it.'}>
                <ToggleGroup.Root
                    id="memory-kind"
                    type="single"
                    value={kind}
                    onValueChange={(value) => {
                        if (value === 'core' || value === 'note') kind = value
                    }}
                    aria-label="Type">
                    <ToggleGroup.Item value="core" class="flex-none cursor-pointer px-3">
                        Always remembered
                    </ToggleGroup.Item>
                    <ToggleGroup.Item value="note" class="flex-none cursor-pointer px-3">
                        Note
                    </ToggleGroup.Item>
                </ToggleGroup.Root>
            </Field>
            {#if !memory && !fixedProjectId && projects.length > 0}
                <Field label="Project" id="memory-project">
                    <Select.Root type="single" bind:value={project}>
                        <Select.Trigger id="memory-project" class="w-full cursor-pointer">
                            {projectLabel}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value={PERSONAL_MEMORY_FILTER}>
                                Not in a project
                            </Select.Item>
                            {#each projects as option (option.id)}
                                <Select.Item value={option.id}>{option.name}</Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </Field>
            {/if}
            <Dialog.Footer>
                <Button variant="outline" class="cursor-pointer" onclick={onClose}>Cancel</Button>
                <Button type="submit" class="cursor-pointer" loading={saving}>
                    {memory ? 'Save changes' : 'Add memory'}
                </Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

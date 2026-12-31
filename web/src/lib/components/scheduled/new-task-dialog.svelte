<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { invalidate } from '$app/navigation'
    import { Field, InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import { Input } from '$lib/components/ui/input'
    import { Textarea } from '$lib/components/ui/textarea'
    import { newScheduleFields, scheduleRequest } from '$lib/utils/task-schedule'
    import { createTask } from './requests'
    import ScheduleInputs from './schedule-inputs.svelte'

    interface Props {
        open: boolean
        timezone: string
    }

    let { open = $bindable(), timezone }: Props = $props()

    let name = $state('')
    let instructions = $state('')
    let schedule = $state(newScheduleFields(timezone))
    let submitted = $state(false)
    let saving = $state(false)
    let failure = $state<string | null>(null)

    const nameError = $derived(submitted && !name.trim() ? 'Give the task a name.' : undefined)
    const instructionsError = $derived(
        submitted && !instructions.trim() ? 'Say what Omni should do.' : undefined,
    )

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        submitted = true
        if (!name.trim() || !instructions.trim()) return
        saving = true
        failure = null
        try {
            await createTask({ name, instructions, schedule: scheduleRequest(schedule) })
            await invalidate('app:scheduled')
            open = false
            toast.success('Task scheduled')
        } catch (error) {
            failure = error instanceof Error ? error.message : String(error)
        } finally {
            saving = false
        }
    }

    function reset() {
        name = ''
        instructions = ''
        schedule = newScheduleFields(timezone)
        submitted = false
        failure = null
    }
</script>

<Dialog.Root
    bind:open
    onOpenChangeComplete={(isOpen) => {
        if (!isOpen) reset()
    }}>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>New task</Dialog.Title>
            <Dialog.Description>
                Omni starts a chat with these instructions each time.
            </Dialog.Description>
        </Dialog.Header>
        <form onsubmit={submit} class="flex flex-col gap-4">
            {#if failure}
                <InlineAlert
                    tone="danger"
                    title="Couldn't schedule the task"
                    description={failure} />
            {/if}
            <Field label="Name" id="task-name" error={nameError}>
                {#snippet children({ describedBy, invalid })}
                    <Input
                        id="task-name"
                        bind:value={name}
                        maxlength={100}
                        placeholder="Morning brief"
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <Field label="What should Omni do?" id="task-instructions" error={instructionsError}>
                {#snippet children({ describedBy, invalid })}
                    <Textarea
                        id="task-instructions"
                        bind:value={instructions}
                        class="field-sizing-content max-h-64 min-h-24 resize-none"
                        placeholder="Go through my calendar and unread email. Tell me what to prepare for today."
                        aria-describedby={describedBy}
                        aria-invalid={invalid} />
                {/snippet}
            </Field>
            <ScheduleInputs bind:fields={schedule} idPrefix="task" />
            <Dialog.Footer>
                <Button
                    variant="outline"
                    class="cursor-pointer"
                    disabled={saving}
                    onclick={() => (open = false)}>Cancel</Button>
                <Button type="submit" class="cursor-pointer" loading={saving}>Schedule task</Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

<script lang="ts">
    import { InlineAlert } from '$lib/components/app'
    import { Button } from '$lib/components/ui/button'
    import * as Dialog from '$lib/components/ui/dialog'
    import type { TaskSchedule } from '$lib/types/scheduled-task'
    import { scheduleFields, scheduleRequest, type ScheduleRequest } from '$lib/utils/task-schedule'
    import ScheduleInputs from './schedule-inputs.svelte'

    interface Props {
        open: boolean
        schedule: TaskSchedule
        /** Throw to keep the dialog open and show the message. */
        onSave: (schedule: ScheduleRequest) => Promise<void>
    }

    let { open = $bindable(), schedule, onSave }: Props = $props()

    // The parent creates the dialog each time it opens, so this starts from the saved schedule.
    let fields = $state(scheduleFields(schedule))
    let saving = $state(false)
    let failure = $state<string | null>(null)

    async function submit(event: SubmitEvent) {
        event.preventDefault()
        saving = true
        failure = null
        try {
            await onSave(scheduleRequest(fields))
            open = false
        } catch (error) {
            failure = error instanceof Error ? error.message : String(error)
        } finally {
            saving = false
        }
    }
</script>

<Dialog.Root bind:open>
    <Dialog.Content>
        <Dialog.Header>
            <Dialog.Title>Change schedule</Dialog.Title>
        </Dialog.Header>
        <form onsubmit={submit} class="flex flex-col gap-4">
            {#if failure}
                <InlineAlert
                    tone="danger"
                    title="Couldn't change the schedule"
                    description={failure} />
            {/if}
            <ScheduleInputs bind:fields idPrefix="edit" />
            <Dialog.Footer>
                <Button
                    variant="outline"
                    class="cursor-pointer"
                    disabled={saving}
                    onclick={() => (open = false)}>Cancel</Button>
                <Button type="submit" class="cursor-pointer" loading={saving}>Save</Button>
            </Dialog.Footer>
        </form>
    </Dialog.Content>
</Dialog.Root>

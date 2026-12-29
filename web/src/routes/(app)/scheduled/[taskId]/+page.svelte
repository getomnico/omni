<script lang="ts">
    import { toast } from 'svelte-sonner'
    import { Clock, MoreHorizontal, Pause, Trash2 } from '@lucide/svelte'
    import { goto, invalidate } from '$app/navigation'
    import { resolve } from '$app/paths'
    import {
        ConfirmDialog,
        EmptyState,
        Field,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        SettingRow,
        SettingRows,
        StatusBadge,
    } from '$lib/components/app'
    import EditScheduleDialog from '$lib/components/scheduled/edit-schedule-dialog.svelte'
    import {
        changeTask,
        deleteTask,
        runTaskNow,
        type TaskChangesRequest,
    } from '$lib/components/scheduled/requests'
    import { Button } from '$lib/components/ui/button'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import { Textarea } from '$lib/components/ui/textarea'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import type { EmailWhen, ScheduledTaskRunRow } from '$lib/types/scheduled-task'
    import { formatProviderName } from '$lib/utils/providers'
    import {
        describeNextRun,
        describeRunTime,
        describeSchedule,
        timeZoneName,
    } from '$lib/utils/task-schedule'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    const AUTO = 'auto'
    const EMAIL_LABELS: Record<EmailWhen, string> = {
        attention: 'If it fails or needs me',
        every_run: 'After every run',
        never: 'Never',
    }

    const task = $derived(data.task)
    const timezone = $derived(task.schedule.timezone)
    const finished = $derived(task.status === 'active' && task.nextRunAt === null)
    const isGoing = $derived(
        data.runs.some((run) => run.status === 'queued' || run.status === 'running'),
    )
    const summary = $derived(
        [
            describeSchedule(task.schedule),
            ...(data.enabled &&
            task.status === 'active' &&
            task.nextRunAt &&
            task.schedule.cron !== null
                ? [describeNextRun(task.nextRunAt, timezone)]
                : []),
        ].join(' · '),
    )

    const automatic = $derived(data.autoAvailable ? 'Auto' : 'Workspace default')
    const modelLabel = $derived(
        data.models.find((model) => model.id === task.modelId)?.displayName ?? automatic,
    )
    const providers = $derived([...new Set(data.models.map((model) => model.providerType))])

    let editing = $state(false)
    let name = $state('')
    let instructions = $state('')
    let submitted = $state(false)
    let saving = $state(false)
    let failure = $state<string | null>(null)
    let editingSchedule = $state(false)
    let confirmingDelete = $state(false)

    async function change(changes: TaskChangesRequest) {
        await changeTask(task.id, changes)
        await invalidate('app:scheduled')
    }

    async function attempt(action: () => Promise<void>, done: string) {
        try {
            await action()
            toast.success(done)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : String(error))
        }
    }

    const resume = () => attempt(() => change({ status: 'active' }), 'Task resumed')
    const pause = () => attempt(() => change({ status: 'paused' }), 'Task paused')

    function startEditing() {
        name = task.name
        instructions = task.instructions
        submitted = false
        failure = null
        editing = true
    }

    async function saveText(event: SubmitEvent) {
        event.preventDefault()
        submitted = true
        if (!name.trim() || !instructions.trim()) return
        saving = true
        failure = null
        try {
            await change({ name, instructions })
            editing = false
            toast.success('Saved')
        } catch (error) {
            failure = error instanceof Error ? error.message : String(error)
        } finally {
            saving = false
        }
    }

    async function run() {
        await runTaskNow(task.id)
        await invalidate('app:scheduled')
    }

    async function confirmDelete() {
        await deleteTask(task.id)
        toast.success('Task deleted')
        await goto(resolve('/scheduled'))
    }

    function runMeta(run: ScheduledTaskRunRow): string {
        switch (run.status) {
            case 'queued':
                return run.error ? 'The last try failed. Omni will try again.' : 'About to start'
            case 'running':
                return 'Omni is working on it'
            case 'failed':
                return run.error ?? 'It failed without saying why.'
            case 'skipped':
                return 'The run before it was still going, or the task was paused.'
            case 'missed':
                return "Omni wasn't running at the time."
            case 'expired':
                return "You didn't answer before the next run."
            case 'stopped':
                return run.preview ?? 'You stopped it.'
            case 'waiting':
                return run.preview ?? 'Omni is waiting for your answer.'
            case 'completed':
                return run.preview ?? 'Finished without a written answer'
        }
    }
</script>

<svelte:head><title>{task.name} - Scheduled - Omni</title></svelte:head>

<PageContainer width="narrow">
    <PageHeader
        title={task.name}
        description={summary}
        backHref={resolve('/scheduled')}
        backLabel="Scheduled">
        {#snippet status()}
            {#if task.status === 'paused'}
                <StatusBadge tone="neutral" label="Paused" />
            {:else if finished}
                <StatusBadge tone="neutral" label="Finished" />
            {/if}
        {/snippet}
        {#snippet actions()}
            <Button
                variant="outline"
                class="cursor-pointer"
                disabled={!data.enabled || isGoing}
                onclick={() => attempt(run, 'Run started')}>Run now</Button>
            {#if task.status === 'paused'}
                <Button variant="outline" class="cursor-pointer max-sm:hidden" onclick={resume}
                    >Resume</Button>
            {:else if !finished}
                <Button variant="outline" class="cursor-pointer max-sm:hidden" onclick={pause}
                    >Pause</Button>
            {/if}
            <DropdownMenu.Root>
                <DropdownMenu.Trigger>
                    {#snippet child({ props })}
                        <Button
                            variant="ghost"
                            size="icon"
                            class="cursor-pointer"
                            aria-label="More actions"
                            {...props}>
                            <MoreHorizontal />
                        </Button>
                    {/snippet}
                </DropdownMenu.Trigger>
                <DropdownMenu.Content align="end">
                    {#if task.status === 'paused'}
                        <DropdownMenu.Item class="sm:hidden" onclick={resume}>
                            <Clock /> Resume
                        </DropdownMenu.Item>
                    {:else if !finished}
                        <DropdownMenu.Item class="sm:hidden" onclick={pause}>
                            <Pause /> Pause
                        </DropdownMenu.Item>
                    {/if}
                    <DropdownMenu.Item
                        variant="destructive"
                        onclick={() => (confirmingDelete = true)}>
                        <Trash2 /> Delete
                    </DropdownMenu.Item>
                </DropdownMenu.Content>
            </DropdownMenu.Root>
        {/snippet}
    </PageHeader>

    <div class="space-y-10">
        {#if !data.enabled}
            <InlineAlert
                tone="info"
                title="Scheduled tasks are turned off"
                description="An admin turned them off for everyone. This task is kept, but it doesn't run." />
        {/if}

        <Section title="Instructions">
            {#snippet action()}
                {#if !editing}
                    <Button
                        variant="outline"
                        size="sm"
                        class="cursor-pointer"
                        onclick={startEditing}>Edit</Button>
                {/if}
            {/snippet}
            {#if editing}
                <form onsubmit={saveText} class="flex flex-col gap-4">
                    {#if failure}
                        <InlineAlert
                            tone="danger"
                            title="Couldn't save the task"
                            description={failure} />
                    {/if}
                    <Field
                        label="Name"
                        id="edit-name"
                        error={submitted && !name.trim() ? 'Give the task a name.' : undefined}>
                        {#snippet children({ describedBy, invalid })}
                            <Input
                                id="edit-name"
                                bind:value={name}
                                maxlength={100}
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                    <Field
                        label="What should Omni do?"
                        id="edit-instructions"
                        error={submitted && !instructions.trim()
                            ? 'Say what Omni should do.'
                            : undefined}>
                        {#snippet children({ describedBy, invalid })}
                            <Textarea
                                id="edit-instructions"
                                bind:value={instructions}
                                class="field-sizing-content min-h-24 resize-none"
                                aria-describedby={describedBy}
                                aria-invalid={invalid} />
                        {/snippet}
                    </Field>
                    <div class="flex justify-end gap-2">
                        <Button
                            variant="outline"
                            class="cursor-pointer"
                            disabled={saving}
                            onclick={() => (editing = false)}>Cancel</Button>
                        <Button type="submit" class="cursor-pointer" loading={saving}>Save</Button>
                    </div>
                </form>
            {:else}
                <p class="text-sm break-words whitespace-pre-wrap">{task.instructions}</p>
            {/if}
        </Section>

        <Section title="Runs">
            {#if data.runs.length === 0}
                <EmptyState
                    size="inline"
                    title="No runs yet"
                    description="Each run opens as a chat, so you can ask Omni about the result." />
            {:else}
                <List label="Runs">
                    {#each data.runs as run (run.id)}
                        <ListRow
                            title={describeRunTime(run.scheduledFor, timezone)}
                            meta={runMeta(run)}
                            href={run.chatId && run.status !== 'queued'
                                ? resolve(`/chat/${run.chatId}`)
                                : undefined}>
                            {#snippet status()}
                                {#if run.status === 'queued' || run.status === 'running'}
                                    <StatusBadge
                                        tone="info"
                                        label={run.error ? 'Trying again' : 'Running'}
                                        spinning />
                                {:else if run.status === 'waiting'}
                                    <StatusBadge tone="warning" label="Needs you" />
                                {:else if run.status === 'failed'}
                                    <StatusBadge tone="danger" label="Failed" />
                                {:else if run.status === 'missed'}
                                    <StatusBadge tone="neutral" label="Missed" />
                                {:else if run.status === 'skipped'}
                                    <StatusBadge tone="neutral" label="Skipped" />
                                {:else if run.status === 'expired'}
                                    <StatusBadge tone="neutral" label="Not answered" />
                                {:else if run.status === 'stopped'}
                                    <StatusBadge tone="neutral" label="Stopped" />
                                {:else if run.chatId && chatActivity.unread.has(run.chatId)}
                                    <StatusBadge tone="neutral" label="New result" />
                                {/if}
                            {/snippet}
                        </ListRow>
                    {/each}
                </List>
            {/if}
        </Section>

        <Section title="Settings">
            <SettingRows>
                <SettingRow label="Schedule" description={timeZoneName(timezone)}>
                    <Button
                        variant="outline"
                        size="sm"
                        class="cursor-pointer"
                        onclick={() => (editingSchedule = true)}>
                        {describeSchedule(task.schedule)}
                    </Button>
                </SettingRow>
                <SettingRow
                    label="Model"
                    for="task-model"
                    description={data.autoAvailable
                        ? 'Auto picks one for each run.'
                        : 'The model each run uses.'}>
                    <Select.Root
                        type="single"
                        value={task.modelId ?? AUTO}
                        onValueChange={(value) =>
                            attempt(
                                () => change({ modelId: value === AUTO ? null : value }),
                                'Saved',
                            )}>
                        <Select.Trigger id="task-model" class="cursor-pointer">
                            {modelLabel}
                        </Select.Trigger>
                        <Select.Content align="end">
                            <Select.Item value={AUTO}>{automatic}</Select.Item>
                            {#each providers as provider (provider)}
                                <Select.Group>
                                    <Select.GroupHeading>
                                        {formatProviderName(provider)}
                                    </Select.GroupHeading>
                                    {#each data.models.filter((m) => m.providerType === provider) as model (model.id)}
                                        <Select.Item value={model.id}>
                                            {model.displayName}
                                        </Select.Item>
                                    {/each}
                                </Select.Group>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </SettingRow>
                <SettingRow
                    label="Email me"
                    for="task-email"
                    description={data.canEmail
                        ? `Sent to ${data.user.email}`
                        : "Email isn't set up in this workspace."}>
                    <Select.Root
                        type="single"
                        value={task.emailWhen}
                        disabled={!data.canEmail}
                        onValueChange={(value) =>
                            attempt(() => change({ emailWhen: value as EmailWhen }), 'Saved')}>
                        <Select.Trigger id="task-email" class="cursor-pointer">
                            {EMAIL_LABELS[task.emailWhen]}
                        </Select.Trigger>
                        <Select.Content align="end">
                            {#each Object.entries(EMAIL_LABELS) as [value, label] (value)}
                                <Select.Item {value}>{label}</Select.Item>
                            {/each}
                        </Select.Content>
                    </Select.Root>
                </SettingRow>
            </SettingRows>
        </Section>
    </div>
</PageContainer>

{#if editingSchedule}
    <EditScheduleDialog
        bind:open={editingSchedule}
        schedule={task.schedule}
        onSave={async (schedule) => {
            await change({ schedule })
            toast.success('Saved')
        }} />
{/if}

<ConfirmDialog
    bind:open={confirmingDelete}
    title={`Delete task "${task.name}"?`}
    description="It stops running, and its past runs leave this page. This can't be undone."
    confirmLabel="Delete task"
    errorTitle="Couldn't delete the task"
    destructive
    onConfirm={confirmDelete} />

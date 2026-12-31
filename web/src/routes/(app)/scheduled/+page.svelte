<script lang="ts">
    import { onMount } from 'svelte'
    import { toast } from 'svelte-sonner'
    import { Clock, MoreHorizontal, Pause, Play, Plus, Trash2 } from '@lucide/svelte'
    import { invalidate } from '$app/navigation'
    import { resolve } from '$app/paths'
    import {
        ConfirmDialog,
        EmptyState,
        InlineAlert,
        List,
        ListRow,
        PageContainer,
        PageHeader,
        Section,
        StatusBadge,
    } from '$lib/components/app'
    import NewTaskDialog from '$lib/components/scheduled/new-task-dialog.svelte'
    import { changeTask, deleteTask, runTaskNow } from '$lib/components/scheduled/requests'
    import { Button } from '$lib/components/ui/button'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import type { ScheduledTaskSummary } from '$lib/types/scheduled-task'
    import { describeNextRun, describeSchedule, describeWaiting } from '$lib/utils/task-schedule'
    import type { PageData } from './$types.js'

    let { data }: { data: PageData } = $props()

    let creating = $state(false)
    let confirmingDelete = $state(false)
    let deleting = $state<ScheduledTaskSummary | null>(null)
    let browserTimezone = $state<string | null>(null)
    onMount(() => (browserTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone))
    const timezone = $derived(data.user.configuration.timezone ?? browserTimezone)

    const groups = $derived(
        [
            {
                title: 'Active',
                tasks: data.tasks.filter((t) => t.status === 'active' && t.nextRunAt !== null),
            },
            { title: 'Paused', tasks: data.tasks.filter((t) => t.status === 'paused') },
            {
                title: 'Finished',
                tasks: data.tasks.filter((t) => t.status === 'active' && t.nextRunAt === null),
            },
        ].filter((group) => group.tasks.length > 0),
    )

    function meta(task: ScheduledTaskSummary): string {
        const facts = [describeSchedule(task.schedule)]
        const { timezone } = task.schedule
        if (task.waitingRun) {
            facts.push(describeWaiting(task.waitingRun.scheduledFor, timezone))
        } else if (
            data.enabled &&
            task.status === 'active' &&
            task.nextRunAt &&
            task.schedule.cron !== null
        ) {
            facts.push(describeNextRun(task.nextRunAt, timezone))
        }
        return facts.join(' · ')
    }

    const isGoing = (task: ScheduledTaskSummary) =>
        task.latestRun?.status === 'queued' || task.latestRun?.status === 'running'

    async function attempt(change: () => Promise<void>, done: string) {
        try {
            await change()
            await invalidate('app:scheduled')
            toast.success(done)
        } catch (error) {
            toast.error(error instanceof Error ? error.message : String(error))
        }
    }

    async function confirmDelete() {
        if (!deleting) return
        await deleteTask(deleting.id)
        await invalidate('app:scheduled')
        toast.success('Task deleted')
    }
</script>

<svelte:head><title>Scheduled - Omni</title></svelte:head>

{#snippet newTask()}
    <Button class="cursor-pointer" onclick={() => (creating = true)}><Plus /> New task</Button>
{/snippet}

<PageContainer>
    <PageHeader
        title="Scheduled"
        description="Tasks Omni runs for you at set times, using your own access."
        actions={data.enabled && data.tasks.length > 0 ? newTask : undefined} />

    {#if !data.enabled}
        <InlineAlert
            tone="info"
            title="Scheduled tasks are turned off"
            description="An admin turned them off for everyone. Your tasks are kept, but they don't run." />
    {/if}

    {#if data.tasks.length === 0 && data.enabled}
        <EmptyState
            icon={Clock}
            title="Have Omni do things on a schedule"
            description="Set up something like a brief every weekday morning, and find the results here."
            action={newTask} />
    {:else}
        <div class={['space-y-10', !data.enabled && 'mt-6']}>
            {#each groups as group (group.title)}
                <Section title={group.title}>
                    <List label={group.title}>
                        {#each group.tasks as task (task.id)}
                            <ListRow
                                title={task.name}
                                meta={meta(task)}
                                muted={task.status === 'paused'}
                                href={resolve(`/scheduled/${task.id}`)}>
                                {#snippet icon()}
                                    <Clock class="text-muted-foreground size-5" />
                                {/snippet}
                                {#snippet status()}
                                    {#if isGoing(task)}
                                        <StatusBadge
                                            tone="info"
                                            label={task.latestRun?.error
                                                ? 'Trying again'
                                                : 'Running'}
                                            spinning />
                                    {:else if task.waitingRun}
                                        <StatusBadge tone="warning" label="Needs you" />
                                    {:else if task.latestRun?.status === 'failed'}
                                        <StatusBadge tone="danger" label="Failed" />
                                    {:else if chatActivity.hasUnreadRun(task.id)}
                                        <StatusBadge tone="neutral" label="New result" />
                                    {/if}
                                {/snippet}
                                {#snippet trailing()}
                                    <DropdownMenu.Root>
                                        <DropdownMenu.Trigger>
                                            {#snippet child({ props })}
                                                <Button
                                                    variant="ghost"
                                                    size="icon-sm"
                                                    class="cursor-pointer"
                                                    aria-label={`Actions for ${task.name}`}
                                                    {...props}>
                                                    <MoreHorizontal />
                                                </Button>
                                            {/snippet}
                                        </DropdownMenu.Trigger>
                                        <DropdownMenu.Content align="end">
                                            <DropdownMenu.Item
                                                disabled={!data.enabled || isGoing(task)}
                                                onclick={() =>
                                                    attempt(
                                                        () => runTaskNow(task.id),
                                                        'Run started',
                                                    )}>
                                                <Play /> Run now
                                            </DropdownMenu.Item>
                                            {#if task.status === 'paused'}
                                                <DropdownMenu.Item
                                                    onclick={() =>
                                                        attempt(
                                                            () =>
                                                                changeTask(task.id, {
                                                                    status: 'active',
                                                                }),
                                                            'Task resumed',
                                                        )}>
                                                    <Clock /> Resume
                                                </DropdownMenu.Item>
                                            {:else if task.nextRunAt !== null}
                                                <DropdownMenu.Item
                                                    onclick={() =>
                                                        attempt(
                                                            () =>
                                                                changeTask(task.id, {
                                                                    status: 'paused',
                                                                }),
                                                            'Task paused',
                                                        )}>
                                                    <Pause /> Pause
                                                </DropdownMenu.Item>
                                            {/if}
                                            <DropdownMenu.Item
                                                variant="destructive"
                                                onclick={() => {
                                                    deleting = task
                                                    confirmingDelete = true
                                                }}>
                                                <Trash2 /> Delete
                                            </DropdownMenu.Item>
                                        </DropdownMenu.Content>
                                    </DropdownMenu.Root>
                                {/snippet}
                            </ListRow>
                        {/each}
                    </List>
                </Section>
            {/each}
        </div>
    {/if}
</PageContainer>

{#if timezone}
    <NewTaskDialog bind:open={creating} {timezone} />
{/if}

<ConfirmDialog
    bind:open={confirmingDelete}
    title={`Delete task "${deleting?.name ?? ''}"?`}
    description="It stops running, and its past runs leave this page. This can't be undone."
    confirmLabel="Delete task"
    errorTitle="Couldn't delete the task"
    destructive
    onConfirm={confirmDelete} />

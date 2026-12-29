<script lang="ts">
    import { Field } from '$lib/components/app'
    import TimezoneSelect from '$lib/components/timezone-select.svelte'
    import { Input } from '$lib/components/ui/input'
    import * as Select from '$lib/components/ui/select'
    import {
        dayOfMonthOptions,
        describeSchedule,
        FREQUENCY_LABELS,
        WEEKDAYS,
        type Frequency,
        type ScheduleFields,
    } from '$lib/utils/task-schedule'

    interface Props {
        fields: ScheduleFields
        idPrefix: string
    }

    let { fields = $bindable(), idPrefix }: Props = $props()

    const monthDays = dayOfMonthOptions()
    // A schedule the form can't express stays on offer, so that opening it doesn't lose it.
    const wasCustom = fields.frequency === 'custom'
    const frequencies = (Object.keys(FREQUENCY_LABELS) as Frequency[]).filter(
        (frequency) => frequency !== 'custom' || wasCustom,
    )
    const customLabel = $derived(
        fields.cron === null
            ? FREQUENCY_LABELS.custom
            : describeSchedule({ cron: fields.cron, runAt: null, timezone: fields.timezone }),
    )
    const label = (frequency: Frequency) =>
        frequency === 'custom' ? customLabel : FREQUENCY_LABELS[frequency]
    const hasTime = $derived(fields.frequency !== 'hourly' && fields.frequency !== 'custom')
</script>

<div class="grid gap-4 sm:grid-cols-2">
    <Field label="How often" id="{idPrefix}-frequency">
        <Select.Root type="single" bind:value={fields.frequency}>
            <Select.Trigger id="{idPrefix}-frequency" class="w-full cursor-pointer">
                <span class="truncate">{label(fields.frequency)}</span>
            </Select.Trigger>
            <Select.Content>
                {#each frequencies as frequency (frequency)}
                    <Select.Item value={frequency}>{label(frequency)}</Select.Item>
                {/each}
            </Select.Content>
        </Select.Root>
    </Field>

    {#if fields.frequency === 'once'}
        <Field label="Date" id="{idPrefix}-date">
            <Input
                id="{idPrefix}-date"
                type="date"
                class="dark:scheme-dark"
                required
                bind:value={fields.date} />
        </Field>
    {:else if fields.frequency === 'weekly'}
        <Field label="Day" id="{idPrefix}-weekday">
            <Select.Root type="single" bind:value={fields.weekday}>
                <Select.Trigger id="{idPrefix}-weekday" class="w-full cursor-pointer">
                    {WEEKDAYS[Number(fields.weekday)]}
                </Select.Trigger>
                <Select.Content>
                    {#each WEEKDAYS as weekday, index (weekday)}
                        <Select.Item value={String(index)}>{weekday}</Select.Item>
                    {/each}
                </Select.Content>
            </Select.Root>
        </Field>
    {:else if fields.frequency === 'monthly'}
        <Field label="Day of the month" id="{idPrefix}-month-day">
            <Select.Root type="single" bind:value={fields.dayOfMonth}>
                <Select.Trigger id="{idPrefix}-month-day" class="w-full cursor-pointer">
                    {monthDays.find((day) => day.value === fields.dayOfMonth)?.label}
                </Select.Trigger>
                <Select.Content>
                    {#each monthDays as day (day.value)}
                        <Select.Item value={day.value}>{day.label}</Select.Item>
                    {/each}
                </Select.Content>
            </Select.Root>
        </Field>
    {/if}

    {#if hasTime}
        <Field label="Time" id="{idPrefix}-time">
            <Input
                id="{idPrefix}-time"
                type="time"
                class="dark:scheme-dark"
                required
                bind:value={fields.time} />
        </Field>
    {/if}

    <Field label="Time zone" id="{idPrefix}-timezone">
        <TimezoneSelect
            id="{idPrefix}-timezone"
            class="w-full"
            value={fields.timezone}
            onPick={(timezone) => (fields.timezone = timezone)} />
    </Field>
</div>

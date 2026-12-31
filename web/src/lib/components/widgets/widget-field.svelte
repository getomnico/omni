<script lang="ts">
    import { CalendarDays } from '@lucide/svelte'
    import { parseDate, type DateValue } from '@internationalized/date'
    import { Input } from '$lib/components/ui/input'
    import { Textarea } from '$lib/components/ui/textarea'
    import * as Select from '$lib/components/ui/select'
    import * as RadioGroup from '$lib/components/ui/radio-group'
    import * as ToggleGroup from '$lib/components/ui/toggle-group'
    import * as Popover from '$lib/components/ui/popover'
    import { Checkbox } from '$lib/components/ui/checkbox'
    import { Switch } from '$lib/components/ui/switch'
    import { Slider } from '$lib/components/ui/slider'
    import { Calendar } from '$lib/components/ui/calendar'
    import { Label } from '$lib/components/ui/label'
    import { buttonVariants } from '$lib/components/ui/button'
    import { cn } from '$lib/utils'
    import type { FieldOption, FormField } from '$lib/widgets/schema'
    import { hasLongOption } from '$lib/widgets/layout'
    import { displayFieldValue, type FieldValue } from '$lib/widgets/response'

    type Props = {
        field: FormField
        value: FieldValue
        controlId: string
        disabled: boolean
        invalid: boolean
    }
    let { field, value = $bindable(), controlId, disabled, invalid }: Props = $props()

    let dateOpen = $state(false)

    function toDate(iso: string | null | undefined): DateValue | undefined {
        if (!iso) return undefined
        try {
            return parseDate(iso)
        } catch {
            return undefined
        }
    }

    const asString = () => (typeof value === 'string' ? value : '')
    const asList = () => (Array.isArray(value) ? value : [])

    // Short options read as one line of choices; longer ones need a line each.
    const optionListClass = (options: FieldOption[]) =>
        hasLongOption(options) ? 'flex flex-col gap-3' : 'flex flex-wrap gap-x-6 gap-y-3'

    function toggleOption(option: string, checked: boolean) {
        const current = asList()
        value = checked ? [...current, option] : current.filter((v) => v !== option)
    }
</script>

{#if field.type === 'text'}
    {#if field.multiline}
        <Textarea
            id={controlId}
            bind:value={asString, (v) => (value = v)}
            placeholder={field.placeholder ?? undefined}
            aria-invalid={invalid}
            {disabled}
            class="min-h-20" />
    {:else}
        <Input
            id={controlId}
            bind:value={asString, (v) => (value = v)}
            placeholder={field.placeholder ?? undefined}
            aria-invalid={invalid}
            {disabled} />
    {/if}
{:else if field.type === 'select'}
    <Select.Root type="single" bind:value={asString, (v) => (value = v)} {disabled}>
        <Select.Trigger id={controlId} class="w-full cursor-pointer" aria-invalid={invalid}>
            {typeof value === 'string' && value ? displayFieldValue(field, value) : 'Choose…'}
        </Select.Trigger>
        <Select.Content>
            {#each field.options as option (option.value)}
                <Select.Item value={option.value} label={option.label} class="cursor-pointer" />
            {/each}
        </Select.Content>
    </Select.Root>
{:else if field.type === 'radio'}
    <RadioGroup.Root
        bind:value={asString, (v) => (value = v)}
        {disabled}
        aria-invalid={invalid}
        class={optionListClass(field.options)}>
        {#each field.options as option (option.value)}
            <div class="flex items-start gap-2">
                <RadioGroup.Item
                    value={option.value}
                    id={`${controlId}-${option.value}`}
                    class="mt-0.5 cursor-pointer" />
                <Label
                    for={`${controlId}-${option.value}`}
                    class="cursor-pointer leading-5 font-normal">{option.label}</Label>
            </div>
        {/each}
    </RadioGroup.Root>
{:else if field.type === 'segmented'}
    <ToggleGroup.Root
        type="single"
        variant="outline"
        bind:value={
            asString,
            (v) => {
                if (v) value = v
            }
        }
        {disabled}
        aria-invalid={invalid}
        class="w-full">
        {#each field.options as option (option.value)}
            <ToggleGroup.Item value={option.value} class="flex-1 cursor-pointer"
                >{option.label}</ToggleGroup.Item>
        {/each}
    </ToggleGroup.Root>
{:else if field.type === 'checkboxes'}
    <div class={optionListClass(field.options)}>
        {#each field.options as option (option.value)}
            <div class="flex items-start gap-2">
                <Checkbox
                    id={`${controlId}-${option.value}`}
                    checked={asList().includes(option.value)}
                    onCheckedChange={(checked) => toggleOption(option.value, checked)}
                    {disabled}
                    class="mt-0.5 cursor-pointer" />
                <Label
                    for={`${controlId}-${option.value}`}
                    class="cursor-pointer leading-5 font-normal">{option.label}</Label>
            </div>
        {/each}
    </div>
{:else if field.type === 'checkbox'}
    <div class="flex items-start gap-2">
        <Checkbox
            id={controlId}
            checked={value === true}
            onCheckedChange={(checked) => (value = checked)}
            {disabled}
            class="mt-0.5 cursor-pointer" />
        <Label for={controlId} class="cursor-pointer leading-5 font-normal">{field.label}</Label>
    </div>
{:else if field.type === 'switch'}
    <div class="flex items-start gap-2">
        <Switch
            id={controlId}
            checked={value === true}
            onCheckedChange={(checked) => (value = checked)}
            {disabled}
            class="cursor-pointer" />
        <Label for={controlId} class="cursor-pointer leading-5 font-normal">{field.label}</Label>
    </div>
{:else if field.type === 'slider'}
    <div class="flex items-center gap-3">
        <Slider
            type="single"
            min={field.min}
            max={field.max}
            step={field.step}
            bind:value={() => (typeof value === 'number' ? value : field.min), (v) => (value = v)}
            {disabled}
            aria-labelledby={`${controlId}-label`}
            class="flex-1 cursor-pointer" />
        <span class="text-muted-foreground min-w-12 text-right text-sm tabular-nums">
            {displayFieldValue(field, value)}
        </span>
    </div>
{:else if field.type === 'date'}
    <Popover.Root bind:open={dateOpen}>
        <Popover.Trigger
            id={controlId}
            {disabled}
            aria-invalid={invalid}
            class={cn(
                buttonVariants({ variant: 'outline' }),
                'w-full cursor-pointer justify-between px-3 font-normal',
                !value && 'text-muted-foreground',
            )}>
            {value ? displayFieldValue(field, value) : 'Pick a date'}
            <CalendarDays class="text-muted-foreground size-4" />
        </Popover.Trigger>
        <Popover.Content class="w-auto p-0" align="start">
            <Calendar
                type="single"
                value={toDate(typeof value === 'string' ? value : null)}
                minValue={toDate(field.min)}
                maxValue={toDate(field.max)}
                onValueChange={(v) => {
                    value = v ? v.toString() : null
                    dateOpen = false
                }} />
        </Popover.Content>
    </Popover.Root>
{/if}

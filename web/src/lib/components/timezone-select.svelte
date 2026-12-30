<script lang="ts">
    import { onMount, tick } from 'svelte'
    import { ChevronDown } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import * as Command from '$lib/components/ui/command'
    import * as Popover from '$lib/components/ui/popover'
    import { cn } from '$lib/utils'

    interface Props {
        id: string
        value: string
        onPick: (timezone: string) => void
        class?: string
    }

    let { id, value, onPick, class: className }: Props = $props()

    let open = $state(false)
    let trigger = $state<HTMLButtonElement | null>(null)
    let detected = $state<string | null>(null)
    onMount(() => (detected = Intl.DateTimeFormat().resolvedOptions().timeZone))

    // The browser's own zone and a saved one can be missing from the list, such as UTC.
    const options = $derived(
        [
            ...new Set([
                ...Intl.supportedValuesOf('timeZone'),
                value,
                ...(detected ? [detected] : []),
            ]),
        ].sort((a, b) => a.localeCompare(b)),
    )

    function pick(option: string) {
        open = false
        onPick(option)
        void tick().then(() => trigger?.focus())
    }
</script>

<Popover.Root bind:open>
    <Popover.Trigger bind:ref={trigger}>
        {#snippet child({ props })}
            <Button
                {...props}
                {id}
                variant="outline"
                class={cn('min-w-40 cursor-pointer justify-between font-normal', className)}
                role="combobox"
                aria-expanded={open}>
                <span class="truncate">{value}</span>
                <ChevronDown class="text-muted-foreground" />
            </Button>
        {/snippet}
    </Popover.Trigger>
    <Popover.Content class="w-72 p-0" align="end">
        <Command.Root {value}>
            <Command.Input placeholder="Search timezones" />
            <Command.List>
                <Command.Empty>No timezone found.</Command.Empty>
                <Command.Group value="timezones">
                    {#each options as option (option)}
                        <Command.Item value={option} onSelect={() => pick(option)}>
                            {option}
                        </Command.Item>
                    {/each}
                </Command.Group>
            </Command.List>
        </Command.Root>
    </Popover.Content>
</Popover.Root>

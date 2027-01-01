<script lang="ts">
    import { Check } from '@lucide/svelte'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import type { ApprovalMode } from '$lib/types/approvals'
    import { cn } from '$lib/utils'

    type Props = {
        mode: ApprovalMode
        /** Whether the workspace lets people skip approvals. */
        autoAllowed: boolean
        hasLocalFolder: boolean
        onChange: (mode: ApprovalMode) => void
    }

    let { mode, autoAllowed, hasLocalFolder, onChange }: Props = $props()

    let open = $state(false)
    const LABELS: Record<ApprovalMode, string> = { ask: 'Ask first', auto: 'Auto-approve' }
    const current = $derived<ApprovalMode>(autoAllowed ? mode : 'ask')
</script>

{#snippet option(value: ApprovalMode, description: string, disabled = false)}
    <DropdownMenu.Item
        class="h-auto items-start py-1.5"
        aria-current={current === value}
        {disabled}
        onSelect={() => {
            if (value !== current) onChange(value)
        }}>
        <span class="flex min-w-0 flex-1 flex-col gap-0.5">
            <span>{LABELS[value]}</span>
            <span class="text-muted-foreground text-xs">{description}</span>
        </span>
        <Check class={cn('mt-0.5', current !== value && 'invisible')} />
    </DropdownMenu.Item>
{/snippet}

<DropdownMenu.Root bind:open>
    <Tooltip.Provider delayDuration={300}>
        <Tooltip.Root disabled={open} ignoreNonKeyboardFocus>
            <Tooltip.Trigger>
                {#snippet child({ props })}
                    <DropdownMenu.Trigger
                        {...props}
                        aria-label={`Approvals: ${LABELS[current]}`}
                        class={cn(
                            'text-muted-foreground hover:text-foreground hover:bg-accent flex h-8 shrink-0 cursor-pointer items-center rounded-lg px-2 text-sm font-normal transition-colors duration-150 pointer-coarse:h-9',
                            open && 'bg-accent text-foreground',
                        )}>
                        {LABELS[current]}
                    </DropdownMenu.Trigger>
                {/snippet}
            </Tooltip.Trigger>
            <!-- Root's disabled doesn't close a tooltip that hovering already opened. -->
            {#if !open}
                <Tooltip.Content>Change permissions</Tooltip.Content>
            {/if}
        </Tooltip.Root>
    </Tooltip.Provider>
    <DropdownMenu.Content
        side="top"
        align="start"
        class="w-72 data-[state=closed]:animate-none data-[state=open]:animate-none">
        <DropdownMenu.Label class="text-muted-foreground font-normal">
            How should Omni’s changes be approved?
        </DropdownMenu.Label>
        {@render option('ask', 'Omni asks before every change')}
        {@render option(
            'auto',
            autoAllowed
                ? 'Omni makes small changes you asked for, and asks about the rest'
                : 'Your admin has turned this off',
            !autoAllowed,
        )}
        {#if hasLocalFolder}
            <DropdownMenu.Separator />
            <p class="text-muted-foreground px-2 py-1.5 text-xs">
                Commands and file edits on this computer still ask in the app.
            </p>
        {/if}
    </DropdownMenu.Content>
</DropdownMenu.Root>

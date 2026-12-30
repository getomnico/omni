<script lang="ts">
    import { Check, ChevronDown } from '@lucide/svelte'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import type { ApprovalMode } from '$lib/types/approvals'
    import { cn } from '$lib/utils'

    type Props = {
        mode: ApprovalMode
        /** Whether the workspace lets people skip approvals. */
        autoAllowed: boolean
        hasLocalFolder: boolean
        onChange: (mode: ApprovalMode) => void
        class?: string
    }

    let { mode, autoAllowed, hasLocalFolder, onChange, class: className }: Props = $props()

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
    <DropdownMenu.Trigger
        aria-label={`Approvals: ${LABELS[current]}`}
        class={cn(
            'text-muted-foreground hover:text-foreground hover:bg-accent flex h-7 shrink-0 cursor-pointer items-center gap-1 rounded-md px-2 text-xs font-normal transition-colors duration-150 pointer-coarse:h-9',
            open && 'bg-accent text-foreground',
            className,
        )}>
        {LABELS[current]}
        <ChevronDown class="size-3 shrink-0" />
    </DropdownMenu.Trigger>
    <DropdownMenu.Content
        align="end"
        class="w-72 data-[state=closed]:animate-none data-[state=open]:animate-none">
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

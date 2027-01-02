<script lang="ts" module>
    export type ApprovalDecision = 'approved' | 'always_allowed' | 'denied'
</script>

<script lang="ts">
    import { untrack, type Component } from 'svelte'
    import { SvelteMap, SvelteSet } from 'svelte/reactivity'
    import {
        Brain,
        ChevronDown,
        ChevronRight,
        Clock,
        CornerDownRight,
        LoaderCircle,
        Plug,
    } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import { ButtonGroup } from '$lib/components/ui/button-group'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu'
    import type { ApprovalRequiredItem } from '$lib/types/message'
    import {
        approvalActionLabel,
        approvalSourceType,
        compactApproval,
        startsOpen,
        type ApprovalInputDisplayField,
        type CompactApproval,
    } from '$lib/utils/approval-display'
    import { getSourceIconPath } from '$lib/utils/icons'
    import {
        approvalMemoryId,
        describeMemoryApproval,
        isMemoryApproval,
        type MemoryInApproval,
    } from '$lib/utils/memory-approval'
    import {
        describeTaskApproval,
        isScheduledTaskTool,
        scheduledTaskId,
        type TaskInApproval,
    } from '$lib/utils/scheduled-task-tool'

    type Props = {
        approvals: ApprovalRequiredItem[]
        /** Whether the workspace lets people always allow actions. */
        canAlwaysAllow: boolean
        onDecide: (decision: ApprovalDecision) => Promise<void> | void
        /** The one a new scheduled task gets if the call names none. */
        timezone: string
    }

    let { approvals, canAlwaysAllow, onDecide, timezone }: Props = $props()

    let sending = $state<ApprovalDecision | null>(null)
    const offersAlwaysAllow = $derived(
        canAlwaysAllow && approvals.every((approval) => approval.can_always_allow),
    )

    // Calls name a scheduled task or a memory by its id. What it is has to come from us, since
    // the model could say something wrong.
    const tasks = new SvelteMap<string, TaskInApproval>()
    const memories = new SvelteMap<string, MemoryInApproval>()
    $effect(() => {
        for (const approval of approvals) {
            const id = scheduledTaskId(approval)
            if (id && !untrack(() => tasks.has(id))) void loadTask(id)
            const memoryId = approvalMemoryId(approval)
            if (memoryId && !untrack(() => memories.has(memoryId))) void loadMemory(memoryId)
        }
    })
    async function loadTask(id: string) {
        const response = await fetch(`/api/scheduled-tasks/${encodeURIComponent(id)}`)
        if (response.ok) tasks.set(id, (await response.json()) as TaskInApproval)
    }
    async function loadMemory(id: string) {
        const response = await fetch(`/api/memories/${encodeURIComponent(id)}`)
        if (response.ok) memories.set(id, (await response.json()) as MemoryInApproval)
    }

    type Item = {
        approval: ApprovalRequiredItem
        details: CompactApproval
        action: string
        icon: string | null
        glyph: Component<{ class?: string }>
    }

    const items = $derived(
        approvals.map((approval): Item => {
            if (isScheduledTaskTool(approval.tool_name)) {
                const task = tasks.get(scheduledTaskId(approval) ?? '') ?? null
                return {
                    approval,
                    ...describeTaskApproval(approval, task, timezone),
                    icon: null,
                    glyph: Clock,
                }
            }
            if (isMemoryApproval(approval)) {
                const entry = memories.get(approvalMemoryId(approval) ?? '') ?? null
                return {
                    approval,
                    ...describeMemoryApproval(approval, entry),
                    icon: null,
                    glyph: Brain,
                }
            }
            const sourceType = approvalSourceType(approval)
            return {
                approval,
                details: compactApproval(approval.tool_input),
                action: approvalActionLabel(approval.tool_name),
                icon: sourceType ? getSourceIconPath(sourceType) : null,
                glyph: Plug,
            }
        }),
    )

    // A batch names a sub-agent only when every action in it came from that sub-agent.
    const asker = $derived.by(() => {
        const titles = new Set(approvals.map((approval) => approval.subagent_title ?? null))
        const [only] = titles
        return titles.size === 1 && only ? only : null
    })

    const opened = new SvelteSet<string>()
    const closed = new SvelteSet<string>()
    const isOpen = (key: string, text: string) =>
        opened.has(key) || (startsOpen(text) && !closed.has(key))
    function toggle(key: string, text: string) {
        if (isOpen(key, text)) {
            opened.delete(key)
            closed.add(key)
        } else {
            closed.delete(key)
            opened.add(key)
        }
    }

    // Several at once are rows that open on a click. A task's instructions have to be seen
    // before they are approved, so its row starts open.
    const toggledRows = new SvelteSet<string>()
    const isExpanded = (item: Item) =>
        toggledRows.has(item.approval.approval_id) !==
        item.details.long.some((field) => field.alwaysOpen)
    function toggleRow(key: string) {
        if (toggledRows.has(key)) toggledRows.delete(key)
        else toggledRows.add(key)
    }

    async function decide(decision: ApprovalDecision) {
        if (sending) return
        sending = decision
        try {
            await onDecide(decision)
        } finally {
            sending = null
        }
    }
</script>

{#snippet who()}
    {#if asker}
        <span class="text-foreground font-normal"
            ><CornerDownRight
                class="text-muted-foreground mr-0.5 inline size-3.5 align-[-2px]" />{asker}</span>
        <span class="text-muted-foreground font-normal">wants to</span>
    {:else}
        <span class="text-muted-foreground font-normal">Omni wants to</span>
    {/if}
{/snippet}

{#snippet appIcon(item: Item, size: string)}
    {#if item.icon}
        <img src={item.icon} alt="" class="{size} shrink-0" />
    {:else}
        <item.glyph class="{size} text-muted-foreground shrink-0" />
    {/if}
{/snippet}

{#snippet buttons(approveLabel: string, denyLabel: string)}
    <div class="flex shrink-0 items-center gap-1.5">
        <Button
            size="sm"
            variant="outline"
            class="bg-card h-7 cursor-pointer px-2.5 text-[12.5px]"
            disabled={sending !== null}
            onclick={() => decide('denied')}>
            {#if sending === 'denied'}<LoaderCircle class="size-3 animate-spin" />{/if}
            {denyLabel}
        </Button>
        <ButtonGroup>
            <Button
                size="sm"
                class="h-7 cursor-pointer px-2.5 text-[12.5px]"
                disabled={sending !== null}
                onclick={() => decide('approved')}>
                {#if sending === 'approved' || sending === 'always_allowed'}
                    <LoaderCircle class="size-3 animate-spin" />
                {/if}
                {approveLabel}
            </Button>
            {#if offersAlwaysAllow}
                <DropdownMenu.Root>
                    <DropdownMenu.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                size="sm"
                                class="border-primary-foreground/25 h-7 w-6 cursor-pointer !border-l px-0"
                                disabled={sending !== null}
                                aria-label="More ways to approve">
                                <ChevronDown class="size-3" />
                            </Button>
                        {/snippet}
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Content align="end" class="w-72">
                        <DropdownMenu.Item
                            class="h-auto py-1.5"
                            onSelect={() => decide('always_allowed')}>
                            <span class="flex flex-col gap-0.5">
                                <span
                                    >{approvals.length === 1
                                        ? 'Always allow actions like this'
                                        : 'Always allow actions like these'}</span>
                                <span class="text-muted-foreground text-xs">
                                    Omni won't ask again when you want the same kind of action in
                                    your chats or scheduled tasks
                                </span>
                            </span>
                        </DropdownMenu.Item>
                    </DropdownMenu.Content>
                </DropdownMenu.Root>
            {/if}
        </ButtonGroup>
    </div>
{/snippet}

{#snippet inlineFields(fields: ApprovalInputDisplayField[])}
    <div class="text-muted-foreground truncate text-[12.5px] leading-[18px]">
        {#each fields as field, i (field.label)}
            <span class={i > 0 ? 'ml-3' : ''}
                >{field.label} <span class="text-foreground/80">{field.value}</span></span>
        {/each}
    </div>
{/snippet}

{#snippet askReason(approval: ApprovalRequiredItem)}
    {#if approval.review_reason}
        <div class="text-muted-foreground text-xs">
            Asking because {approval.review_reason}
        </div>
    {/if}
{/snippet}

{#snippet peek(key: string, field: ApprovalInputDisplayField)}
    {@const open = isOpen(key, field.value)}
    {#if field.alwaysOpen}
        <div class="text-muted-foreground text-[12.5px] leading-[18px]">{field.label}</div>
    {:else}
        <button
            type="button"
            class="text-muted-foreground hover:text-foreground flex w-full min-w-0 cursor-pointer items-center gap-1.5 text-left text-[12.5px] leading-[18px]"
            aria-expanded={open}
            onclick={() => toggle(key, field.value)}>
            <ChevronRight
                class="-ml-0.5 size-3 shrink-0 transition-transform {open ? 'rotate-90' : ''}" />
            <span class="shrink-0">{field.label}</span>
            {#if !open}
                <span class="text-foreground/80 min-w-0 flex-1 truncate"
                    >{field.value.replace(/\n+/g, ' ')}</span>
            {/if}
        </button>
    {/if}
{/snippet}

{#snippet fullText(key: string, field: ApprovalInputDisplayField, inset: string)}
    {#if field.alwaysOpen || isOpen(key, field.value)}
        <div
            class="bg-muted text-foreground {inset} max-h-42 overflow-auto rounded-md px-2.5 py-2 text-[12.5px] leading-normal break-words whitespace-pre-wrap">
            {field.value}
        </div>
    {/if}
{/snippet}

<div
    class="bg-card mt-3 overflow-hidden rounded-[10px] border shadow-xs"
    data-testid="tool-approval">
    {#if items.length === 1}
        {@const item = items[0]}
        <div class="flex items-start gap-2.5 py-[9px] pr-2.5 pl-3">
            <div class="mt-0.5">{@render appIcon(item, 'size-4')}</div>
            <div class="min-w-0 flex-1">
                <div class="truncate text-sm leading-5 font-medium">
                    {@render who()}
                    {item.action}
                </div>
                {#if item.details.inline.length > 0}
                    {@render inlineFields(item.details.inline)}
                {/if}
                {#each item.details.long as field (field.label)}
                    {@render peek(`0:${field.label}`, field)}
                {/each}
                {@render askReason(item.approval)}
            </div>
            <div class="mt-[5px]">{@render buttons('Approve', 'Deny')}</div>
        </div>
        {#each item.details.long as field (field.label)}
            {@render fullText(`0:${field.label}`, field, '-mt-0.5 mr-3 mb-3 ml-[38px]')}
        {/each}
    {:else}
        <div class="flex items-center gap-2.5 py-[9px] pr-2.5 pl-3">
            <div class="min-w-0 flex-1 truncate text-sm leading-7 font-medium">
                {@render who()}
                run {items.length} actions
            </div>
            {@render buttons('Approve all', 'Deny all')}
        </div>
        <div class="border-t py-[3px]">
            {#each items as item, index (item.approval.approval_id)}
                {@const key = item.approval.approval_id}
                {@const expanded = isExpanded(item)}
                <button
                    type="button"
                    class="hover:bg-muted flex h-[30px] w-full cursor-pointer items-center gap-2.5 px-3 text-left text-[13px]"
                    aria-expanded={expanded}
                    onclick={() => toggleRow(key)}>
                    {@render appIcon(item, 'size-3.5')}
                    <span class="shrink-0 font-medium first-letter:uppercase">{item.action}</span>
                    <span class="text-muted-foreground min-w-0 flex-1 truncate text-[12.5px]"
                        >{item.details.inline.map((field) => field.value).join(' · ')}</span>
                    <ChevronRight
                        class="text-muted-foreground size-3 shrink-0 transition-transform {expanded
                            ? 'rotate-90'
                            : ''}" />
                </button>
                {#if expanded}
                    <div class="mr-3 mb-1.5 ml-9 space-y-1">
                        {#if item.details.inline.length > 0}
                            {@render inlineFields(item.details.inline)}
                        {/if}
                        {#each item.details.long as field (field.label)}
                            {@render peek(`${index}:${field.label}`, field)}
                            {@render fullText(`${index}:${field.label}`, field, '')}
                        {/each}
                        {@render askReason(item.approval)}
                    </div>
                {/if}
            {/each}
        </div>
    {/if}
</div>

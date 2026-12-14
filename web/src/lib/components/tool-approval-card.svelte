<script lang="ts">
    import { SvelteSet } from 'svelte/reactivity'
    import { ChevronRight, CornerDownRight, LoaderCircle, Plug } from '@lucide/svelte'
    import { Button } from '$lib/components/ui/button'
    import type { ApprovalRequiredItem } from '$lib/types/message'
    import {
        approvalActionLabel,
        approvalSourceType,
        compactApproval,
        startsOpen,
        type ApprovalInputDisplayField,
    } from '$lib/utils/approval-display'
    import { getSourceIconPath } from '$lib/utils/icons'
    import { isLocalEditTool, localEditPreview } from '$lib/utils/local-edit'
    import LocalEditDiff from '$lib/components/local-edit-diff.svelte'

    type Decision = 'approved' | 'denied'
    type Props = {
        approvals: ApprovalRequiredItem[]
        onDecide: (decision: Decision, allowEditsForChat?: boolean) => Promise<void> | void
        /** The chat's local folder, named on local command approvals. */
        folderLabel: string | null
    }

    let { approvals, onDecide, folderLabel }: Props = $props()

    let sending = $state<Decision | null>(null)

    const hasLocalEdit = $derived(approvals.some((approval) => isLocalEditTool(approval.tool_name)))

    function localActionLabel(toolName: string): string | null {
        if (toolName === 'local_edit_file') return 'edit a file'
        if (toolName === 'local_write_file') return 'write a file'
        if (toolName === 'local_run_command')
            return folderLabel ? `run a command in ${folderLabel}` : 'run a command'
        return null
    }

    function localCommand(approval: ApprovalRequiredItem): string | null {
        const command = approval.tool_input.command
        return approval.tool_name === 'local_run_command' && typeof command === 'string'
            ? command
            : null
    }

    const items = $derived(
        approvals.map((approval) => {
            const sourceType = approvalSourceType(approval)
            return {
                approval,
                details: compactApproval(approval.tool_input),
                action:
                    localActionLabel(approval.tool_name) ?? approvalActionLabel(approval.tool_name),
                command: localCommand(approval),
                hasPreview:
                    localEditPreview(approval.tool_name, approval.tool_input) !== null ||
                    localCommand(approval) !== null,
                icon: sourceType ? getSourceIconPath(sourceType) : null,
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

    const expandedRows = new SvelteSet<string>()
    function toggleRow(key: string) {
        if (expandedRows.has(key)) expandedRows.delete(key)
        else expandedRows.add(key)
    }

    async function decide(decision: Decision, allowEditsForChat?: boolean) {
        if (sending) return
        sending = decision
        try {
            await onDecide(decision, allowEditsForChat)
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

{#snippet appIcon(icon: string | null, size: string)}
    {#if icon}
        <img src={icon} alt="" class="{size} shrink-0" />
    {:else}
        <Plug class="{size} text-muted-foreground shrink-0" />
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
        <Button
            size="sm"
            class="h-7 cursor-pointer px-2.5 text-[12.5px]"
            disabled={sending !== null}
            onclick={() => decide('approved')}>
            {#if sending === 'approved'}<LoaderCircle class="size-3 animate-spin" />{/if}
            {approveLabel}
        </Button>
    </div>
{/snippet}

{#snippet localPreview(approval: ApprovalRequiredItem, command: string | null)}
    {#if command !== null}
        <pre
            class="bg-muted text-foreground mt-1.5 max-h-42 overflow-auto rounded-md px-2.5 py-2 font-mono text-[12.5px] leading-normal break-words whitespace-pre-wrap"
            data-testid="local-command">{command}</pre>
    {:else}
        <LocalEditDiff toolName={approval.tool_name} input={approval.tool_input} />
    {/if}
{/snippet}

{#snippet inlineFields(fields: ApprovalInputDisplayField[])}
    <div class="text-muted-foreground truncate text-[12.5px] leading-[18px]">
        {#each fields as field, i (field.label)}
            <span class={i > 0 ? 'ml-3' : ''}
                >{field.label} <span class="text-foreground/80">{field.value}</span></span>
        {/each}
    </div>
{/snippet}

{#snippet peek(key: string, field: ApprovalInputDisplayField)}
    {@const open = isOpen(key, field.value)}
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
{/snippet}

{#snippet fullText(key: string, field: ApprovalInputDisplayField, inset: string)}
    {#if isOpen(key, field.value)}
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
            <div class="mt-0.5">{@render appIcon(item.icon, 'size-4')}</div>
            <div class="min-w-0 flex-1">
                <div class="truncate text-sm leading-5 font-medium">
                    {@render who()}
                    {item.action}
                </div>
                {#if item.hasPreview}
                    {@render localPreview(item.approval, item.command)}
                {:else}
                    {#if item.details.inline.length > 0}
                        {@render inlineFields(item.details.inline)}
                    {/if}
                    {#each item.details.long as field (field.label)}
                        {@render peek(`0:${field.label}`, field)}
                    {/each}
                {/if}
            </div>
            <div class="mt-[5px]">{@render buttons('Approve', 'Deny')}</div>
        </div>
        {#if !item.hasPreview}
            {#each item.details.long as field (field.label)}
                {@render fullText(`0:${field.label}`, field, '-mt-0.5 mr-3 mb-3 ml-[38px]')}
            {/each}
        {/if}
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
                {@const expanded = expandedRows.has(key)}
                <button
                    type="button"
                    class="hover:bg-muted flex h-[30px] w-full cursor-pointer items-center gap-2.5 px-3 text-left text-[13px]"
                    aria-expanded={expanded}
                    onclick={() => toggleRow(key)}>
                    {@render appIcon(item.icon, 'size-3.5')}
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
                        {#if item.hasPreview}
                            {@render localPreview(item.approval, item.command)}
                        {:else if item.details.inline.length > 0}
                            {@render inlineFields(item.details.inline)}
                        {/if}
                        {#each item.hasPreview ? [] : item.details.long as field (field.label)}
                            {@render peek(`${index}:${field.label}`, field)}
                            {@render fullText(`${index}:${field.label}`, field, '')}
                        {/each}
                    </div>
                {/if}
            {/each}
        </div>
    {/if}
    {#if hasLocalEdit}
        <div class="flex justify-end border-t px-2.5 py-1.5">
            <Button
                size="sm"
                variant="ghost"
                class="h-7 cursor-pointer px-2.5 text-[12.5px]"
                disabled={sending !== null}
                onclick={() => decide('approved', true)}>
                Allow edits for this chat
            </Button>
        </div>
    {/if}
</div>

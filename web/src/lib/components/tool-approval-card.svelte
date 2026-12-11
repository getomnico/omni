<script lang="ts">
    import { Button } from '$lib/components/ui/button'
    import type { ApprovalRequiredItem } from '$lib/types/message'
    import type { SourceType } from '$lib/types'
    import { approvalActionLabel, compactApproval } from '$lib/utils/approval-display'
    import { getSourceDisplayName } from '$lib/utils/icons'

    type Props = {
        approvals: ApprovalRequiredItem[]
        onDecide: (decision: 'approved' | 'denied') => void
    }

    let { approvals, onDecide }: Props = $props()

    function actionTitle(toolName: string): string {
        const label = approvalActionLabel(toolName)
        const title = label.charAt(0).toUpperCase() + label.slice(1)
        if (!toolName.includes('__')) return title
        const connector = toolName.split('__')[0]
        return `${title} in ${getSourceDisplayName(connector as SourceType) || connector}`
    }
</script>

<div
    class="dark:bg-card mt-3 rounded-[10px] border bg-white px-3.5 py-3 shadow-xs"
    data-testid="tool-approval">
    <div class="space-y-3">
        {#each approvals as approval (approval.approval_id)}
            {@const details = compactApproval(approval.tool_input)}
            <div>
                <div class="text-muted-foreground mb-0.5 text-xs">
                    {approval.subagent_title ? `${approval.subagent_title} (sub-agent)` : 'Omni'} wants
                    to
                </div>
                <div class="text-sm break-words">
                    {actionTitle(approval.tool_name)}
                    {#each details.inline as field (field.label)}
                        <span class="text-muted-foreground mr-1 text-xs">
                            · {field.label}
                            {field.value}
                        </span>
                    {/each}
                </div>
                {#if details.block}
                    <pre
                        class="bg-muted mt-2 max-h-48 overflow-auto rounded-md px-2.5 py-2 text-xs break-words whitespace-pre-wrap">{details.block}</pre>
                {/if}
            </div>
        {/each}
    </div>
    <div class="mt-2.5 flex flex-wrap gap-2">
        <Button size="sm" class="cursor-pointer text-[13px]" onclick={() => onDecide('approved')}>
            {approvals.length > 1 ? 'Approve all' : 'Approve'}
        </Button>
        <Button
            size="sm"
            variant="outline"
            class="cursor-pointer bg-transparent text-[13px]"
            onclick={() => onDecide('denied')}>
            {approvals.length > 1 ? 'Deny all' : 'Deny'}
        </Button>
    </div>
</div>

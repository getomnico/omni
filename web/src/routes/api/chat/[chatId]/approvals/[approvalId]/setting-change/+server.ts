import { error, json } from '@sveltejs/kit'
import { toolApprovalRepository } from '$lib/server/db/tool-approvals'
import { planSettingChange } from '$lib/server/setting-changes'
import { CHANGE_SETTING_TOOL_NAME, type SettingChangePreview } from '$lib/types/setting-change'
import type { RequestHandler } from './$types'

/** What the card for a proposed settings change says. */
export const GET: RequestHandler = async (event) => {
    const { params, locals } = event
    if (!locals.user) throw error(401, 'Unauthorized')

    const approval = await toolApprovalRepository.get(params.approvalId)
    if (
        !approval ||
        approval.chatId !== params.chatId ||
        approval.userId !== locals.user.id ||
        approval.toolName !== CHANGE_SETTING_TOOL_NAME
    ) {
        throw error(404, 'Approval not found')
    }

    if (approval.status !== 'pending') {
        return json({ problem: 'This was already decided.' } satisfies SettingChangePreview)
    }

    const plan = await planSettingChange(approval.toolInput, event)
    const preview: SettingChangePreview = 'card' in plan ? { card: plan.card } : plan
    return json(preview)
}

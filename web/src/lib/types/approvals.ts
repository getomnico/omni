export const APPROVAL_MODES = ['ask', 'auto'] as const
export type ApprovalMode = (typeof APPROVAL_MODES)[number]

/** Who approved a call that ran without asking. A person's own approval is not one of these. */
const AUTOMATIC_APPROVAL_SOURCES = ['model_check', 'always_allowed'] as const
export type AutomaticApprovalSource = (typeof AUTOMATIC_APPROVAL_SOURCES)[number]

export function parseAutomaticApprovalSource(value: unknown): AutomaticApprovalSource {
    const source = AUTOMATIC_APPROVAL_SOURCES.find((candidate) => candidate === value)
    if (!source) throw new Error(`Unknown approval source: ${String(value)}`)
    return source
}

export type AutomaticApproval = {
    source: AutomaticApprovalSource
    reason: string | null
}

export const AUTOMATIC_APPROVAL_LABELS: Record<AutomaticApprovalSource, string> = {
    model_check: 'Auto-approved',
    always_allowed: 'Always allowed',
}

/** The `tool_approved` stream event: a call that ran without asking. */
export type ToolApprovedEvent = {
    tool_call_id: string
    approval_source: string
    review_reason: string | null
    agent_run_id: string | null
}

/** One entry of the user's Integrations settings list. */
export type AlwaysAllowedActionView = {
    id: string
    sourceType: string
    title: string
    example: string
}

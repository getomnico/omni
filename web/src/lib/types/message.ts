import type { AutomaticApproval } from './approvals'
import type { TextCitationParam } from '@anthropic-ai/sdk/resources/messages'

// Custom source variant embedded in Anthropic document/image blocks. Resolved to real
// content blocks by the AI service before sending to the LLM.
export type OmniUploadBlock = {
    type: 'document' | 'image'
    source: { type: 'omni_upload'; upload_id: string }
}

export type MentionedDocument = {
    document_id: string
    title: string
    source_type?: string
    content_type?: string
}

export type OmniMentionBlock = {
    type: 'document'
    source: { type: 'omni_mention' } & MentionedDocument
}

// The text the user selected in the chat and is replying to.
export type OmniQuoteBlock = {
    type: 'document'
    source: { type: 'omni_quote'; text: string }
}

export const MAX_QUOTE_LENGTH = 10_000

export type TextMessageContent = {
    id: number
    type: 'text'
    text: string
    citations?: Array<TextCitationParam>
}

export enum ToolApprovalStatus {
    Pending = 'pending',
    Approved = 'approved',
    Denied = 'denied',
}

export type ToolApproval = {
    status: ToolApprovalStatus
    approvalId: string
}

export type OAuthRequiredStatus = 'pending' | 'completed' | 'cancelled'

export type OAuthRequired = {
    approvalId: string
    chatId: string
    sourceId: string
    sourceType: string
    sourceDisplayName: string
    provider: string
    providerConfigured: boolean
    oauthStartUrl: string
    status: OAuthRequiredStatus
    // Set when a sub-agent asked for the connection.
    subagentTitle?: string | null
}

export type ToolCallStatus = 'running' | 'completed' | 'failed'

export type ToolActionResult = {
    toolUseId: string
    text: string
}

export type ToolMessageContent = {
    id: number
    type: 'tool'
    // The assistant message that emitted this tool call. Used only to group
    // calls that were emitted together in one model iteration.
    batchId?: string
    // A single discriminant prevents contradictory completion and failure flags.
    status: ToolCallStatus
    toolUse: {
        id: string
        name: string
        input: any
    }
    toolResult?: {
        toolUseId: string // Same as toolUse.id
        content: {
            title: string
            source: string
            source_type?: string | null
        }[]
    }
    // For connector action tools
    actionResult?: ToolActionResult
    // Approval state for write actions
    approval?: ToolApproval
    // Set when the call ran without asking the user.
    automaticApproval?: AutomaticApproval
    // OAuth-required state when a connector tool surfaces needs_user_auth
    oauthRequired?: OAuthRequired
}

export type ApprovalRequiredItem = {
    approval_id: string
    tool_name: string
    tool_input: Record<string, unknown>
    tool_call_id: string
    source_id?: string | null
    source_type?: string | null
    // Set when a sub-agent asked; tool_call_id is then its `delegate` call.
    agent_run_id?: string | null
    subagent_title?: string | null
    // Why Omni asks although this chat can skip some approvals.
    review_reason: string | null
    can_always_allow: boolean
}

export type ApprovalRequiredEvent = ApprovalRequiredItem & {
    approvals?: ApprovalRequiredItem[]
}

// Wire shape emitted by the AI service before the web layer enriches it
// with provider_configured / source_display_name.
export type OAuthRequiredAIEvent = {
    approval_id: string
    tool_call_id: string
    tool_name: string
    source_id: string
    source_type: string
    provider: string
    oauth_start_url: string
    agent_run_id?: string | null
    subagent_title?: string | null
}

export type OAuthRequiredEvent = OAuthRequiredAIEvent & {
    source_display_name: string
    provider_configured: boolean
}

export type ToolName = 'search' | 'read_document' | string

export type UploadMessageContent = {
    id: number
    type: 'upload'
    uploadId: string
}

export type MentionMessageContent = {
    id: number
    type: 'mention'
    documentId: string
    title: string
    sourceType?: string
    contentType?: string
}

export type QuoteMessageContent = {
    id: number
    type: 'quote'
    text: string
}

export type MessageContent = Array<
    | TextMessageContent
    | ToolMessageContent
    | UploadMessageContent
    | MentionMessageContent
    | QuoteMessageContent
>

// Error payload persisted on the `chat_messages.error` column / delivered as
// SSE `event: stream_error`. Mirrors the AI service's StreamErrorEvent so
// persisted and streamed errors stay structurally identical.
export type ChatStreamError = {
    message: string
    provider?: string | null
    model?: string | null
    statusCode?: number | null
    // Set when the turn stopped at a limit and can be resumed with Continue.
    kind?: ResumableErrorKind | null
    // Set when an extension's usage gate refused the model call.
    usageDenied?: UsageDenied | null
}

export type UsageDenied = {
    reason: string
    scope: string
    resetsAt: string | null
}

export type ResumableErrorKind = 'output_limit' | 'iteration_limit'

export type ProcessedMessage = {
    id: number
    // IDs of the raw chat_messages rows represented by this display message.
    sourceMessageIds: string[]
    // Stable key for the display message across the conversation tree.
    renderKey: string
    // ID of the message in the db.
    // Multiple messages might be combined into a single ProcessedMessage, in that case, this field will contain the ID of the last message.
    origMessageId: string
    role: 'user' | 'assistant'
    content: MessageContent
    parentMessageId?: string
    siblingIds?: string[]
    siblingIndex?: number
    createdAt?: Date
    // Bounds of the raw messages merged into this display message. These are
    // used to show how long a completed tool-assisted response took.
    startedAt?: Date
    completedAt?: Date
    // Present when the assistant turn failed; rendered as an inline error alert.
    error?: ChatStreamError | null
}

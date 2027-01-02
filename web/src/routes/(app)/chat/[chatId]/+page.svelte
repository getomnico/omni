<script lang="ts">
    import { offerNotifications } from '$lib/notifications/notifier'
    import { toast } from 'svelte-sonner'
    import { Button } from '$lib/components/ui/button'
    import type {
        MessageParam,
        MessageStreamEvent,
        SearchResultBlockParam,
        TextBlockParam,
        TextCitationParam,
    } from '@anthropic-ai/sdk/resources/messages'
    import {
        Copy,
        ThumbsUp,
        ThumbsDown,
        Check,
        FileText,
        Pencil,
        ChevronLeft,
        ChevronRight,
        RotateCcw,
        ArrowDown,
        ChevronsUpDown,
        Reply,
        X,
    } from '@lucide/svelte'
    import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js'
    import { onDestroy, onMount, untrack } from 'svelte'
    import { MediaQuery, SvelteMap } from 'svelte/reactivity'
    import type { PageProps } from './$types'
    import type {
        ProcessedMessage,
        TextMessageContent,
        ToolMessageContent,
        UploadMessageContent,
        MentionMessageContent,
        MessageContent,
        ApprovalRequiredEvent,
        ApprovalRequiredItem,
        OAuthRequired,
        OAuthRequiredEvent,
        OmniUploadBlock,
        OmniMentionBlock,
        OmniQuoteBlock,
        QuoteMessageContent,
        ChatStreamError,
    } from '$lib/types/message'
    import { ToolApprovalStatus } from '$lib/types/message'
    import { MAX_QUOTE_LENGTH, type MentionedDocument } from '$lib/types/message'
    import QuoteSelection from '$lib/components/quote-selection.svelte'
    import { OmniToolResultKind, tryParseOmniEnvelope } from '$lib/types/omni-tool-result'
    import type { ArtifactData } from '$lib/utils/artifacts'
    import { approvalsOnGeneralCard, approvalsShownOnSteps } from '$lib/utils/approval-display'
    import { collectPanelArtifacts } from '$lib/utils/artifacts'
    import { parseFinalizedAssistantMessage } from '$lib/utils/chat-messages'
    import {
        applyStreamedAssistantBlock,
        endOfStreamReason,
        upsertToolResult,
        type StreamedAssistantBlock,
        type StreamedBlockSlots,
    } from '$lib/utils/streamed-content'
    import { fetchChatStreamStatus } from '$lib/utils/stream-status'
    import ChatSeekmap from '$lib/components/chat-seekmap.svelte'
    import ToolCallsGroup from '$lib/components/tool-calls-group.svelte'
    import SettingChangeCard from '$lib/components/setting-change-card.svelte'
    import ToolApprovalCard, {
        type ApprovalDecision,
    } from '$lib/components/tool-approval-card.svelte'
    import ApprovalModeMenu from '$lib/components/approval-mode-menu.svelte'
    import {
        parseAutomaticApprovalSource,
        type ApprovalMode,
        type AutomaticApproval,
        type ToolApprovedEvent,
    } from '$lib/types/approvals'
    import { chatFolders } from '$lib/desktop/chat-folder.svelte'
    import { folderBridge, folderStreamParams, type ChatFolder } from '$lib/desktop/folders'
    import ChatFolderMenuItems from '$lib/components/chat-folder-menu-items.svelte'
    import ChatFolderStrip from '$lib/components/chat-folder-strip.svelte'
    import QuestionCard from '$lib/components/question-card.svelte'
    import { ASK_USER_TOOL_NAME, parseQuestion, type QuestionAnswer } from '$lib/types/question'
    import {
        CHANGE_SETTING_TOOL_NAME,
        type SettingChangeCard as SettingChangeCardContent,
    } from '$lib/types/setting-change'
    import { SubagentRunsState } from '$lib/stores/subagent-runs.svelte'
    import { SUBAGENT_EVENT_TYPES } from '$lib/types/subagent'
    import { artifactPaneState, type PaneContent } from '$lib/stores/artifact-pane.svelte'
    import ThinkingIndicator from '$lib/components/thinking-indicator.svelte'
    import { cn } from '$lib/utils'
    import type { ToolResultBlockParam } from '@anthropic-ai/sdk/resources'
    import * as Tooltip from '$lib/components/ui/tooltip'
    import { type ChatMessage } from '$lib/server/db/schema'
    import type { ContentBlockParam } from '@anthropic-ai/sdk/resources.js'
    import {
        normalizeCitation,
        citationIdFromCitation,
        type NormalizedCitation,
    } from '$lib/utils/citations'
    import {
        buildCitationDocumentIndex,
        resolveCitationDocument,
        type CitationDocumentIndex,
    } from '$lib/utils/citation-documents'
    import SourcesSheet from '$lib/components/sources-sheet.svelte'
    import { afterNavigate, invalidate, invalidateAll } from '$app/navigation'
    import { fade } from 'svelte/transition'
    import { chatActivity } from '$lib/stores/chat-activity.svelte'
    import { ulid } from 'ulid'
    import { page } from '$app/state'
    import UserInput from '$lib/components/user-input.svelte'
    import UploadChip from '$lib/components/upload-chip.svelte'
    import {
        chatImageHint,
        isModelImage,
        previewUrlFor,
        revokePreview,
        withoutUnreadableImages,
    } from '$lib/attachments/images'
    import { InlineAlert } from '$lib/components/app'
    import { apiErrorMessage } from '$lib/api-error'
    import { userPreferences } from '$lib/preferences'
    import { describeChatError, TOKEN_ALLOWANCE_SCOPE } from '$lib/utils/chat-provider-error'
    import { copyTextToClipboard } from '$lib/utils'
    import { getDocumentIconPath, getSourceDisplayName } from '$lib/utils/icons'
    import { SourceType } from '$lib/types'
    import { formatChatTimestamp } from '$lib/utils/datetime'
    import ExtensionSlot from '$lib/extensions/ExtensionSlot.svelte'
    import { z } from 'zod'
    import { setWidgetHost } from '$lib/widgets/context'
    import {
        collectWidgetForms,
        collectWidgetResponses,
        parseWidgetResponse,
        widgetFormKey,
    } from '$lib/widgets/response'
    import WidgetResponseBubble from '$lib/components/widgets/widget-response-bubble.svelte'
    import type { ChatFeedbackType } from '$lib/extensions/types'

    let { data }: PageProps = $props()
    const modelSelectedEvent = z.object({ displayName: z.string().min(1) })
    let chatMessages = $state<ChatMessage[]>([...data.messages])
    // Replies the user had not seen when they came to the chat, or that arrived
    // while the tab was hidden. The divider goes above the first of them.
    let newMessageIds = $state.raw(assistantIdsAfter(data.messages, data.unreadAfterId))
    let newDividerRef: HTMLDivElement | null = $state(null)
    let uploadFilenames = $state<Record<string, string>>({ ...data.uploadFilenames })
    let uploadContentTypes = $state<Record<string, string>>({ ...data.uploadContentTypes })
    const subagents = new SubagentRunsState()

    // An Auto chat has no model until its first run, which announces it on the stream.
    let streamedModel = $state<{ chatId: string; displayName: string } | null>(null)
    let modelLabel = $derived(
        streamedModel?.chatId === data.chat.id
            ? streamedModel.displayName
            : data.chat.modelId === null
              ? 'Auto'
              : data.modelDisplayName,
    )

    let chatProject = $derived(
        data.chat.projectId
            ? (data.projects.find((p) => p.id === data.chat.projectId) ?? null)
            : null,
    )

    async function moveToProject(projectId: string | null) {
        const res = await fetch(`/api/chat/${data.chat.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ projectId }),
        })
        if (res.ok) {
            toast.success(
                projectId
                    ? (data.projects.find((p) => p.id === projectId)?.name ?? 'Chat') + ' updated'
                    : 'Chat removed from project',
            )
            await invalidateAll()
        } else {
            const body = await res.json()
            toast.error(body.error || 'Failed to move chat')
        }
    }

    onDestroy(() => {
        eventSource?.close()
        eventSource = null
        activeStreamChatId = null
        clearReconnectState()
        artifactPaneState.unbind()
        subagents.dispose()
        pendingUploads.forEach(revokePreview)
    })

    afterNavigate(() => {
        subagents.load(data.chat.id)

        const keepActiveStream = eventSource !== null && activeStreamChatId === data.chat.id

        // Tear down an active stream only when it belongs to a different chat.
        // On first navigation into a newly-created chat, onMount may have already
        // opened the EventSource from page.state.stream; closing it here cancels
        // the browser request before the stream can start.
        if (!keepActiveStream) {
            streamRunCounter += 1
            if (eventSource) {
                eventSource.close()
                eventSource = null
            }
            clearReconnectState()
            activeStreamChatId = null
            isStreaming = false
            stopInProgress = false
            error = null
            errorDetail = null
            stopThinkingText()
            chatMessages = [...data.messages]
            newMessageIds = assistantIdsAfter(data.messages, data.unreadAfterId)
            pendingSteeringMessages = []
            branchSelections = {}
            activeStreamingMessageId = null
            editingMessageId = null
            uploadFilenames = { ...data.uploadFilenames }
            uploadContentTypes = { ...data.uploadContentTypes }
            pendingApproval = pendingApprovalFromData()
            oauthEventByToolCallId = {}
            oauthBlockerActive = data.pendingOAuth !== null
            chosenArtifactKey = null
            artifactPaneOpen = false
            lastOpenedArtifact = null
            previewedCitation = null
        }

        // The page stays mounted when the sidebar switches chats; everything the
        // previous chat left behind must go, and the new chat may still be answering.
        if (composerChatId !== null && composerChatId !== data.chat.id) {
            streamStatusChecked = false
            bottomPadding = null
            loadComposerFor(data.chat.id)
            if (!keepActiveStream) {
                if ((page.state as { stream?: boolean }).stream) {
                    streamResponse(data.chat.id)
                } else {
                    void resumeActiveStreamIfNeeded()
                }
            }
            jumpToLatest()
        }
    })

    // The chat the composer's contents belong to; null until mounted.
    let composerChatId: string | null = null

    const draftKey = (chatId: string) => `omni-chat-draft:${chatId}`
    const quoteKey = (chatId: string) => `omni-chat-quote:${chatId}`

    // Switching chats takes the composer's text along only as that chat's draft.
    // Drafts live in sessionStorage, which survives a reload or a discarded tab.
    function loadComposerFor(chatId: string) {
        composerChatId = chatId
        userMessage = sessionStorage.getItem(draftKey(chatId)) ?? ''
        quote = sessionStorage.getItem(quoteKey(chatId))
        mentionedDocs = []
        pendingUploads.forEach(revokePreview)
        pendingUploads = []
        editingMessageId = null
    }

    $effect(() => {
        const text = userMessage
        if (composerChatId === null) return
        if (text.trim()) sessionStorage.setItem(draftKey(composerChatId), text)
        else sessionStorage.removeItem(draftKey(composerChatId))
    })

    $effect(() => {
        const text = quote
        if (composerChatId === null) return
        if (text) sessionStorage.setItem(quoteKey(composerChatId), text)
        else sessionStorage.removeItem(quoteKey(composerChatId))
    })

    let userMessage = $state('')
    let quote = $state<string | null>(null)
    let mentionedDocs = $state<MentionedDocument[]>([])
    let isSending = $state(false)
    let pendingSteeringMessages = $state<PendingSteeringMessage[]>([])

    type UserMessageBlock = OmniUploadBlock | OmniMentionBlock | OmniQuoteBlock | TextBlockParam
    type PendingSteeringMessage = {
        message: ChatMessage
        processed: ProcessedMessage
    }

    type PendingUpload = {
        id: string
        filename: string
        contentType: string
        sizeBytes: number
        uploading: boolean
        previewUrl?: string
    }
    type UploadResponse = {
        id: string
        filename: string
        content_type: string
        size_bytes: number
        created_at: string
    }
    let pendingUploads = $state<PendingUpload[]>([])
    let uploadInputEl: HTMLInputElement | undefined = $state()

    async function handleFilesSelected(files: FileList | File[] | null) {
        if (!files) return
        const accepted = withoutUnreadableImages(
            files,
            data.imageSupport,
            chatImageHint(modelLabel),
        )
        for (const file of accepted) {
            const placeholder: PendingUpload = {
                id: crypto.randomUUID(),
                filename: file.name,
                contentType: file.type,
                sizeBytes: file.size,
                uploading: true,
                previewUrl: previewUrlFor(file),
            }
            pendingUploads.push(placeholder)
            try {
                const fd = new FormData()
                fd.append('file', file)
                const resp = await fetch('/api/uploads', { method: 'POST', body: fd })
                if (!resp.ok) throw new Error('upload failed')
                const data = (await resp.json()) as UploadResponse
                const idx = pendingUploads.findIndex((u) => u.id === placeholder.id)
                if (idx >= 0) {
                    pendingUploads[idx] = {
                        id: data.id,
                        filename: data.filename,
                        contentType: data.content_type || file.type,
                        sizeBytes: data.size_bytes,
                        uploading: false,
                        previewUrl: placeholder.previewUrl,
                    }
                }
            } catch (err) {
                console.error(err)
                revokePreview(placeholder)
                pendingUploads = pendingUploads.filter((u) => u.id !== placeholder.id)
                toast.error(`Failed to upload ${file.name}`, {
                    classes: { title: 'break-all' },
                })
            }
        }
        if (uploadInputEl) uploadInputEl.value = ''
    }

    function removePendingUpload(id: string) {
        const removed = pendingUploads.find((u) => u.id === id)
        if (removed) revokePreview(removed)
        pendingUploads = pendingUploads.filter((u) => u.id !== id)
    }
    let chatContainerRef: HTMLDivElement = $state()!
    let chatContentRef: HTMLDivElement = $state()!
    let composerRef: HTMLDivElement
    let lastUserMessageRef: HTMLDivElement | null = $state(null)
    let chatAreaRef: HTMLDivElement | undefined = $state()
    let userInputRef: ReturnType<typeof UserInput>

    const coarsePointer = new MediaQuery('pointer: coarse')

    // On a phone, focusing the composer opens the keyboard over the answer
    // that just arrived, so there the user taps into it when they want to reply.
    function focusComposer() {
        if (!coarsePointer.current) userInputRef?.focus()
    }

    let isStreaming = $state(false)
    let stopInProgress = $state(false)
    let error = $state<string | null>(null)
    let errorDetail = $state<string | null>(null)
    let eventSource: EventSource | null = $state(null)
    let activeStreamChatId: string | null = null
    let streamRunCounter = 0

    // --- Stream resilience (reconnect after a backgrounded tab / transient drop) ---
    // The server keeps the run alive and buffered, so we reconnect from the last
    // received offset (SSE Last-Event-ID) and resume seamlessly instead of failing.
    let streamLastEventId: string | null = null
    let reconnectAttempts = 0
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let streamWatchdog: ReturnType<typeof setInterval> | null = null
    let lastStreamEventAt = 0
    // Re-opens the active chat's stream from streamLastEventId; set by streamResponse.
    let reconnectStream: (() => void) | null = null
    const MAX_RECONNECT_ATTEMPTS = 6
    // omni-ai sends a heartbeat every 15 s. While the page is in use, only a gap
    // of two missed heartbeats means a dead socket: a slow mobile network can
    // delay one, and a needless reconnect makes the answer replay.
    const STREAM_STALL_MS = 35000
    // On returning to a backgrounded tab the socket is often dead without saying
    // so; there, one missed heartbeat is enough reason to reconnect.
    const STREAM_RESUME_STALL_MS = 20000
    // 'start' asks omni-ai to answer the chat (it starts a run if none is
    // active); 'resume' only attaches to the run that is, or just was, active.
    type StreamMode = 'start' | 'resume'

    function clearReconnectState() {
        reconnectAttempts = 0
        streamLastEventId = null
        reconnectStream = null
        if (reconnectTimer) {
            clearTimeout(reconnectTimer)
            reconnectTimer = null
        }
        if (streamWatchdog) {
            clearInterval(streamWatchdog)
            streamWatchdog = null
        }
    }

    type StreamErrorPayload = ChatStreamError

    function assistantIdsAfter(messages: ChatMessage[], messageId: string | null): Set<string> {
        const seen = messages.find((m) => m.id === messageId)
        if (!seen) return new Set()
        return new Set(
            messages
                .filter(
                    (m) => m.message.role === 'assistant' && m.messageSeqNum > seen.messageSeqNum,
                )
                .map((m) => m.id),
        )
    }

    function markReadIfVisible(chatId: string) {
        if (document.visibilityState === 'visible') void chatActivity.markRead(chatId)
    }

    let openChatId = $derived(data.chat.id)
    $effect(() => {
        const chatId = openChatId
        untrack(() => markReadIfVisible(chatId))
        return () => markReadIfVisible(chatId)
    })

    async function resumeActiveStreamIfNeeded() {
        if (isStreaming || eventSource) return
        const chatId = data.chat.id
        try {
            const status = await fetchChatStreamStatus(chatId)
            // Another chat may be open by now, or a stream started meanwhile.
            if (data.chat.id !== chatId || isStreaming || eventSource) return
            if (status?.running) {
                streamResponse(chatId, 'resume')
            } else if (status?.pendingSteering) {
                streamResponse(chatId)
            } else if (status?.resumable) {
                // A run that ended recently may have saved its answer after
                // this page's messages were loaded.
                await reloadPersistedMessages(chatId)
            }
        } catch (err) {
            console.warn('Failed to check chat stream status', err)
        } finally {
            if (data.chat.id === chatId) streamStatusChecked = true
        }
    }

    // Set once we know whether omni-ai is answering this chat, so that a last
    // message without a response can be told apart from one still starting.
    let streamStatusChecked = $state(false)

    // Used when the stream can no longer say how the run ended (its buffer
    // expired, or it had already finished): the database has the outcome.
    async function reloadPersistedMessages(chatId: string) {
        // When another refresh starts, SvelteKit drops this one and resolves it
        // before the page has the new data, so ask again until it does.
        const staleMessages = data.messages
        for (let attempt = 0; attempt < 5; attempt++) {
            await invalidate(`app:chat:${chatId}`)
            if (data.chat.id !== chatId || isStreaming || eventSource) return
            if (data.messages !== staleMessages) break
        }
        chatMessages = [...data.messages]
        // Queued messages the run saved without the stream reporting it.
        pendingSteeringMessages = pendingSteeringMessages.filter(
            (pending) => !data.messages.some((m) => m.id === pending.message.id),
        )
        uploadFilenames = { ...data.uploadFilenames }
        uploadContentTypes = { ...data.uploadContentTypes }
        pendingApproval = pendingApprovalFromData()
        oauthBlockerActive = data.pendingOAuth !== null
    }

    async function resumePendingSteeringAfterTerminal(chatId: string) {
        if (pendingSteeringMessages.length === 0) return
        for (let attempt = 0; attempt < 50; attempt++) {
            if (isStreaming || eventSource) return
            try {
                const status = await fetchChatStreamStatus(chatId)
                if (status && !status.running && status.pendingSteering) {
                    streamResponse(chatId)
                    return
                }
            } catch (err) {
                console.warn('Failed to check pending steering status', err)
                return
            }
            await new Promise((resolve) => setTimeout(resolve, 100))
        }
    }

    function streamErrorDetail(error: ChatStreamError): string | null {
        if (error.usageDenied) {
            const resetsAt = error.usageDenied.resetsAt
            return resetsAt
                ? `Resets ${new Date(resetsAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`
                : null
        }
        const detailParts = [
            error.provider,
            error.model,
            error.statusCode ? `HTTP ${error.statusCode}` : null,
        ].filter((part): part is string => !!part)
        return detailParts.length ? detailParts.join(' · ') : null
    }

    function streamErrorMessage(event: MessageEvent<string>): {
        message: string
        detail: string | null
    } {
        try {
            const payload = JSON.parse(event.data) as StreamErrorPayload
            return {
                message: payload.message,
                detail: streamErrorDetail(payload),
            }
        } catch {
            return {
                message: event.data || 'Failed to generate response. Please try again.',
                detail: null,
            }
        }
    }

    const defaultVerbs = ['Thinking', 'Reasoning', 'Analyzing', 'Processing']
    const slowMessages = [
        'Still working',
        'This is taking a bit longer',
        'Almost there',
        'Still thinking',
    ]

    const toolVerbMap: Record<string, string[]> = {
        search: ['Searching', 'Looking it up', 'Digging through results'],
        search_documents: ['Searching', 'Looking it up', 'Digging through results'],
        web_search: ['Searching the web', 'Checking public sources'],
        fetch_web_page: ['Fetching web page', 'Reading web page'],
        read_document: ['Reading document', 'Reviewing document'],
        search_people: ['Searching people', 'Checking directory'],
        tool_search: ['Searching tools', 'Finding tools'],
        load_tool: ['Loading tool', 'Preparing tool'],
        load_tool_set: ['Loading tool set', 'Preparing tools'],
        skill_search: ['Searching skills', 'Finding guidance'],
        load_skill: ['Loading skill', 'Reading guidance'],
        write_file: ['Writing file', 'Preparing file'],
        read_file: ['Reading file', 'Opening file'],
        run_bash: ['Running command', 'Executing'],
        run_python: ['Running code', 'Executing script'],
        present_artifact: ['Preparing result', 'Finalizing'],
        render_widget: ['Building widget', 'Laying it out'],
        send_email: ['Sending email', 'Preparing email'],
        get_settings: ['Checking settings'],
        get_sync_history: ['Checking sync history'],
        change_setting: ['Changing the setting'],
        list_scheduled_tasks: ['Checking scheduled tasks'],
        create_scheduled_task: ['Scheduling the task'],
        update_scheduled_task: ['Changing the task'],
    }

    let thinkingText = $state(defaultVerbs[0])
    let isCompacting = $state(false)
    let thinkingVerbIndex = 0
    let thinkingRotateInterval: ReturnType<typeof setInterval> | null = null
    let thinkingSlowTimer: ReturnType<typeof setTimeout> | null = null
    let lastToolContext: string | null = null

    function pickRandom(arr: string[]): string {
        return arr[Math.floor(Math.random() * arr.length)]
    }

    function getThinkingVerbs(): string[] {
        if (lastToolContext && toolVerbMap[lastToolContext]) {
            return toolVerbMap[lastToolContext]
        }
        return defaultVerbs
    }

    function updateThinkingForTool(toolName: string) {
        lastToolContext = toolName
        const verbs = toolVerbMap[toolName]
        if (verbs) {
            thinkingText = pickRandom(verbs)
        } else {
            thinkingText = 'Working'
        }
        // Reset the slow timer since we just got new activity
        if (thinkingSlowTimer) {
            clearTimeout(thinkingSlowTimer)
            thinkingSlowTimer = setTimeout(() => {
                if (thinkingRotateInterval) clearInterval(thinkingRotateInterval)
                thinkingRotateInterval = null
                thinkingText = pickRandom(slowMessages)
            }, 15000)
        }
    }

    function updateThinkingForText() {
        if (lastToolContext) {
            lastToolContext = null
            thinkingText = pickRandom(defaultVerbs)
        }
    }

    function startThinkingText() {
        isCompacting = false
        lastToolContext = null
        thinkingVerbIndex = Math.floor(Math.random() * defaultVerbs.length)
        thinkingText = defaultVerbs[thinkingVerbIndex]
        thinkingRotateInterval = setInterval(() => {
            const verbs = getThinkingVerbs()
            thinkingVerbIndex = (thinkingVerbIndex + 1) % verbs.length
            thinkingText = verbs[thinkingVerbIndex]
        }, 4000)
        thinkingSlowTimer = setTimeout(() => {
            if (thinkingRotateInterval) clearInterval(thinkingRotateInterval)
            thinkingRotateInterval = null
            thinkingText = pickRandom(slowMessages)
        }, 15000)
    }

    function stopThinkingText() {
        isCompacting = false
        if (thinkingRotateInterval) {
            clearInterval(thinkingRotateInterval)
            thinkingRotateInterval = null
        }
        if (thinkingSlowTimer) {
            clearTimeout(thinkingSlowTimer)
            thinkingSlowTimer = null
        }
        lastToolContext = null
    }

    let copiedMessageId = $state<number | null>(null)
    let messageFeedback = $state<Record<string, 'upvote' | 'downvote'>>({})
    function pendingApprovalFromData(): ApprovalRequiredEvent | null {
        const approvals = data.pendingApprovals.length > 0 ? data.pendingApprovals : []
        const first = approvals[0]
        if (!first) return null

        const mapped = approvals.map((approval) => ({
            approval_id: approval.id,
            tool_name: approval.toolName,
            tool_input: approval.toolInput as Record<string, unknown>,
            tool_call_id: approval.chatToolCallId ?? '',
            source_id: approval.sourceId,
            source_type: approval.sourceType,
            agent_run_id: approval.agentRunId,
            subagent_title: approval.subagentTitle,
            review_reason: approval.reviewReason,
            can_always_allow: approval.actionName !== null,
        }))

        return {
            ...mapped[0],
            approvals: mapped,
        }
    }

    let pendingApproval = $state<ApprovalRequiredEvent | null>(pendingApprovalFromData())
    // Live OAuth metadata indexed by tool_call_id. The SSE oauth_required
    // event carries a friendly source display name.
    let oauthEventByToolCallId = $state<Record<string, OAuthRequiredEvent>>({})
    // Calls that ran without asking since the page loaded, by tool call id.
    let liveAutomaticApprovals = $state.raw<Record<string, AutomaticApproval>>({})
    let oauthBlockerActive = $state(data.pendingOAuth !== null)

    function oauthRequiredFromEvent(event: OAuthRequiredEvent): OAuthRequired {
        return {
            approvalId: event.approval_id,
            chatId: data.chat.id,
            sourceId: event.source_id,
            sourceType: event.source_type,
            sourceDisplayName:
                event.source_display_name ??
                getSourceDisplayName(event.source_type as SourceType) ??
                event.source_type,
            provider: event.provider,
            oauthStartUrl: event.oauth_start_url,
            subagentTitle: event.subagent_title,
            status: 'pending',
        }
    }
    let editingMessageId = $state<string | null>(null)
    let editingContent = $state('')
    // Tracks user's branch choices: parentId -> chosen childId
    let branchSelections = $state<Record<string, string>>({})
    let activeStreamingMessageId = $state<string | null>(null)
    let isAwayFromBottom = $state(false)
    let showTopShadow = $state(false)
    // The Tailwind class supplies the minimum. A numeric override is used only when
    // the scroll position requires more room than the composer spacing provides.
    let minChatBottomPadding = $state<number | null>(null)
    let bottomPadding = $state<number | null>(null)

    let processedMessages = $derived(processMessagesStable(chatMessages))
    let awaitingResponse = $derived(
        streamStatusChecked &&
            !isStreaming &&
            !isSending &&
            !pendingApproval &&
            !oauthBlockerActive &&
            !error &&
            pendingSteeringMessages.length === 0 &&
            processedMessages.at(-1)?.role === 'user',
    )
    let widgetForms = $derived(collectWidgetForms(processedMessages))
    let widgetResponses = $derived(collectWidgetResponses(processedMessages))
    setWidgetHost({
        sendMessage: (text) => handleSubmit(ulid(), text),
        responseFor: (widgetId, formId) =>
            widgetResponses.get(widgetFormKey(widgetId, formId)) ?? null,
    })
    let firstNewMessageIndex = $derived(
        processedMessages.findIndex(
            (m) => m.role === 'assistant' && m.sourceMessageIds.some((id) => newMessageIds.has(id)),
        ),
    )
    let lastUserMessageIndex = $derived(processedMessages.findLastIndex((m) => m.role === 'user'))
    let assistantMessageIds = $derived(
        processedMessages.filter((m) => m.role === 'assistant').map((m) => m.origMessageId),
    )

    // Artifact side-pane state. Panel-mode artifacts (everything that is not an
    // image) are collected across the conversation; chips in the message rows
    // and the pane itself share this single registry.
    let panelArtifacts = $derived(collectPanelArtifacts(processedMessages))
    // Artifact chosen by the user; while a run streams new artifacts in and the
    // pane is open, the pane follows the newest one instead.
    let chosenArtifactKey = $state<string | null>(null)
    let artifactPaneOpen = $state(false)
    // A cited source without a link, previewed in the pane instead of an artifact.
    let previewedCitation = $state<NormalizedCitation | null>(null)
    let activeArtifactKey = $derived(
        isStreaming && artifactPaneOpen && !previewedCitation && panelArtifacts.length > 0
            ? (panelArtifacts[panelArtifacts.length - 1]?.key ?? chosenArtifactKey)
            : chosenArtifactKey,
    )
    let activeArtifact = $derived(
        panelArtifacts.find((artifact) => artifact.key === activeArtifactKey) ?? null,
    )
    // Keeps the artifact available while the pane slides out (the derived
    // active artifact is null once the pane is closed).
    let lastOpenedArtifact = $state<ArtifactData | null>(null)

    function toggleArtifactPane(artifact: ArtifactData) {
        if (artifactPaneOpen && chosenArtifactKey === artifact.key) {
            closeArtifactPane()
        } else {
            lastOpenedArtifact = artifact
            chosenArtifactKey = artifact.key
            previewedCitation = null
            artifactPaneOpen = true
        }
    }

    function previewCitation(citation: NormalizedCitation) {
        previewedCitation = citation
        chosenArtifactKey = null
        artifactPaneOpen = true
    }

    function closeArtifactPane() {
        artifactPaneOpen = false
        chosenArtifactKey = null
    }

    // Called by the layout when the pane's slide-out transition ends; the
    // content is cleared, which unmounts the pane in the layout.
    function closeArtifactPaneFinished() {
        lastOpenedArtifact = null
        previewedCitation = null
    }

    function paneContent(): PaneContent | null {
        if (previewedCitation) return { kind: 'citation', citation: previewedCitation }
        const artifact = activeArtifact ?? lastOpenedArtifact
        return artifact ? { kind: 'artifact', artifact } : null
    }

    // The streaming assistant message doubles as its own progress indicator once
    // it has anything visible (a tool call row or response text). Only show the
    // standalone loader while a response is starting and there is nothing to
    // display yet.
    let streamingContentVisible = $derived.by(() => {
        if (!isStreaming) return false
        const lastMessage = processedMessages[processedMessages.length - 1]
        if (!lastMessage || lastMessage.role !== 'assistant') return false
        return lastMessage.content.some((block) => {
            if (block.type === 'tool') return true
            if (block.type === 'text') {
                return stripThinkingContent(block.text, 'thinking').trim().length > 0
            }
            return false
        })
    })

    async function copyMessageToClipboard(message: ProcessedMessage) {
        const content = message.content
            .map((block) => {
                if (block.type === 'text') {
                    // Citation markers only mean something to the renderer.
                    return stripThinkingContent(block.text, 'thinking')
                        .replace(/\s*\{omni-cit:[^}]+\}/g, '')
                        .trim()
                } else if (block.type === 'tool') {
                    const toolBlock = block as ToolMessageContent

                    if (toolBlock.toolResult?.content && toolBlock.toolResult.content.length > 0) {
                        let toolText = 'Sources:'
                        toolBlock.toolResult.content.forEach((result) => {
                            toolText += `\n• ${result.title} - ${result.source}`
                        })
                        return toolText
                    }
                    if (toolBlock.actionResult) {
                        return toolBlock.actionResult.text
                    }
                }
                return ''
            })
            .filter((text) => text.length > 0)
            .join('\n\n')

        try {
            await copyTextToClipboard(content)
            copiedMessageId = message.id
            setTimeout(() => {
                copiedMessageId = null
            }, 2000)
        } catch (error) {
            console.error('Failed to copy message:', error)
            toast.error("Couldn't copy the message")
        }
    }

    async function handleStop() {
        if (stopInProgress) return

        // The run is decoupled from this connection, so closing the EventSource
        // is no longer enough — tell the server to actually stop generating.
        // Keep the stream open until omni-ai emits end_of_stream for the partial
        // assistant message it persisted on cancellation.
        const stopChatId = activeStreamChatId ?? data.chat.id
        stopInProgress = true
        error = null
        errorDetail = null
        stopThinkingText()

        try {
            const response = await fetch(`/api/chat/${stopChatId}/stop`, { method: 'POST' })
            if (!response.ok) {
                console.error('Failed to stop stream', { status: response.status })
                toast.error("Couldn't stop the response. Try again.")
                stopInProgress = false
            }
        } catch (err) {
            console.error('Failed to stop stream:', err)
            toast.error("Couldn't stop the response. Check your connection and try again.")
            stopInProgress = false
        }
    }

    async function handleFeedback(
        messageId: string,
        feedbackType: ChatFeedbackType,
    ): Promise<boolean> {
        try {
            const response = await fetch(
                `/api/chat/${data.chat.id}/messages/${messageId}/feedback`,
                {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({ feedbackType }),
                },
            )
            if (!response.ok) {
                throw new Error(`Feedback request failed with status ${response.status}`)
            }

            messageFeedback[messageId] = feedbackType
            return true
        } catch (error) {
            console.error('Failed to submit feedback:', error)
            toast.error("Couldn't save your feedback. Try again.")
            return false
        }
    }

    // Assumption: only one thinking tag in the input
    // AWS Nova Pro returns content <thinking> tags that is just superfluous, so get rid of it
    function stripThinkingContent(messageStr: string, thinkingTagName: string): string {
        const startTagIdx = messageStr.indexOf(`<${thinkingTagName}>`)
        if (startTagIdx === -1) {
            return messageStr
        }

        const endTagIdx = messageStr.indexOf(`</${thinkingTagName}>`, startTagIdx)
        if (endTagIdx === -1) {
            return messageStr.slice(0, startTagIdx)
        }

        const res =
            messageStr.slice(0, startTagIdx) +
            messageStr.slice(endTagIdx + thinkingTagName.length + 3)
        return res
    }

    // The index only reads tool calls, tool results and mentions. Streamed text
    // replaces chatMessages but keeps those blocks, so it reuses the last index:
    // a new one re-mounts the citation cards of every answer in the chat.
    let citationIndexCache: { blocks: ContentBlockParam[]; index: CitationDocumentIndex } | null =
        null
    let citationDocumentIndex = $derived.by(() => {
        const messages = getDisplayPath(chatMessages).map((message) => message.message)
        const blocks = messages.flatMap((message) =>
            Array.isArray(message.content)
                ? (message.content as ContentBlockParam[]).filter((block) => block.type !== 'text')
                : [],
        )
        if (citationIndexCache && sameItems(citationIndexCache.blocks, blocks)) {
            return citationIndexCache.index
        }
        const index = buildCitationDocumentIndex(messages)
        citationIndexCache = { blocks, index }
        return index
    })

    function resolveCitation(citation: TextCitationParam): NormalizedCitation {
        return normalizeCitation(citation, resolveCitationDocument(citationDocumentIndex, citation))
    }

    function collectSources(message: ProcessedMessage): NormalizedCitation[] {
        const sources = new Map<string, NormalizedCitation>()
        for (const block of message.content) {
            if (block.type === 'text' && block.citations) {
                for (const citation of block.citations) {
                    const source = resolveCitation(citation)
                    if (!sources.has(source.sourceId)) sources.set(source.sourceId, source)
                }
            }
        }
        return [...sources.values()]
    }

    // Groups messages by parentId, sorted by seq num within each group
    function buildChildrenMap(messages: ChatMessage[]): Map<string | null, ChatMessage[]> {
        const childrenMap = new Map<string | null, ChatMessage[]>()
        for (const msg of messages) {
            const parentKey = msg.parentId ?? null
            if (!childrenMap.has(parentKey)) {
                childrenMap.set(parentKey, [])
            }
            childrenMap.get(parentKey)!.push(msg)
        }
        for (const children of childrenMap.values()) {
            children.sort((a, b) => a.messageSeqNum - b.messageSeqNum)
        }
        return childrenMap
    }

    // Build the display path from the message tree based on branch selections
    function getDisplayPath(chatMessages: ChatMessage[]): ChatMessage[] {
        if (chatMessages.length === 0) return []

        const childrenMap = buildChildrenMap(chatMessages)

        // Walk from root, choosing branches based on branchSelections or defaulting to the child with highest seq num
        const path: ChatMessage[] = []
        const roots = childrenMap.get(null) || []
        if (roots.length === 0) return []

        // Pick root (there should be only one, but default to highest seq num)
        let current: ChatMessage = branchSelections['.root']
            ? roots.find((r) => r.id === branchSelections['.root']) || roots[roots.length - 1]
            : roots[roots.length - 1]

        const visited = new Set<string>()
        while (current) {
            if (visited.has(current.id)) {
                console.error('getDisplayPath: message tree cycle detected at', current.id)
                break
            }
            visited.add(current.id)
            path.push(current)
            const children = childrenMap.get(current.id)
            if (!children || children.length === 0) break

            const selectedChildId = branchSelections[current.id]
            if (selectedChildId) {
                const selected = children.find((c) => c.id === selectedChildId)
                current = selected || children[children.length - 1]
            } else {
                // Default: pick child with highest seq num (active branch)
                current = children[children.length - 1]
            }
        }

        return path
    }

    // Compute sibling info for each message in the display path
    function computeSiblingInfo(
        chatMessages: ChatMessage[],
    ): Map<string, { siblingIds: string[]; siblingIndex: number }> {
        const childrenMap = buildChildrenMap(chatMessages)

        const result = new Map<string, { siblingIds: string[]; siblingIndex: number }>()
        for (const [, siblings] of childrenMap) {
            const ids = siblings.map((s) => s.id)
            for (let i = 0; i < siblings.length; i++) {
                result.set(siblings[i].id, { siblingIds: ids, siblingIndex: i })
            }
        }
        return result
    }

    function nextMessageSeqNum(messages: ChatMessage[]): number {
        return Math.max(0, ...messages.map((message) => message.messageSeqNum)) + 1
    }

    function branchSelectionKey(parentId: string | null | undefined): string {
        return parentId ?? '.root'
    }

    function selectBranch(parentId: string | null | undefined, messageId: string) {
        branchSelections[branchSelectionKey(parentId)] = messageId
    }

    function switchBranch(parentId: string | null, direction: 'prev' | 'next') {
        const parentKey = parentId ?? null
        const childrenMap = buildChildrenMap(chatMessages)

        const siblings = childrenMap.get(parentKey)
        if (!siblings || siblings.length <= 1) return

        const selectionKey = branchSelectionKey(parentKey)
        const currentId = branchSelections[selectionKey]
        let currentIdx = currentId
            ? siblings.findIndex((s) => s.id === currentId)
            : siblings.length - 1
        if (currentIdx === -1) currentIdx = siblings.length - 1

        const newIdx =
            direction === 'prev'
                ? Math.max(0, currentIdx - 1)
                : Math.min(siblings.length - 1, currentIdx + 1)

        branchSelections[selectionKey] = siblings[newIdx].id
        activeStreamingMessageId = null
        // Clear downstream selections so we follow the default (active) path from here
        clearDownstreamSelections(siblings[newIdx].id)
    }

    function clearDownstreamSelections(fromId: string) {
        const childrenMap = buildChildrenMap(chatMessages)

        const queue = [fromId]
        while (queue.length > 0) {
            const id = queue.shift()!
            delete branchSelections[id]
            const children = childrenMap.get(id) || []
            for (const child of children) {
                queue.push(child.id)
            }
        }
    }

    async function handleEdit(origMessageId: string, newContent: string) {
        editingMessageId = null
        const trimmedContent = newContent.trim()
        const response = await fetch(`/api/chat/${data.chat.id}/messages/${origMessageId}/edit`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ content: trimmedContent }),
        })

        if (!response.ok) {
            if (response.status === 409) {
                void resumeActiveStreamIfNeeded()
                toast.info('The previous response is still in progress. Reconnecting to it now.')
            } else {
                console.error('Failed to edit message')
                toast.error('Could not retry the message')
            }
            return
        }

        const { messageId, message } = (await response.json()) as {
            messageId: string
            message: ChatMessage['message']
        }

        // Use the server-built message so retry/edit preserves the original
        // mention and upload blocks exactly.
        const origMsg = chatMessages.find((m) => m.id === origMessageId)
        const parentKey = branchSelectionKey(origMsg?.parentId)

        const newUserMessage: ChatMessage = {
            id: messageId,
            chatId: data.chat.id,
            parentId: origMsg?.parentId ?? null,
            message,
            contentText: trimmedContent,
            error: null,
            messageSeqNum: nextMessageSeqNum(chatMessages),
            createdAt: new Date(),
        }
        chatMessages = [...chatMessages, newUserMessage]

        // Select the new branch. Pending interventions belong to the abandoned
        // branch below the edited message, so clear their local UI state before
        // starting the replay stream for this branch.
        branchSelections[parentKey] = messageId
        clearDownstreamSelections(messageId)
        pendingApproval = null
        oauthEventByToolCallId = {}
        oauthBlockerActive = false

        streamResponse(data.chat.id)
    }

    // Converts messages into a format that makes it easy to render the messages
    // E.g., combines multiple content blocks into a single content block, handles citations, etc.
    function processMessages(chatMessages: ChatMessage[]): ProcessedMessage[] {
        let result: ProcessedMessage[] = []
        const siblingInfo = computeSiblingInfo(chatMessages)
        const displayPath = getDisplayPath(chatMessages)

        const addMessage = (message: ProcessedMessage) => {
            const lastMessage = result[result.length - 1]
            const messageIndex =
                lastMessage && lastMessage.role === message.role ? result.length - 1 : result.length

            const sourceMessageIds =
                lastMessage && lastMessage.role === message.role
                    ? [...lastMessage.sourceMessageIds, ...message.sourceMessageIds]
                    : [...message.sourceMessageIds]

            const branchSource =
                message.siblingIds && message.siblingIds.length > 1
                    ? message
                    : lastMessage?.siblingIds && lastMessage.siblingIds.length > 1
                      ? lastMessage
                      : message

            let messageToUpdate: ProcessedMessage =
                lastMessage && lastMessage.role === message.role
                    ? {
                          ...lastMessage,
                          sourceMessageIds,
                          renderKey: lastMessage.renderKey,
                          origMessageId: message.origMessageId,
                          parentMessageId: branchSource.parentMessageId,
                          siblingIds: branchSource.siblingIds,
                          siblingIndex: branchSource.siblingIndex,
                          createdAt: message.createdAt,
                          startedAt: lastMessage.startedAt ?? lastMessage.createdAt,
                          completedAt: message.completedAt ?? message.createdAt,
                          content: [...lastMessage.content],
                          // A later error row that merges into this display
                          // message (e.g. after a tool-call turn) must not lose
                          // its persisted error.
                          error: message.error ?? lastMessage.error,
                      }
                    : {
                          id: result.length,
                          sourceMessageIds,
                          renderKey: sourceMessageIds[0],
                          origMessageId: message.origMessageId,
                          role: message.role,
                          content: [] as MessageContent,
                          parentMessageId: message.parentMessageId,
                          siblingIds: message.siblingIds,
                          siblingIndex: message.siblingIndex,
                          createdAt: message.createdAt,
                          startedAt: message.startedAt ?? message.createdAt,
                          completedAt: message.completedAt ?? message.createdAt,
                          error: message.error ?? null,
                      }

            result =
                messageIndex === result.length
                    ? [...result, messageToUpdate]
                    : [
                          ...result.slice(0, messageIndex),
                          messageToUpdate,
                          ...result.slice(messageIndex + 1),
                      ]

            for (const [blockIdx, block] of message.content.entries()) {
                const lastBlock = messageToUpdate.content[messageToUpdate.content.length - 1]
                const crossesMessageBoundary =
                    blockIdx === 0 && lastMessage && lastMessage.role === message.role
                const textSeparator = crossesMessageBoundary ? '\n\n' : ''
                const nextContent: MessageContent =
                    lastBlock && lastBlock.type === 'text' && block.type === 'text'
                        ? [
                              ...messageToUpdate.content.slice(0, -1),
                              {
                                  ...lastBlock,
                                  text: lastBlock.text + textSeparator + block.text,
                                  citations: block.citations
                                      ? [...(lastBlock.citations ?? []), ...block.citations]
                                      : lastBlock.citations
                                        ? [...lastBlock.citations]
                                        : undefined,
                              },
                          ]
                        : [
                              ...messageToUpdate.content,
                              {
                                  ...block,
                                  id: messageToUpdate.content.length,
                              },
                          ]

                messageToUpdate = {
                    ...messageToUpdate,
                    content: nextContent,
                }
                result = [
                    ...result.slice(0, messageIndex),
                    messageToUpdate,
                    ...result.slice(messageIndex + 1),
                ]
            }
        }

        // `toolResult` here is the search-shape variant ({title, source, source_type}
        // pulled from `search_result` content blocks). Search tools render that
        // shape; everything else surfaces output via actionResult / oauthRequired
        // and should stay as a compact status row.
        const SEARCH_TOOLS = new Set(['search', 'search_documents', 'web_search'])
        const updateToolBlock = (
            toolUseId: string,
            updateBlock: (block: ToolMessageContent) => ToolMessageContent,
        ) => {
            for (let messageIdx = 0; messageIdx < result.length; messageIdx++) {
                const message = result[messageIdx]
                if (message.role !== 'assistant') continue

                const blockIdx = message.content.findIndex(
                    (block) => block.type === 'tool' && block.toolUse.id === toolUseId,
                )
                if (blockIdx === -1) continue

                const block = message.content[blockIdx]
                if (block.type !== 'tool') return

                const nextMessage = {
                    ...message,
                    content: [
                        ...message.content.slice(0, blockIdx),
                        updateBlock(block),
                        ...message.content.slice(blockIdx + 1),
                    ],
                }
                result = [
                    ...result.slice(0, messageIdx),
                    nextMessage,
                    ...result.slice(messageIdx + 1),
                ]
                return
            }
        }

        const updateToolResults = (
            toolResult: ToolMessageContent['toolResult'],
            isError: boolean,
        ) => {
            if (!toolResult) return
            updateToolBlock(toolResult.toolUseId, (block) =>
                SEARCH_TOOLS.has(block.toolUse.name)
                    ? { ...block, toolResult, status: isError ? 'failed' : 'completed' }
                    : block,
            )
        }

        const updateActionResult = (actionResult: {
            toolUseId: string
            text: string
            isError: boolean
        }) => {
            const { isError, ...result } = actionResult
            updateToolBlock(actionResult.toolUseId, (block) => ({
                ...block,
                actionResult: result,
                status: isError ? 'failed' : 'completed',
                oauthRequired: undefined,
            }))
        }

        const updateOAuthRequired = (toolUseId: string, oauthRequired: OAuthRequired) => {
            updateToolBlock(toolUseId, (block) => ({ ...block, oauthRequired }))
        }

        const updateApprovalRequired = (toolUseId: string, approvalId: string) => {
            updateToolBlock(toolUseId, (block) => ({
                ...block,
                approval: { approvalId, status: ToolApprovalStatus.Pending },
            }))
        }

        for (let i = 0; i < displayPath.length; i++) {
            const chatMsg = displayPath[i]
            const message = chatMsg.message
            const info = siblingInfo.get(chatMsg.id)

            if (isUserMessage(message)) {
                // User messages may contain text blocks plus omni_upload document/image blocks.
                const userMessageContent: MessageContent =
                    typeof message.content === 'string'
                        ? [{ id: 0, type: 'text', text: message.content }]
                        : (
                              message.content as Array<
                                  | ContentBlockParam
                                  | OmniUploadBlock
                                  | OmniMentionBlock
                                  | OmniQuoteBlock
                              >
                          )
                              .map((b, bi): MessageContent[number] | null => {
                                  if (b.type === 'text') {
                                      return { id: bi, type: 'text', text: b.text }
                                  }
                                  if (
                                      (b.type === 'document' || b.type === 'image') &&
                                      'source' in b &&
                                      b.source.type === 'omni_upload'
                                  ) {
                                      return {
                                          id: bi,
                                          type: 'upload',
                                          uploadId: b.source.upload_id,
                                      }
                                  }
                                  if (
                                      b.type === 'document' &&
                                      'source' in b &&
                                      b.source.type === 'omni_quote'
                                  ) {
                                      return { id: bi, type: 'quote', text: b.source.text }
                                  }
                                  if (
                                      b.type === 'document' &&
                                      'source' in b &&
                                      b.source.type === 'omni_mention'
                                  ) {
                                      return {
                                          id: bi,
                                          type: 'mention',
                                          documentId: b.source.document_id,
                                          title: b.source.title,
                                          sourceType: b.source.source_type,
                                          contentType: b.source.content_type,
                                      }
                                  }
                                  return null
                              })
                              .filter((b): b is MessageContent[number] => b !== null)

                const processedUserMessage: ProcessedMessage = {
                    id: result.length,
                    sourceMessageIds: [chatMsg.id],
                    renderKey: chatMsg.id,
                    origMessageId: chatMsg.id,
                    role: 'user',
                    content: userMessageContent,
                    parentMessageId: chatMsg.parentId ?? undefined,
                    siblingIds: info?.siblingIds,
                    siblingIndex: info?.siblingIndex,
                    createdAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                    startedAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                    completedAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                }

                addMessage(processedUserMessage)
            } else {
                // Here we handle both assistant messages (with possible tool uses) and also user messages that contain tool results
                const processedMessage: ProcessedMessage = {
                    id: result.length,
                    sourceMessageIds: [chatMsg.id],
                    renderKey: chatMsg.id,
                    origMessageId: chatMsg.id,
                    role: 'assistant',
                    content: [],
                    parentMessageId: chatMsg.parentId ?? undefined,
                    siblingIds: info?.siblingIds,
                    siblingIndex: info?.siblingIndex,
                    createdAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                    startedAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                    completedAt:
                        chatMsg.createdAt instanceof Date
                            ? chatMsg.createdAt
                            : new Date(chatMsg.createdAt),
                    error: chatMsg.error ?? null,
                }

                const contentBlocks = Array.isArray(message.content)
                    ? message.content
                    : [{ type: 'text', text: message.content } as TextBlockParam]
                const hasToolResult = contentBlocks.some((block) => block.type === 'tool_result')

                // Tool-result rows carry completion data for tool blocks rendered by an
                // earlier assistant row. Add the empty display row first so those blocks
                // are available to the result update callbacks below.
                if (hasToolResult) addMessage(processedMessage)

                for (let blockIdx = 0; blockIdx < contentBlocks.length; blockIdx++) {
                    const block = contentBlocks[blockIdx]
                    if (block.type === 'text') {
                        let citationTxt = ''
                        for (const citation of block.citations || []) {
                            citationTxt += `{omni-cit:${encodeURIComponent(citationIdFromCitation(citation))}}`
                        }
                        processedMessage.content.push({
                            id: processedMessage.content.length,
                            type: 'text',
                            text: (() => {
                                // Anthropic inlines 【source】 markers into block.text when
                                // citations are enabled. Replace them with clean [source] so
                                // the readable IMAP label is not shown raw with unicode brackets.
                                const cleaned = block.text.replace(/【([^】]*)】/g, '[$1]')
                                return citationTxt ? `${cleaned} ${citationTxt}` : cleaned
                            })(),
                            citations: block.citations ? [...block.citations] : undefined,
                        })
                    } else {
                        // Tool use or result
                        if (block.type === 'tool_use') {
                            // Tool use always comes first, so we create the corresponding output block
                            const toolMsgContent: ToolMessageContent = {
                                id: 0,
                                type: 'tool',
                                status: 'running',
                                batchId: chatMsg.id,
                                toolUse: {
                                    id: block.id,
                                    name: block.name,
                                    input: block.input,
                                },
                            }

                            const liveOAuth = oauthEventByToolCallId[block.id]
                            if (liveOAuth) {
                                toolMsgContent.oauthRequired = oauthRequiredFromEvent(liveOAuth)
                            } else if (
                                data.pendingOAuth &&
                                data.pendingOAuth.chatToolCallId === block.id &&
                                data.pendingOAuth.sourceId &&
                                data.pendingOAuth.sourceType &&
                                data.pendingOAuth.provider &&
                                data.pendingOAuth.oauthStartUrl
                            ) {
                                toolMsgContent.oauthRequired = {
                                    approvalId: data.pendingOAuth.id,
                                    chatId: data.chat.id,
                                    sourceId: data.pendingOAuth.sourceId,
                                    sourceType: data.pendingOAuth.sourceType,
                                    sourceDisplayName:
                                        getSourceDisplayName(
                                            data.pendingOAuth.sourceType as SourceType,
                                        ) ?? data.pendingOAuth.sourceType,
                                    provider: data.pendingOAuth.provider,
                                    oauthStartUrl: data.pendingOAuth.oauthStartUrl,
                                    status: 'pending',
                                    subagentTitle: data.pendingOAuth.subagentTitle,
                                }
                            }

                            processedMessage.content.push(toolMsgContent)
                        } else if (block.type === 'tool_result') {
                            const toolUseId = block.tool_use_id
                            const searchResults = Array.isArray(block.content)
                                ? (block.content.filter(
                                      (b: any) => b.type === 'search_result',
                                  ) as SearchResultBlockParam[])
                                : []
                            updateToolResults(
                                {
                                    toolUseId,
                                    content: searchResults.map((r) => ({
                                        title: r.title,
                                        source: r.source,
                                        source_type: (r as any).source_type ?? null,
                                    })),
                                },
                                Boolean(block.is_error),
                            )

                            // Extract text content for non-search tool results (e.g., present_artifact)
                            const textBlocks: TextBlockParam[] = Array.isArray(block.content)
                                ? block.content.filter(
                                      (b): b is TextBlockParam => b.type === 'text',
                                  )
                                : []
                            // First text block may carry an Omni envelope (OAuth- or
                            // approval-required prompt). Surface it as a typed UI
                            // variant; if it doesn't parse, fall through to the normal
                            // action-result path.
                            let promptHandled = false
                            if (textBlocks.length > 0) {
                                const envelope = tryParseOmniEnvelope(textBlocks[0].text)
                                if (
                                    envelope &&
                                    envelope.omni_kind === OmniToolResultKind.OauthRequired
                                ) {
                                    const live = oauthEventByToolCallId[toolUseId]
                                    const persistedApprovalId =
                                        data.pendingOAuth?.chatToolCallId === toolUseId
                                            ? data.pendingOAuth.id
                                            : null
                                    const approvalId = live?.approval_id ?? persistedApprovalId
                                    if (live) {
                                        updateOAuthRequired(toolUseId, oauthRequiredFromEvent(live))
                                        promptHandled = true
                                    } else if (approvalId) {
                                        updateOAuthRequired(toolUseId, {
                                            approvalId,
                                            chatId: data.chat.id,
                                            sourceId: envelope.payload.source_id,
                                            sourceType: envelope.payload.source_type,
                                            sourceDisplayName:
                                                getSourceDisplayName(
                                                    envelope.payload.source_type as SourceType,
                                                ) ?? envelope.payload.source_type,
                                            provider: envelope.payload.provider,
                                            oauthStartUrl: envelope.payload.oauth_start_url,
                                            status: 'pending',
                                        })
                                        promptHandled = true
                                    }
                                } else if (
                                    envelope &&
                                    envelope.omni_kind === OmniToolResultKind.ApprovalRequired
                                ) {
                                    updateApprovalRequired(toolUseId, envelope.payload.approval_id)
                                    promptHandled = true
                                }
                            }
                            if (!promptHandled && textBlocks.length > 0) {
                                const text = textBlocks.map((b: any) => b.text).join('\n')
                                updateActionResult({
                                    toolUseId,
                                    text,
                                    isError: block.is_error || false,
                                })
                            } else if (!promptHandled) {
                                updateToolBlock(toolUseId, (toolBlock) => ({
                                    ...toolBlock,
                                    status: block.is_error ? 'failed' : 'completed',
                                }))
                            }
                        }
                    }
                }

                if (!hasToolResult) addMessage(processedMessage)
            }
        }

        // A live approval_required event arrives before the paused tool call has a persisted
        // result, so without this its row reads as stopped while it waits.
        for (const approval of approvalsShownOnSteps(pendingApprovals())) {
            updateApprovalRequired(approval.tool_call_id, approval.approval_id)
        }

        for (const [toolCallId, automaticApproval] of [
            ...data.automaticApprovals.map(
                ({ toolCallId, approval }) => [toolCallId, approval] as const,
            ),
            ...Object.entries(liveAutomaticApprovals),
        ]) {
            updateToolBlock(toolCallId, (block) => ({ ...block, automaticApproval }))
        }

        // A denied call's result is an error, so without this its row reads as failed.
        for (const { toolCallId, approvalId } of [
            ...data.deniedApprovals,
            ...deniedThisVisit.values(),
        ]) {
            updateToolBlock(toolCallId, (block) => ({
                ...block,
                approval: { approvalId, status: ToolApprovalStatus.Denied },
            }))
        }

        return result
    }

    type ProcessedRowInputs = {
        index: number
        sources: (ChatMessage | undefined)[]
        siblings: string
        message: ProcessedMessage
    }
    let processedRowCache = new Map<string, ProcessedRowInputs>()
    let processedRowContext: unknown[] = []

    /**
     * processMessages, but a display row whose inputs did not change keeps the
     * object from the previous run. Every streamed delta replaces chatMessages;
     * with fresh rows throughout, every earlier answer would re-render (and
     * re-parse its markdown) once per token.
     *
     * A row's inputs are its source messages and its branch position. Tool
     * results can update a row other than their own, and OAuth and approval state
     * feeds every row, so any change to those starts all rows afresh; neither happens per token.
     */
    function processMessagesStable(messages: ChatMessage[]): ProcessedMessage[] {
        const fresh = processMessages(messages)
        const byId = new Map(messages.map((message) => [message.id, message]))
        const context: unknown[] = [
            oauthEventByToolCallId,
            data.pendingOAuth,
            pendingApproval,
            data.deniedApprovals,
            deniedThisVisit.size,
            data.chat.id,
            data.automaticApprovals,
            liveAutomaticApprovals,
            ...messages.filter(hasToolResult),
        ]
        const contextUnchanged = sameItems(context, processedRowContext)

        // Not a SvelteMap: it is filled while processedMessages is derived, and
        // nothing reads it reactively.
        // eslint-disable-next-line svelte/prefer-svelte-reactivity
        const cache = new Map<string, ProcessedRowInputs>()
        const rows = fresh.map((message, index) => {
            const sources = message.sourceMessageIds.map((id) => byId.get(id))
            const siblings = `${message.parentMessageId}:${message.siblingIndex}:${message.siblingIds?.join(',')}`
            const cached = processedRowCache.get(message.renderKey)
            const reusable =
                contextUnchanged &&
                cached !== undefined &&
                cached.index === index &&
                cached.siblings === siblings &&
                sameItems(cached.sources, sources)
            const row = reusable ? cached.message : message
            cache.set(message.renderKey, { index, sources, siblings, message: row })
            return row
        })
        processedRowCache = cache
        processedRowContext = context
        return rows
    }

    function hasToolResult(message: ChatMessage): boolean {
        const content = message.message.content
        return Array.isArray(content) && content.some((block) => block.type === 'tool_result')
    }

    function sameItems(a: readonly unknown[], b: readonly unknown[]): boolean {
        return a.length === b.length && a.every((item, index) => item === b[index])
    }

    function isUserMessage(message: MessageParam) {
        // Tool results, even though found in messages with role 'user', are shown as assistant messages
        const toolResults = Array.isArray(message.content)
            ? message.content.some((block) => block.type === 'tool_result')
            : false
        return message.role === 'user' && !toolResults
    }

    function scrollToBottom() {
        requestAnimationFrame(() => {
            if (chatContainerRef) {
                chatContainerRef.scrollTo({
                    top: chatContainerRef.scrollHeight,
                    behavior: 'smooth',
                })
            }
        })
    }

    function recalcBottomPadding() {
        if (!lastUserMessageRef || !chatContainerRef || !chatContentRef || !composerRef) return
        const containerHeight = chatContainerRef.clientHeight
        const userMsgTop = lastUserMessageRef.offsetTop - chatContainerRef.offsetTop - 24
        minChatBottomPadding ??= Number.parseFloat(getComputedStyle(chatContentRef).paddingBottom)
        if (!Number.isFinite(minChatBottomPadding)) {
            throw new Error('Chat bottom padding is not a valid computed value')
        }
        const currentPadding = bottomPadding ?? minChatBottomPadding
        // Measured from the elements, not scrollHeight: that never reports less
        // than the viewport, so a short chat would get a padding that changes
        // what it measures, and the next pass a different one.
        const contentHeight =
            chatContentRef.offsetTop -
            chatContainerRef.offsetTop +
            chatContentRef.offsetHeight -
            currentPadding +
            composerRef.offsetHeight
        // Pad so that max scroll aligns the last user message near the top of the viewport (with some breathing room).
        const requiredPadding = userMsgTop + containerHeight - contentHeight
        bottomPadding = requiredPadding > minChatBottomPadding ? requiredPadding : null
    }

    // Opens a chat at its latest message, as chat apps do, or at its "New" line
    // when it has unread answers.
    function jumpToLatest() {
        requestAnimationFrame(() => {
            recalcBottomPadding()
            requestAnimationFrame(() => {
                if (!chatContainerRef) return
                if (newDividerRef) {
                    chatContainerRef.scrollTop +=
                        newDividerRef.getBoundingClientRect().top -
                        chatContainerRef.getBoundingClientRect().top
                } else {
                    chatContainerRef.scrollTop = chatContainerRef.scrollHeight
                    isAwayFromBottom = false
                }
                updateScrollState()
            })
        })
    }

    function updateScrollState() {
        if (!chatContainerRef) return
        const { scrollTop, scrollHeight, clientHeight } = chatContainerRef
        isAwayFromBottom = scrollTop + clientHeight < scrollHeight - 100
        showTopShadow = scrollTop > 0
    }

    function scrollUserMessageToTop() {
        requestAnimationFrame(() => {
            recalcBottomPadding()
            requestAnimationFrame(() => {
                scrollToBottom()
            })
        })
    }

    // This will trigger the streaming of AI response when the component is mounted
    // If no response is currently being streamed, nothing happens
    // Only the desktop app shares folders. Known after hydration, so the server render matches.
    let canUseFolders = $state(false)
    onMount(() => {
        canUseFolders = folderBridge() !== undefined
    })

    function chooseFolder(folder: ChatFolder | null) {
        chatFolders.setFolder(data.chat.id, folder)
    }

    onMount(() => {
        artifactPaneState.bind(
            () => ({
                content: paneContent(),
                open: artifactPaneOpen,
            }),
            closeArtifactPane,
            closeArtifactPaneFinished,
        )

        loadComposerFor(data.chat.id)

        if ((page.state as { stream?: boolean }).stream || data.approvedOAuth) {
            streamResponse(data.chat.id)
        } else {
            void resumeActiveStreamIfNeeded()
        }

        const handleScroll = () => updateScrollState()
        chatContainerRef?.addEventListener('scroll', handleScroll)
        updateScrollState()
        jumpToLatest()

        // The container too: it changes height when the on-screen keyboard
        // opens or the phone rotates, and the padding depends on it.
        const resizeObserver = new ResizeObserver(() => {
            recalcBottomPadding()
            updateScrollState()
        })
        if (chatContentRef) resizeObserver.observe(chatContentRef)
        if (chatContainerRef) resizeObserver.observe(chatContainerRef)

        const unsubscribeRunFinished = chatActivity.onRunFinished((run) => {
            if (run.chatId === data.chat.id) markReadIfVisible(run.chatId)
        })

        let seenBeforeHidden: Set<string> | null = null
        const handleReadState = () => {
            if (document.visibilityState === 'hidden') {
                seenBeforeHidden = new Set(chatMessages.map((m) => m.id))
                // A reply still being written has not been seen.
                const writing = isStreaming
                    ? chatMessages.findLast((m) => m.message.role === 'assistant')
                    : undefined
                if (writing) seenBeforeHidden.delete(writing.id)
                void chatActivity.markRead(data.chat.id)
                return
            }
            if (seenBeforeHidden) {
                const seen = seenBeforeHidden
                const arrived = chatMessages.filter(
                    (m) => m.message.role === 'assistant' && !seen.has(m.id),
                )
                if (arrived.length > 0) newMessageIds = new Set(arrived.map((m) => m.id))
            }
            markReadIfVisible(data.chat.id)
        }
        document.addEventListener('visibilitychange', handleReadState)

        // When returning to a backgrounded/frozen tab, the SSE connection is
        // often dead without an 'error' event firing. If we're still streaming,
        // reconnect from the last offset and resume.
        const handleVisibility = () => {
            if (document.visibilityState !== 'visible') return
            if (!isStreaming || activeStreamChatId !== data.chat.id) return
            if (reconnectTimer) return
            // The socket is usually dead on return without ever firing 'error'
            // (it can even still report readyState OPEN). Reconnect if it isn't
            // open or no event/heartbeat arrived within the stall window.
            const stalled = Date.now() - lastStreamEventAt > STREAM_RESUME_STALL_MS
            const notOpen = !eventSource || eventSource.readyState !== EventSource.OPEN
            if (stalled || notOpen) reconnectStream?.()
        }
        document.addEventListener('visibilitychange', handleVisibility)

        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key !== 'Escape') return
            if (isStreaming) {
                event.preventDefault()
                void handleStop()
                return
            }
            if (artifactPaneState.open) closeArtifactPane()
        }
        window.addEventListener('keydown', handleKeyDown)

        return () => {
            chatContainerRef?.removeEventListener('scroll', handleScroll)
            resizeObserver.disconnect()
            document.removeEventListener('visibilitychange', handleVisibility)
            document.removeEventListener('visibilitychange', handleReadState)
            unsubscribeRunFinished()
            window.removeEventListener('keydown', handleKeyDown)
        }
    })

    function streamResponse(chatId: string, mode: StreamMode = 'start') {
        const streamRunId = ++streamRunCounter
        const isCurrentStream = () =>
            streamRunId === streamRunCounter && activeStreamChatId === chatId

        isStreaming = true
        activeStreamChatId = chatId
        activeStreamingMessageId = null
        error = null
        errorDetail = null
        startThinkingText()
        oauthBlockerActive = false

        const toolUseStateByIndex = new Map<
            number,
            { id: string; name: string; inputJson: string }
        >()
        const blockSlots: StreamedBlockSlots = new Map()
        // Once a response opens, omni-ai has started or joined the run, so a
        // reconnect must resume it instead of asking for a new answer.
        let runAttached = mode === 'resume'
        let streamCompleted = false
        let messageEventsReceived = 0
        let pauseEventReceived = false
        // An event that could not be applied leaves the shown answer incomplete;
        // once the stream ends, the saved messages replace it.
        let eventApplyFailed = false
        const pendingToolResults: Array<{
            block: ToolResultBlockParam
            targetMessageId: string | null
        }> = []
        reconnectAttempts = 0

        const missingStreamMessageId = (reason: string) => {
            console.error('Missing persisted stream message id', { reason })
            error = 'Response stream did not provide a message id. Please reload the chat.'
            errorDetail = null
        }

        const collectStreamingResponse = (
            block: StreamedAssistantBlock | ToolResultBlockParam,
            // The provider's content-block index. Tool results don't come from
            // the model and have none.
            blockIdx?: number,
            targetMessageIdOverride?: string | null,
        ) => {
            const targetMessageId =
                targetMessageIdOverride === undefined
                    ? activeStreamingMessageId
                    : targetMessageIdOverride
            let targetMessageIndex = targetMessageId
                ? chatMessages.findIndex((message) => message.id === targetMessageId)
                : -1
            let lastMessage =
                targetMessageIndex === -1
                    ? chatMessages[chatMessages.length - 1]
                    : chatMessages[targetMessageIndex]

            if (
                block.type !== 'tool_result' &&
                (!lastMessage ||
                    lastMessage.message.role !== 'assistant' ||
                    !Array.isArray(lastMessage.message.content))
            ) {
                console.error('Received streamed assistant content before message_start', {
                    blockType: block.type,
                    blockIdx,
                    activeStreamingMessageId,
                })
                error = 'Response stream sent content before a message id. Please reload the chat.'
                errorDetail = null
                return
            }

            if (!lastMessage) {
                console.error('No last message found when streaming response')
                return
            }

            const replaceLastMessage = (message: ChatMessage) => {
                const replaceIndex =
                    targetMessageIndex === -1 ? chatMessages.length - 1 : targetMessageIndex
                chatMessages = [
                    ...chatMessages.slice(0, replaceIndex),
                    message,
                    ...chatMessages.slice(replaceIndex + 1),
                ]
            }

            if (block.type === 'tool_result') {
                if (lastMessage.message.role === 'user') {
                    const blocks = lastMessage.message.content
                    if (Array.isArray(blocks)) {
                        replaceLastMessage({
                            ...lastMessage,
                            message: {
                                ...lastMessage.message,
                                content: upsertToolResult(blocks, block),
                            },
                        })
                    }
                } else {
                    const messageId = (block as ToolResultBlockParam & { message_id?: string })
                        .message_id
                    if (!messageId) {
                        pendingToolResults.push({
                            block,
                            targetMessageId: activeStreamingMessageId,
                        })
                        return
                    }
                    const displayPath = getDisplayPath(chatMessages)
                    const toolParentId =
                        targetMessageId ??
                        (displayPath.length > 0
                            ? displayPath[displayPath.length - 1].id
                            : undefined)
                    const existingToolResultIndex = chatMessages.findIndex(
                        (message) => message.id === messageId,
                    )
                    const targetIsActive = targetMessageId === activeStreamingMessageId
                    if (existingToolResultIndex !== -1) {
                        const existingToolResult = chatMessages[existingToolResultIndex]
                        if (
                            existingToolResult.message.role !== 'user' ||
                            !Array.isArray(existingToolResult.message.content)
                        ) {
                            throw new Error(`Message id ${messageId} is not a tool-result message`)
                        }
                        chatMessages = [
                            ...chatMessages.slice(0, existingToolResultIndex),
                            {
                                ...existingToolResult,
                                message: {
                                    ...existingToolResult.message,
                                    content: upsertToolResult(
                                        existingToolResult.message.content,
                                        block,
                                    ),
                                },
                            },
                            ...chatMessages.slice(existingToolResultIndex + 1),
                        ]
                        if (targetIsActive) {
                            activeStreamingMessageId = existingToolResult.id
                            selectBranch(existingToolResult.parentId, existingToolResult.id)
                        }
                        return
                    }

                    const toolResultMessage: ChatMessage = {
                        id: messageId,
                        chatId,
                        parentId: toolParentId ?? null,
                        message: {
                            role: 'user',
                            content: [block],
                        },
                        contentText: null,
                        error: null,
                        messageSeqNum: nextMessageSeqNum(chatMessages),
                        createdAt: new Date(),
                    }
                    chatMessages = [...chatMessages, toolResultMessage]
                    if (targetIsActive) {
                        activeStreamingMessageId = toolResultMessage.id
                        selectBranch(toolResultMessage.parentId, toolResultMessage.id)
                    } else {
                        // A follow-up assistant message may have started before the
                        // previous tool-result id arrived. Reparent that in-flight
                        // response beneath the newly materialized tool-result row.
                        const activeMessage = activeStreamingMessageId
                            ? chatMessages.find(
                                  (message) => message.id === activeStreamingMessageId,
                              )
                            : undefined
                        if (activeMessage?.parentId === targetMessageId) {
                            chatMessages = chatMessages.map((message) =>
                                message.id === activeMessage.id
                                    ? { ...message, parentId: toolResultMessage.id }
                                    : message,
                            )
                            selectBranch(toolResultMessage.parentId, toolResultMessage.id)
                            selectBranch(toolResultMessage.id, activeMessage.id)
                        }
                    }
                }

                return
            }

            if (blockIdx === undefined) {
                throw new Error(`A streamed ${block.type} block has no content-block index`)
            }
            const existingBlocks = Array.isArray(lastMessage.message.content)
                ? (lastMessage.message.content as ContentBlockParam[])
                : []
            replaceLastMessage({
                ...lastMessage,
                message: {
                    ...lastMessage.message,
                    content: applyStreamedAssistantBlock(
                        existingBlocks,
                        block,
                        blockIdx,
                        blockSlots,
                    ),
                },
            })
        }

        const openStream = (resumeFromId: string | null) => {
            // Close any stale EventSource before opening a new one. Without this,
            // the old connection's error event fires after openStream returns, calls
            // handleConnectionError which closes the *new* eventSource, and triggers
            // another reconnect loop.
            if (eventSource) {
                eventSource.close()
                eventSource = null
            }
            // The app sends its folder for the chat with every connection; the workspace uses it
            // only when this connection starts a run. A folder the app no longer shares is left
            // out, so the chat still answers; the folder button shows the warning.
            const query = new URLSearchParams()
            const folder = chatFolders.folderOf(chatId)
            if (folder && chatFolders.statusOf(folder) === 'ready') {
                for (const [key, value] of Object.entries(folderStreamParams(folder))) {
                    query.set(key, value)
                }
            }
            if (resumeFromId) query.set('last_event_id', resumeFromId)
            const search = query.toString()
            eventSource = new EventSource(
                `/api/chat/${chatId}/stream${search ? `?${search}` : ''}`,
                { withCredentials: true },
            )

            // Each (re)connect gets a fresh stall window so the watchdog below
            // doesn't fire while a new connection is still being established.
            lastStreamEventAt = Date.now()

            eventSource.addEventListener('open', () => {
                if (!isCurrentStream()) return
                runAttached = true
            })

            eventSource.addEventListener('message_id', (event) => {
                if (!isCurrentStream()) return
                streamLastEventId = event.lastEventId || streamLastEventId
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0

                const messageId = (event as MessageEvent<string>).data.trim()
                if (!messageId || pendingToolResults.length === 0) return
                const pending = pendingToolResults.splice(0)
                for (const { block, targetMessageId } of pending) {
                    collectStreamingResponse(
                        { ...block, message_id: messageId } as ToolResultBlockParam,
                        undefined,
                        targetMessageId,
                    )
                }
            })

            eventSource.addEventListener('not_resumable', () => {
                if (!isCurrentStream()) return
                // The buffered run is gone (expired or never existed). Reload the
                // persisted messages from the server and clear streaming state.
                streamCompleted = true
                isStreaming = false
                stopInProgress = false
                activeStreamingMessageId = null
                stopThinkingText()
                eventSource?.close()
                eventSource = null
                activeStreamChatId = null
                clearReconnectState()
                void reloadPersistedMessages(chatId)
                subagents.refresh()
                void resumePendingSteeringAfterTerminal(chatId)
            })

            eventSource.addEventListener('steering_message', (event) => {
                if (!isCurrentStream()) return
                try {
                    const payload = JSON.parse(event.data) as {
                        id: string
                        chat_id: string
                        parent_id: string | null
                        message_seq_num: number
                        message: ChatMessage['message']
                        created_at: string
                    }
                    const persistedMessage: ChatMessage = {
                        id: payload.id,
                        chatId: payload.chat_id,
                        parentId: payload.parent_id,
                        message: payload.message,
                        contentText: null,
                        error: null,
                        messageSeqNum: payload.message_seq_num,
                        createdAt: new Date(payload.created_at),
                    }
                    pendingSteeringMessages = pendingSteeringMessages.filter(
                        (pending) => pending.message.id !== payload.id,
                    )
                    const existingIndex = chatMessages.findIndex((m) => m.id === payload.id)
                    if (existingIndex >= 0) {
                        chatMessages = [
                            ...chatMessages.slice(0, existingIndex),
                            persistedMessage,
                            ...chatMessages.slice(existingIndex + 1),
                        ]
                    } else {
                        chatMessages = [...chatMessages, persistedMessage]
                    }
                    selectBranch(persistedMessage.parentId, persistedMessage.id)
                    scrollUserMessageToTop()
                } catch (err) {
                    console.error('Failed to reconcile queued steering message:', err)
                    eventApplyFailed = true
                }
            })

            eventSource.addEventListener('model_selected', (event) => {
                if (!isCurrentStream()) return
                streamLastEventId = event.lastEventId || streamLastEventId
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0
                const { displayName } = modelSelectedEvent.parse(JSON.parse(event.data))
                streamedModel = { chatId, displayName }
                // The routed model decides whether follow-up images can be attached.
                void invalidate(`app:chat:${chatId}`)
            })

            eventSource.addEventListener('title', () => {
                if (!isCurrentStream()) return
                void invalidate('app:recent_chats')
                void invalidate(`app:chat:${chatId}`)
            })

            eventSource.addEventListener('heartbeat', () => {
                if (!isCurrentStream()) return
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0
            })

            for (const type of SUBAGENT_EVENT_TYPES) {
                eventSource.addEventListener(type, (event) => {
                    if (!isCurrentStream()) return
                    streamLastEventId = event.lastEventId || streamLastEventId
                    lastStreamEventAt = Date.now()
                    reconnectAttempts = 0
                    try {
                        subagents.apply(type, (event as MessageEvent<string>).data)
                    } catch (err) {
                        console.error(`Failed to handle ${type} event:`, err)
                    }
                    updateScrollState()
                })
            }

            eventSource.addEventListener('compaction_start', (event) => {
                if (!isCurrentStream()) return
                streamLastEventId = event.lastEventId || streamLastEventId
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0
                stopThinkingText()
                isCompacting = true
                thinkingText = 'Summarizing conversation'
                updateScrollState()
            })

            eventSource.addEventListener('compaction_end', (event) => {
                if (!isCurrentStream()) return
                streamLastEventId = event.lastEventId || streamLastEventId
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0
                if (isCompacting) startThinkingText()
                updateScrollState()
            })

            eventSource.addEventListener('message', (event) => {
                if (!isCurrentStream()) return
                streamLastEventId = event.lastEventId || streamLastEventId
                lastStreamEventAt = Date.now()
                reconnectAttempts = 0
                try {
                    const data: MessageStreamEvent | ToolResultBlockParam = JSON.parse(event.data)
                    if (data.type === 'message_start') {
                        if (isCompacting) startThinkingText()
                        const messageId = data.message.id
                        if (!messageId) {
                            missingStreamMessageId('message_start')
                            return
                        }
                        // Content-block indexes restart with every message.
                        blockSlots.clear()
                        toolUseStateByIndex.clear()
                        // On a reload/reconnect replay, the assistant row was already
                        // persisted at the original message_start and loaded from the DB,
                        // so it is already in chatMessages. Re-appending it would derive
                        // its parent from the display-path leaf (itself) and create a
                        // self-cycle (id === parentId) that hangs getDisplayPath. Adopt
                        // the existing row as the streaming target and let the replayed
                        // content deltas rebuild it in place instead.
                        const existingIndex = chatMessages.findIndex((m) => m.id === messageId)
                        if (existingIndex !== -1) {
                            const existing = chatMessages[existingIndex]
                            chatMessages = [
                                ...chatMessages.slice(0, existingIndex),
                                {
                                    ...existing,
                                    message: {
                                        role: data.message.role,
                                        content: data.message.content,
                                    },
                                },
                                ...chatMessages.slice(existingIndex + 1),
                            ]
                            activeStreamingMessageId = messageId
                            return
                        }
                        // Find the last message in current display path to use as parent
                        const displayPath = getDisplayPath(chatMessages)
                        const streamParentId =
                            displayPath.length > 0
                                ? displayPath[displayPath.length - 1].id
                                : undefined
                        const startedMessage: ChatMessage = {
                            id: messageId,
                            chatId,
                            parentId: streamParentId ?? null,
                            message: {
                                role: data.message.role,
                                content: data.message.content,
                            },
                            contentText: null,
                            error: null,
                            messageSeqNum: nextMessageSeqNum(chatMessages),
                            createdAt: new Date(),
                        }
                        chatMessages = [...chatMessages, startedMessage]
                        activeStreamingMessageId = startedMessage.id
                        selectBranch(startedMessage.parentId, startedMessage.id)
                    } else if (data.type === 'content_block_start') {
                        if (data.content_block.type === 'tool_use') {
                            collectStreamingResponse(data.content_block, data.index)
                            toolUseStateByIndex.set(data.index, {
                                id: data.content_block.id,
                                name: data.content_block.name,
                                inputJson: '',
                            })
                            updateThinkingForTool(data.content_block.name)
                        } else if (data.content_block.type === 'text') {
                            collectStreamingResponse(data.content_block, data.index)
                        }
                    } else if (data.type === 'content_block_delta') {
                        if (data.delta.type === 'text_delta' && data.delta.text) {
                            updateThinkingForText()
                            collectStreamingResponse(data.delta, data.index)
                        } else if (data.delta.type === 'citations_delta') {
                            collectStreamingResponse(data.delta, data.index)
                        } else if (data.delta.type === 'input_json_delta') {
                            const toolUseState = toolUseStateByIndex.get(data.index)
                            if (!toolUseState) {
                                console.warn(
                                    `Received input JSON delta for unknown tool block index ${data.index}`,
                                )
                                return
                            }

                            // Parse partial JSON to show search query if possible
                            toolUseState.inputJson += data.delta.partial_json
                            try {
                                const parsedInput = JSON.parse(toolUseState.inputJson)
                                collectStreamingResponse(
                                    {
                                        type: 'tool_use',
                                        id: toolUseState.id,
                                        name: toolUseState.name,
                                        input: parsedInput,
                                    },
                                    data.index,
                                )
                            } catch {
                                // Partial input JSON doesn't parse until the call is complete.
                            }
                        }
                    } else if (data.type == 'tool_result') {
                        // The tool has finished; the next visible content will be
                        // the model's follow-up. Reset the loader verb so the
                        // transition never echoes the completed tool.
                        updateThinkingForText()
                        collectStreamingResponse(data)
                    }

                    updateScrollState()
                } catch (err) {
                    console.error('Failed to parse SSE data:', event.data, err)
                    eventApplyFailed = true
                } finally {
                    messageEventsReceived += 1
                }
            })

            eventSource.addEventListener('tool_approved', (event) => {
                if (!isCurrentStream()) return
                try {
                    const approved: ToolApprovedEvent = JSON.parse(event.data)
                    liveAutomaticApprovals = {
                        ...liveAutomaticApprovals,
                        [approved.tool_call_id]: {
                            source: parseAutomaticApprovalSource(approved.approval_source),
                            reason: approved.review_reason,
                        },
                    }
                } catch (err) {
                    console.error('Failed to parse tool_approved event:', err)
                }
            })

            eventSource.addEventListener('approval_required', (event) => {
                if (!isCurrentStream()) return
                pauseEventReceived = true
                try {
                    const approvalData: ApprovalRequiredEvent = JSON.parse(event.data)
                    pendingApproval = approvalData
                    subagents.refresh()
                    isStreaming = false
                    stopInProgress = false
                    activeStreamingMessageId = null
                    stopThinkingText()
                    requestAnimationFrame(() => recalcBottomPadding())
                } catch (err) {
                    console.error('Failed to parse approval_required event:', err)
                }
            })

            eventSource.addEventListener('oauth_required', (event) => {
                if (!isCurrentStream()) return
                pauseEventReceived = true
                try {
                    const oauthData: OAuthRequiredEvent = JSON.parse(event.data)
                    oauthEventByToolCallId = {
                        ...oauthEventByToolCallId,
                        [oauthData.tool_call_id]: oauthData,
                    }
                    oauthBlockerActive = true
                    pendingApproval = null
                    subagents.refresh()
                    isStreaming = false
                    stopInProgress = false
                    activeStreamingMessageId = null
                    stopThinkingText()
                    requestAnimationFrame(() => recalcBottomPadding())
                } catch (err) {
                    console.error('Failed to parse oauth_required event:', err)
                }
            })

            eventSource.addEventListener('end_of_stream', (event) => {
                if (!isCurrentStream()) return
                const wasStopping = stopInProgress
                streamCompleted = true
                subagents.refresh()
                isStreaming = false
                stopInProgress = false
                activeStreamingMessageId = null
                stopThinkingText()
                requestAnimationFrame(() => recalcBottomPadding())
                focusComposer()
                eventSource?.close()
                eventSource = null
                activeStreamChatId = null
                clearReconnectState()

                if (messageEventsReceived === 0 && !pauseEventReceived && !error && !wasStopping) {
                    if (endOfStreamReason(event.data) === 'no_new_message') {
                        // The run this stream was meant for had already
                        // finished and saved its answer.
                        void reloadPersistedMessages(chatId)
                    } else {
                        error = 'Failed to generate response. Please try again.'
                    }
                } else if (eventApplyFailed) {
                    void reloadPersistedMessages(chatId)
                }
                void resumePendingSteeringAfterTerminal(chatId)
            })

            let finalizedAssistantMessageId: string | null = null
            const handleMessageFinalized = (event: Event) => {
                if (!isCurrentStream() || !(event instanceof MessageEvent)) return
                try {
                    const finalizedMessage = parseFinalizedAssistantMessage(JSON.parse(event.data))
                    if (finalizedMessage.chatId !== chatId) {
                        throw new Error('Finalized assistant message belongs to another chat')
                    }
                    const existingIndex = chatMessages.findIndex(
                        (message) => message.id === finalizedMessage.id,
                    )
                    if (existingIndex === -1) {
                        chatMessages = [...chatMessages, finalizedMessage]
                        selectBranch(finalizedMessage.parentId, finalizedMessage.id)
                    } else {
                        chatMessages = chatMessages.map((message) =>
                            message.id === finalizedMessage.id ? finalizedMessage : message,
                        )
                    }
                    finalizedAssistantMessageId = finalizedMessage.id
                    activeStreamingMessageId = null
                    error = null
                    errorDetail = null
                    updateScrollState()
                    requestAnimationFrame(() => recalcBottomPadding())
                } catch (err) {
                    console.error('Failed to parse finalized assistant message:', err)
                }
            }
            eventSource.addEventListener('message_finalized', handleMessageFinalized)

            const handleStreamError = (event: Event) => {
                if (!isCurrentStream()) return
                streamCompleted = true
                subagents.refresh()
                if (event instanceof MessageEvent) {
                    const streamError = streamErrorMessage(event as MessageEvent<string>)
                    const finalizedMessage = finalizedAssistantMessageId
                        ? chatMessages.find((message) => message.id === finalizedAssistantMessageId)
                        : undefined
                    if (finalizedMessage?.error) {
                        error = null
                        errorDetail = null
                    } else {
                        error = streamError.message
                        errorDetail = streamError.detail
                    }
                } else {
                    error = 'Failed to generate response. Please try again.'
                    errorDetail = null
                }
                isStreaming = false
                stopInProgress = false
                activeStreamingMessageId = null
                stopThinkingText()
                requestAnimationFrame(() => recalcBottomPadding())
                focusComposer()
                eventSource?.close()
                eventSource = null
                activeStreamChatId = null
                clearReconnectState()
                if (eventApplyFailed) void reloadPersistedMessages(chatId)
                if (streamRunId === streamRunCounter && data.chat.id === chatId) {
                    void resumePendingSteeringAfterTerminal(chatId)
                }
            }

            const handleConnectionError = () => {
                if (!isCurrentStream()) return
                // Guard against treating an intentional stop() as a connection error.
                // handleStop() sets isStreaming = false before the EventSource fires its
                // error event, so we can use that as a signal to skip cleanup here.
                if (streamCompleted || !isStreaming) return

                // Transient drop (e.g. backgrounded tab): the server keeps the run
                // alive and buffered, so reconnect from our last offset with backoff
                // instead of failing. Only surface an error once the budget is spent.
                eventSource?.close()
                eventSource = null
                if (reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
                    reconnectAttempts += 1
                    const delay = Math.min(1000 * 2 ** (reconnectAttempts - 1), 15000)
                    if (reconnectTimer) clearTimeout(reconnectTimer)
                    reconnectTimer = setTimeout(() => {
                        reconnectTimer = null
                        if (!isStreaming || streamCompleted || activeStreamChatId !== chatId) return
                        reconnectStream?.()
                    }, delay)
                    return
                }

                error =
                    messageEventsReceived > 0
                        ? 'Response stream disconnected before it finished. Please try again.'
                        : 'Failed to connect to the response stream. Please try again.'
                errorDetail = null
                isStreaming = false
                stopInProgress = false
                activeStreamingMessageId = null
                stopThinkingText()
                requestAnimationFrame(() => recalcBottomPadding())
                focusComposer()
                activeStreamChatId = null
                clearReconnectState()
                void resumePendingSteeringAfterTerminal(chatId)
            }

            eventSource.addEventListener('stream_error', handleStreamError)
            eventSource.addEventListener('error', handleConnectionError)
        }

        streamLastEventId = null
        lastStreamEventAt = Date.now()
        // Without an event id yet, a reconnect replays the run from its start
        // ("0"). Asking with no id at all would make omni-ai answer the chat
        // again: start a new run, or report that nothing is left to answer.
        reconnectStream = () => openStream(streamLastEventId ?? (runAttached ? '0' : null))
        openStream(mode === 'resume' ? '0' : null)

        // Safety net for the case where the browser never fires an 'error' event
        // after a freeze or half-open connection: if the stream goes silent, force
        // a reconnect from the last offset. The server emits heartbeat events while
        // the agent is legitimately idle, so a healthy long-running tool call will
        // not trip this timer.
        if (streamWatchdog) clearInterval(streamWatchdog)
        streamWatchdog = setInterval(() => {
            if (!isStreaming || streamCompleted || activeStreamChatId !== chatId) return
            if (reconnectTimer) return
            // Heartbeats arrive ~every 15s while the run is alive, so no event within
            // the stall window means the socket is dead — even if the browser
            // still reports it OPEN (the half-open socket left by a backgrounded
            // tab). Reconnect from the last offset regardless of readyState.
            if (Date.now() - lastStreamEventAt > STREAM_STALL_MS) reconnectStream?.()
        }, 5000)
    }

    const questionPending = $derived(
        (pendingApproval?.approvals ?? (pendingApproval ? [pendingApproval] : [])).some(
            (approval) => approval.tool_name === ASK_USER_TOOL_NAME,
        ),
    )

    const deniedThisVisit = new SvelteMap<string, { toolCallId: string; approvalId: string }>()

    function pendingApprovals(): ApprovalRequiredItem[] {
        return pendingApproval?.approvals ?? (pendingApproval ? [pendingApproval] : [])
    }

    function actionApprovals(): ApprovalRequiredItem[] {
        return approvalsOnGeneralCard(pendingApprovals())
    }

    function handleApproval(decision: ApprovalDecision) {
        return submitApprovals(
            actionApprovals(),
            decision === 'denied' ? 'denied' : 'approved',
            undefined,
            decision === 'always_allowed',
        )
    }

    let approvalMode = $derived<ApprovalMode>(data.chat.approvalMode)

    async function changeApprovalMode(mode: ApprovalMode) {
        const chatId = data.chat.id
        const previous = approvalMode
        approvalMode = mode
        userPreferences.set('approvalMode', mode)
        try {
            const response = await fetch(`/api/chat/${chatId}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ approvalMode: mode }),
            })
            if (!response.ok) throw new Error(await apiErrorMessage(response))
        } catch (err) {
            console.error('Failed to change the approval mode', err)
            if (data.chat.id === chatId) approvalMode = previous
            toast.error("Couldn't change the approval mode. Try again.")
        }
    }

    function handleQuestionAnswer(approval: ApprovalRequiredItem, answer: QuestionAnswer) {
        return submitApprovals([approval], 'approved', answer)
    }

    function handleQuestionSkip(approval: ApprovalRequiredItem) {
        return submitApprovals([approval], 'denied')
    }

    /** `card` is what the user saw. Without one, they turned the change down. */
    async function handleSettingChange(
        approval: ApprovalRequiredItem,
        card: SettingChangeCardContent | null,
    ) {
        if (card === null) await submitApprovals([approval], 'denied')
        else await submitApprovals([approval], 'approved', undefined, false, card)
    }

    async function submitApprovals(
        items: ApprovalRequiredItem[],
        decision: 'approved' | 'denied',
        answer?: QuestionAnswer,
        alwaysAllow = false,
        card?: SettingChangeCardContent,
    ) {
        if (!pendingApproval || items.length === 0) {
            console.warn('Tool approval decision ignored because nothing is pending', { decision })
            return
        }

        const approvalIds = items.map((approval) => approval.approval_id)
        const approvalId = approvalIds[0]

        try {
            const response = await fetch(`/api/chat/${data.chat.id}/approve`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    approvalId,
                    approvalIds,
                    decision,
                    answer,
                    alwaysAllow,
                    card,
                }),
            })

            if (!response.ok) {
                const responseText = await response.text().catch(() => null)
                console.error('Failed to submit approval decision', {
                    decision,
                    approvalIds,
                    status: response.status,
                    responseText,
                })
                toast.error(
                    response.status === 409 && card
                        ? 'This changed in the meantime. Check the card again.'
                        : "Couldn't send your decision. Try again.",
                )
                return
            }

            const responseBody = (await response.json()) as {
                denialMessageId?: string | null
            }
            const approvalItems = items.filter((approval) => !approval.agent_run_id)
            if (decision === 'denied') {
                for (const approval of approvalItems) {
                    deniedThisVisit.set(approval.tool_call_id, {
                        toolCallId: approval.tool_call_id,
                        approvalId: approval.approval_id,
                    })
                }
            }
            if (decision === 'denied' && responseBody.denialMessageId) {
                const firstToolCallId = approvalItems[0]?.tool_call_id
                const parentMessage = chatMessages.find((message) => {
                    const content = message.message.content
                    return (
                        Array.isArray(content) &&
                        content.some(
                            (block) => block.type === 'tool_use' && block.id === firstToolCallId,
                        )
                    )
                })
                if (parentMessage) {
                    const denialBlocks: ToolResultBlockParam[] = approvalItems.map((approval) => ({
                        type: 'tool_result',
                        tool_use_id: approval.tool_call_id,
                        content: [
                            {
                                type: 'text',
                                text:
                                    approval.tool_name === ASK_USER_TOOL_NAME
                                        ? 'The user skipped the question without answering.'
                                        : 'The user denied approval for this tool call.',
                            },
                        ],
                        is_error: true,
                    }))
                    const denialMessage: ChatMessage = {
                        id: responseBody.denialMessageId,
                        chatId: data.chat.id,
                        parentId: parentMessage.id,
                        message: {
                            role: 'user',
                            content: denialBlocks,
                        },
                        contentText: null,
                        error: null,
                        messageSeqNum: nextMessageSeqNum(chatMessages),
                        createdAt: new Date(),
                    }
                    chatMessages = [...chatMessages, denialMessage]
                    selectBranch(parentMessage.id, denialMessage.id)
                }
            }

            // Questions are answered one at a time, so others can still be waiting.
            const resolved = new Set(approvalIds)
            const remaining = (pendingApproval.approvals ?? [pendingApproval]).filter(
                (approval) => !resolved.has(approval.approval_id),
            )
            pendingApproval =
                remaining.length > 0 ? { ...remaining[0], approvals: remaining } : null

            if (remaining.length === 0) {
                // Re-trigger stream to resume execution
                streamResponse(data.chat.id)
            }
        } catch (err) {
            console.error('Error submitting approval:', err, { decision, approvalId })
            toast.error("Couldn't send your decision. Check your connection and try again.")
        }
    }

    let retrying = $state(false)

    async function retryLastUserMessage() {
        const lastUser = processedMessages.findLast((m) => m.role === 'user')
        const text = lastUser?.content.find((b): b is TextMessageContent => b.type === 'text')
        if (!lastUser || !text || retrying) return
        retrying = true
        try {
            await handleEdit(lastUser.origMessageId, text.text)
        } finally {
            retrying = false
        }
    }

    async function continueTurn(terminalMessageId: string) {
        if (isSending || isStreaming) return

        isSending = true
        try {
            const response = await fetch(`/api/chat/${data.chat.id}/continue`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ terminalMessageId }),
            })
            if (!response.ok) {
                const body = (await response.json().catch(() => null)) as {
                    error?: string
                } | null
                throw new Error(body?.error ?? 'Unable to continue this turn')
            }
            const { messageId, text } = (await response.json()) as {
                messageId: string
                text: string
            }
            if (!chatMessages.some((message) => message.id === messageId)) {
                const continuation: ChatMessage = {
                    id: messageId,
                    chatId: data.chat.id,
                    parentId: terminalMessageId,
                    message: { role: 'user', content: text },
                    contentText: text,
                    error: null,
                    messageSeqNum: nextMessageSeqNum(chatMessages),
                    createdAt: new Date(),
                }
                chatMessages = [...chatMessages, continuation]
                selectBranch(continuation.parentId, continuation.id)
            }
            isAwayFromBottom = false
            scrollUserMessageToTop()
            streamResponse(data.chat.id)
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'Unable to continue this turn')
        } finally {
            isSending = false
        }
    }

    // A send whose response got lost may still have saved the message. Sending
    // the same draft again reuses its id, which the server and omni-ai dedupe,
    // so the retry cannot add the message twice.
    let unconfirmedSend: { id: string; draft: string } | null = null

    function composerMessageId(draft: string): string {
        if (unconfirmedSend?.draft !== draft) unconfirmedSend = { id: ulid(), draft }
        return unconfirmedSend.id
    }

    /**
     * Sends the composer's contents, or, given `widgetText`, a message from a
     * widget (a follow-up button or form answers) that leaves the composer as is.
     */
    async function handleSubmit(
        clientMessageId: string | null = null,
        widgetText: string | null = null,
    ): Promise<boolean> {
        if (isSending) return false

        const pendingQuestion = (
            pendingApproval?.approvals ?? (pendingApproval ? [pendingApproval] : [])
        ).find((approval) => approval.tool_name === ASK_USER_TOOL_NAME)
        const typedAnswer = userMessage.trim()
        if (widgetText === null && pendingQuestion && typedAnswer) {
            const text = quote ? `${quote.replace(/^/gm, '> ')}\n\n${typedAnswer}` : typedAnswer
            userMessage = ''
            quote = null
            await handleQuestionAnswer(pendingQuestion, { selected: [], text })
            return true
        }

        const fromComposer = widgetText === null
        const userMsg = fromComposer ? userMessage.trim() : widgetText
        const readyAttachments = fromComposer ? pendingUploads.filter((u) => !u.uploading) : []
        if (fromComposer && pendingUploads.some((u) => u.uploading)) {
            return false
        }
        if (
            data.imageSupport === false &&
            readyAttachments.some((u) => isModelImage(u.contentType))
        ) {
            toast.error("Can't send images to this model", {
                description: chatImageHint(modelLabel),
            })
            return false
        }
        const submitMentionedDocs = fromComposer ? [...mentionedDocs] : []
        const submitQuote = fromComposer ? quote : null
        if (!userMsg && readyAttachments.length === 0 && submitMentionedDocs.length === 0) {
            return false
        }

        const displayPath = getDisplayPath(chatMessages)
        const parentId = displayPath.length > 0 ? displayPath[displayPath.length - 1].id : undefined

        const attachmentIds = readyAttachments.map((u) => u.id)
        const requestMessageId =
            clientMessageId ??
            composerMessageId(
                JSON.stringify([
                    userMsg,
                    attachmentIds,
                    submitMentionedDocs.map((doc) => doc.document_id),
                    submitQuote,
                ]),
            )

        isSending = true
        offerNotifications()
        newMessageIds = new Set()

        let response: Response
        try {
            response = await fetch(`/api/chat/${data.chat.id}/messages`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    content: userMsg,
                    role: 'user',
                    parentId,
                    attachmentIds,
                    mentionedDocuments: submitMentionedDocs,
                    quote: submitQuote ?? undefined,
                    clientMessageId: requestMessageId,
                }),
            })
        } catch (err) {
            isSending = false
            console.error('Failed to send message to chat session', err)
            toast.error('Message not sent. Check your connection and try again.')
            return false
        }

        if (!response.ok) {
            isSending = false
            if (response.status === 409) {
                const body = (await response.json().catch(() => null)) as {
                    retryAfterRun?: boolean
                } | null
                if (body?.retryAfterRun) {
                    return new Promise((resolve) =>
                        setTimeout(() => resolve(handleSubmit(requestMessageId, widgetText)), 150),
                    )
                } else {
                    void resumeActiveStreamIfNeeded()
                    toast.info(
                        'The previous response is still in progress. Reconnecting to it now.',
                    )
                }
            } else {
                const message = await apiErrorMessage(response)
                console.error('Failed to send message to chat session', message)
                toast.error('Message not sent', { description: message })
            }
            return false
        }

        // Success — build optimistic message and clear composer
        const responseBody = (await response.json()) as {
            messageId: string
            status: string
            queued?: boolean
            persisted?: boolean
        }
        if (fromComposer) unconfirmedSend = null
        if (responseBody.persisted) {
            if (fromComposer) {
                userMessage = ''
                quote = null
                mentionedDocs = []
                pendingUploads.forEach(revokePreview)
                pendingUploads = []
            }
            isSending = false
            await invalidate(`app:chat:${data.chat.id}`)
            void resumeActiveStreamIfNeeded()
            return true
        }
        const { messageId } = responseBody
        const wasQueued = responseBody.queued === true

        let messageContent: string | UserMessageBlock[]
        const mentionBlocks: UserMessageBlock[] = submitMentionedDocs.map((doc) => ({
            type: 'document',
            source: {
                type: 'omni_mention',
                document_id: doc.document_id,
                title: doc.title,
                ...(doc.source_type ? { source_type: doc.source_type } : {}),
                ...(doc.content_type ? { content_type: doc.content_type } : {}),
            },
        }))
        const quoteBlocks: UserMessageBlock[] = submitQuote
            ? [{ type: 'document', source: { type: 'omni_quote', text: submitQuote } }]
            : []
        const hasRichBlocks =
            quoteBlocks.length > 0 || mentionBlocks.length > 0 || attachmentIds.length > 0
        if (hasRichBlocks) {
            for (const up of pendingUploads) {
                uploadFilenames[up.id] = up.filename
                uploadContentTypes[up.id] = up.contentType
            }
            const uploadBlocks: UserMessageBlock[] = attachmentIds.map((id) => {
                const up = pendingUploads.find((u) => u.id === id)
                const isImage = isModelImage(up?.contentType)
                return {
                    type: isImage ? 'image' : 'document',
                    source: { type: 'omni_upload', upload_id: id },
                }
            })
            const blocks: UserMessageBlock[] = [...quoteBlocks, ...mentionBlocks, ...uploadBlocks]
            if (userMsg) blocks.push({ type: 'text', text: userMsg })
            messageContent = blocks
        } else {
            messageContent = userMsg
        }

        const newUserMessage: ChatMessage = {
            id: messageId,
            chatId: data.chat.id,
            parentId: parentId ?? null,
            message: {
                role: 'user',
                content: messageContent,
            } as unknown as ChatMessage['message'],
            contentText: userMsg,
            error: null,
            messageSeqNum: nextMessageSeqNum(chatMessages),
            createdAt: new Date(),
        }

        // Clear composer state only on success. Failure leaves DOM intact.
        if (fromComposer) {
            userMessage = ''
            quote = null
            mentionedDocs = []
            pendingUploads.forEach(revokePreview)
            pendingUploads = []
        }
        isSending = false
        if (wasQueued) {
            const placeholder = { ...newUserMessage, parentId: null }
            const processed = processMessages([placeholder])[0]
            if (processed) {
                pendingSteeringMessages = [
                    ...pendingSteeringMessages,
                    { message: newUserMessage, processed },
                ]
            }
        } else {
            // A resent draft that the first attempt had saved comes back with its id.
            if (!chatMessages.some((message) => message.id === newUserMessage.id)) {
                chatMessages = [...chatMessages, newUserMessage]
            }
            selectBranch(newUserMessage.parentId, newUserMessage.id)
            // A new message moves the chat past any paused tool calls, and the
            // server expires their approvals, so their cards must go too.
            pendingApproval = null
            oauthEventByToolCallId = {}
            oauthBlockerActive = false
        }
        isAwayFromBottom = false

        scrollUserMessageToTop()
        if (!wasQueued) {
            streamResponse(data.chat.id)
        }
        return true
    }

    function formatMessageTimestamp(date: Date): string {
        return formatChatTimestamp(date, data.user.configuration)
    }
</script>

<svelte:head>
    <title>{data.chat.title ? `${data.chat.title} - Omni` : 'Omni'}</title>
</svelte:head>

{#snippet branchNavigation(message: ProcessedMessage)}
    <div
        data-testid={`branch-nav-${message.origMessageId}`}
        class="text-muted-foreground can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 flex items-center gap-0.5 text-xs transition-opacity">
        <Button
            data-testid="branch-prev"
            size="icon"
            variant="ghost"
            class="h-6 w-6 cursor-pointer pointer-coarse:size-8"
            disabled={message.siblingIndex === 0}
            onclick={() => switchBranch(message.parentMessageId ?? null, 'prev')}>
            <ChevronLeft class="h-3.5 w-3.5" />
        </Button>
        <span data-testid="branch-position" class="min-w-[3ch] text-center"
            >{(message.siblingIndex ?? 0) + 1}/{message.siblingIds?.length ?? 1}</span>
        <Button
            data-testid="branch-next"
            size="icon"
            variant="ghost"
            class="h-6 w-6 cursor-pointer pointer-coarse:size-8"
            disabled={message.siblingIndex === (message.siblingIds?.length ?? 1) - 1}
            onclick={() => switchBranch(message.parentMessageId ?? null, 'next')}>
            <ChevronRight class="h-3.5 w-3.5" />
        </Button>
    </div>
{/snippet}

{#snippet messageTimestamp(message: ProcessedMessage, alwaysVisible = false)}
    {#if message.createdAt}
        <span
            class={cn(
                'text-muted-foreground text-xs',
                !alwaysVisible &&
                    'can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 transition-opacity',
            )}>
            {formatMessageTimestamp(message.createdAt)}
        </span>
    {/if}
{/snippet}

{#snippet pendingApprovalCards(pending: ApprovalRequiredEvent)}
    {@const all = pending.approvals ?? [pending]}
    {@const actions = actionApprovals()}
    {@const settingChange = all.find((approval) => approval.tool_name === CHANGE_SETTING_TOOL_NAME)}
    {@const asked = all.find((approval) => approval.tool_name === ASK_USER_TOOL_NAME)}
    {@const question = asked ? parseQuestion(asked.tool_input) : null}
    {#if asked && question}
        <QuestionCard
            {question}
            status="pending"
            asker={asked.subagent_title}
            onAnswer={(answer) => handleQuestionAnswer(asked, answer)}
            onSkip={() => handleQuestionSkip(asked)} />
    {:else if settingChange}
        {#key settingChange.approval_id}
            <SettingChangeCard
                chatId={data.chat.id}
                approvalId={settingChange.approval_id}
                onDecide={(card) => handleSettingChange(settingChange, card)} />
        {/key}
    {:else if actions.length > 0}
        <ToolApprovalCard
            approvals={actions}
            canAlwaysAllow={data.skipApprovalsEnabled}
            onDecide={handleApproval}
            timezone={data.user.configuration.timezone ?? 'UTC'} />
    {/if}
{/snippet}

{#snippet quoteText(text: string, className: string)}
    <blockquote
        data-testid="message-quote"
        title={text}
        class={cn(
            'border-input text-muted-foreground line-clamp-4 border-l-2 pl-2.5 text-sm leading-5 break-words whitespace-pre-wrap',
            className,
        )}>
        {text}
    </blockquote>
{/snippet}

{#snippet userMessageContent(message: ProcessedMessage, queued = false)}
    {#if editingMessageId === message.origMessageId}
        {@const editedQuote = message.content.find(
            (b): b is QuoteMessageContent => b.type === 'quote',
        )}
        <div class="w-full sm:max-w-[80%]">
            {#if editedQuote}
                {@render quoteText(editedQuote.text, 'mb-2')}
            {/if}
            <!-- 16px on phones: iOS zooms into smaller text fields. -->
            <textarea
                class="border-border bg-card w-full resize-none rounded-2xl border px-4 py-3 text-base focus:outline-none sm:px-6 sm:py-4 sm:text-sm"
                rows={3}
                bind:value={editingContent}
                onkeydown={(e) => {
                    // As in the composer: on-screen keyboards have no Shift+Enter.
                    if (e.key === 'Enter' && !e.shiftKey && !coarsePointer.current) {
                        e.preventDefault()
                        handleEdit(message.origMessageId, editingContent)
                    }
                }}></textarea>
            <div class="mt-1 flex justify-end gap-1">
                <Button
                    size="sm"
                    class="cursor-pointer"
                    onclick={() => handleEdit(message.origMessageId, editingContent)}>
                    Submit
                </Button>
                <Button
                    size="sm"
                    variant="outline"
                    class="cursor-pointer"
                    onclick={() => (editingMessageId = null)}>
                    Cancel
                </Button>
            </div>
        </div>
    {:else}
        {@const firstText = message.content.find((b): b is TextMessageContent => b.type === 'text')}
        {@const uploads = message.content.filter(
            (b): b is UploadMessageContent => b.type === 'upload',
        )}
        {@const mentions = message.content.filter(
            (b): b is MentionMessageContent => b.type === 'mention',
        )}
        {@const quoted = message.content.find((b): b is QuoteMessageContent => b.type === 'quote')}
        {@const widgetResponse = firstText ? parseWidgetResponse(firstText.text) : null}
        <div class="flex max-w-xl flex-col items-end gap-2">
            {#if mentions.length > 0}
                <div class="mb-2 flex flex-wrap justify-end gap-1">
                    {#each mentions as m (m.id)}
                        {@const iconPath = getDocumentIconPath(m.sourceType, m.contentType)}
                        <span
                            class="bg-muted text-foreground inline-flex max-w-64 items-center gap-1.5 rounded-full border px-1.5 py-0.5 align-baseline text-sm select-none">
                            {#if iconPath}
                                <img
                                    src={iconPath}
                                    alt=""
                                    class="h-3.5 w-3.5 shrink-0 object-contain" />
                            {:else}
                                <FileText class="h-3.5 w-3.5 shrink-0" />
                            {/if}
                            <span class="truncate">{m.title}</span>
                        </span>
                    {/each}
                </div>
            {/if}
            {#if uploads.length > 0}
                <div class="mb-2 flex flex-wrap items-center justify-end gap-2">
                    {#each uploads as up (up.uploadId)}
                        {@const isImage = isModelImage(uploadContentTypes[up.uploadId])}
                        <UploadChip
                            filename={uploadFilenames[up.uploadId]}
                            previewUrl={isImage
                                ? `/api/uploads/${encodeURIComponent(up.uploadId)}/content`
                                : undefined}
                            expandable={isImage} />
                    {/each}
                </div>
            {/if}
            {#if widgetResponse}
                <WidgetResponseBubble
                    response={widgetResponse}
                    form={widgetForms.get(
                        widgetFormKey(widgetResponse.widgetId, widgetResponse.formId),
                    ) ?? null}
                    {queued} />
            {:else if firstText || quoted}
                <!-- Shown as typed: as markdown, single line breaks would vanish and
                     a "#" or "_" in plain text would change its look. -->
                <div
                    class={cn(
                        queued ? 'bg-chat-queued-message/40' : 'bg-muted',
                        'text-foreground w-fit max-w-full rounded-xl px-4 py-2.5 text-base leading-7 break-words',
                    )}>
                    {#if quoted}
                        {@render quoteText(quoted.text, firstText ? 'mt-0.5 mb-1.5' : 'my-0.5')}
                    {/if}
                    {#if firstText}
                        <div class="whitespace-pre-wrap">{firstText.text}</div>
                    {/if}
                </div>
            {/if}
            <div
                class={cn(
                    'mx-0.5 mt-1 flex items-center justify-end gap-1',
                    !queued && 'absolute top-full right-0',
                )}>
                {@render messageTimestamp(message, queued)}
                {#if queued}
                    <span class="text-muted-foreground text-xs" aria-hidden="true">·</span>
                    <span class="text-muted-foreground text-xs">Queued</span>
                {/if}
                {#if message.siblingIds && message.siblingIds.length > 1}
                    {@render branchNavigation(message)}
                {/if}
                {#if !isStreaming}
                    <Button
                        size="icon"
                        variant="ghost"
                        class="can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 h-7 w-7 cursor-pointer transition-opacity pointer-coarse:size-9"
                        aria-label="Retry message"
                        data-testid={`retry-message-${message.origMessageId}`}
                        onclick={() => handleEdit(message.origMessageId, firstText?.text ?? '')}>
                        <RotateCcw class="h-3.5 w-3.5" />
                    </Button>
                    {#if !widgetResponse}
                        <Button
                            size="icon"
                            variant="ghost"
                            class="can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 h-7 w-7 cursor-pointer transition-opacity pointer-coarse:size-9"
                            aria-label="Edit message"
                            onclick={() => {
                                editingMessageId = message.origMessageId
                                editingContent = firstText?.text ?? ''
                            }}>
                            <Pencil class="h-3.5 w-3.5" />
                        </Button>
                    {/if}
                    <Button
                        size="icon"
                        variant="ghost"
                        class="can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 h-7 w-7 cursor-pointer transition-opacity pointer-coarse:size-9"
                        aria-label="Copy message"
                        onclick={() => copyMessageToClipboard(message)}>
                        {#if copiedMessageId === message.id}
                            <Check class="h-3.5 w-3.5 text-green-600" />
                        {:else}
                            <Copy class="h-3.5 w-3.5" />
                        {/if}
                    </Button>
                {/if}
            </div>
        </div>
    {/if}
{/snippet}

{#snippet messageControls(message: ProcessedMessage, isLast: boolean)}
    <div class="flex items-center justify-start gap-1" data-role="message-controls">
        <!-- Copy message, feedback upvote/downvote -->
        <Tooltip.Provider delayDuration={300}>
            <Tooltip.Root>
                <Tooltip.Trigger>
                    {#snippet child({ props })}
                        <Button
                            {...props}
                            class="cursor-pointer pointer-coarse:size-10"
                            size="icon-sm"
                            variant="ghost"
                            aria-label="Copy message"
                            onclick={() => copyMessageToClipboard(message)}>
                            {#if copiedMessageId === message.id}
                                <Check class="text-success-foreground size-4" />
                            {:else}
                                <Copy class="size-4" />
                            {/if}
                        </Button>
                    {/snippet}
                </Tooltip.Trigger>
                <Tooltip.Content>
                    <p>Copy message</p>
                </Tooltip.Content>
            </Tooltip.Root>
        </Tooltip.Provider>
        {#if !messageFeedback[message.origMessageId] || messageFeedback[message.origMessageId] === 'upvote'}
            <Tooltip.Provider delayDuration={300}>
                <Tooltip.Root>
                    <Tooltip.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                class={cn(
                                    'cursor-pointer pointer-coarse:size-10',
                                    messageFeedback[message.origMessageId] === 'upvote' &&
                                        'text-success-foreground',
                                )}
                                size="icon-sm"
                                variant="ghost"
                                aria-label="Good response"
                                onclick={() => handleFeedback(message.origMessageId, 'upvote')}>
                                <ThumbsUp class="size-4" />
                            </Button>
                        {/snippet}
                    </Tooltip.Trigger>
                    <Tooltip.Content>
                        <p>Good response</p>
                    </Tooltip.Content>
                </Tooltip.Root>
            </Tooltip.Provider>
        {/if}
        {#if !messageFeedback[message.origMessageId] || messageFeedback[message.origMessageId] === 'downvote'}
            <Tooltip.Provider delayDuration={300}>
                <Tooltip.Root>
                    <Tooltip.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                class={cn(
                                    'cursor-pointer pointer-coarse:size-10',
                                    messageFeedback[message.origMessageId] === 'downvote' &&
                                        'text-danger-foreground',
                                )}
                                size="icon-sm"
                                variant="ghost"
                                aria-label="Bad response"
                                onclick={() => handleFeedback(message.origMessageId, 'downvote')}>
                                <ThumbsDown class="size-4" />
                            </Button>
                        {/snippet}
                    </Tooltip.Trigger>
                    <Tooltip.Content>
                        <p>Bad response</p>
                    </Tooltip.Content>
                </Tooltip.Root>
            </Tooltip.Provider>
        {/if}
        {#if isLast}
            <Tooltip.Provider delayDuration={300}>
                <Tooltip.Root>
                    <Tooltip.Trigger>
                        {#snippet child({ props })}
                            <Button
                                {...props}
                                class="cursor-pointer pointer-coarse:size-10"
                                size="icon-sm"
                                variant="ghost"
                                disabled={isSending || isStreaming || retrying}
                                aria-label="Retry"
                                onclick={retryLastUserMessage}>
                                <RotateCcw class="size-4" />
                            </Button>
                        {/snippet}
                    </Tooltip.Trigger>
                    <Tooltip.Content>
                        <p>Retry</p>
                    </Tooltip.Content>
                </Tooltip.Root>
            </Tooltip.Provider>
        {/if}
        {#if modelLabel}
            <span data-testid="chat-model" class="text-faint-foreground ml-2 text-xs">
                {modelLabel}
            </span>
        {/if}
    </div>
{/snippet}

{#snippet errorAlert(
    failure: ReturnType<typeof describeChatError>,
    onRetry: (() => void) | null,
    retryLabel: string,
    extraDetail: string | null = null,
    showProvidersLink = true,
)}
    <InlineAlert
        tone="danger"
        title={failure.title}
        description={failure.description ?? undefined}
        details={[failure.details, extraDetail].filter((part) => part).join('\n') || undefined}>
        {#snippet action()}
            {#if onRetry}
                <Button
                    size="sm"
                    variant="outline"
                    class="cursor-pointer"
                    disabled={isSending || retrying}
                    onclick={onRetry}>
                    {retryLabel}
                </Button>
            {/if}
        {/snippet}
        {#snippet link()}
            {#if data.user.role === 'admin' && showProvidersLink}
                <a
                    href="/admin/settings/llm"
                    class="text-link cursor-pointer underline-offset-2 hover:underline">
                    Open AI providers
                </a>
            {/if}
        {/snippet}
    </InlineAlert>
{/snippet}

<div class="flex h-full flex-col">
    <!-- Chat Container -->
    <div bind:this={chatAreaRef} class="relative flex min-h-0 flex-1 overflow-hidden">
        <div
            class={cn(
                'from-background pointer-events-none absolute inset-x-0 top-0 z-10 h-6 bg-gradient-to-b to-transparent transition-opacity duration-300',
                showTopShadow ? 'opacity-100' : 'opacity-0',
            )}>
        </div>
        <ChatSeekmap
            messages={processedMessages}
            area={chatAreaRef}
            scroller={chatContainerRef}
            content={chatContentRef}
            cleanReply={(text) => stripThinkingContent(text, 'thinking')} />
        <div
            bind:this={chatContainerRef}
            class="flex h-full w-full flex-col overflow-x-hidden overflow-y-auto overscroll-contain pt-6">
            <div
                bind:this={chatContentRef}
                data-testid="chat-content"
                class="mx-auto flex w-full max-w-3xl min-w-0 flex-col px-4 pb-8 sm:px-6"
                style:padding-bottom={bottomPadding !== null ? `${bottomPadding}px` : undefined}>
                {#if chatProject}
                    <div
                        class="bg-muted/50 mb-4 flex items-center justify-between rounded-lg border px-4 py-2">
                        <div class="flex min-w-0 items-center gap-2 text-sm">
                            <span class="text-muted-foreground shrink-0">Project:</span>
                            <a
                                href="/projects/{chatProject.id}"
                                class="cursor-pointer truncate font-medium hover:underline">
                                {chatProject.name}
                            </a>
                        </div>
                        <DropdownMenu.Root>
                            <DropdownMenu.Trigger>
                                {#snippet child({ props })}
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        class="h-6 shrink-0 cursor-pointer px-2 text-xs"
                                        {...props}>
                                        Move
                                        <ChevronsUpDown class="ml-1 h-3 w-3" />
                                    </Button>
                                {/snippet}
                            </DropdownMenu.Trigger>
                            <DropdownMenu.Content align="end">
                                {#if data.chat.projectId}
                                    <DropdownMenu.Item
                                        class="cursor-pointer"
                                        onclick={() => moveToProject(null)}>
                                        Remove from project
                                    </DropdownMenu.Item>
                                    <DropdownMenu.Separator />
                                {/if}
                                {#each data.projects.filter((p) => p.id !== data.chat.projectId) as project (project.id)}
                                    <DropdownMenu.Item
                                        class="cursor-pointer"
                                        onclick={() => moveToProject(project.id)}>
                                        {project.name}
                                    </DropdownMenu.Item>
                                {/each}
                            </DropdownMenu.Content>
                        </DropdownMenu.Root>
                    </div>
                {/if}
                <!-- Existing Messages -->
                {#each processedMessages as message, i (message.renderKey)}
                    {#if i === firstNewMessageIndex}
                        <div
                            bind:this={newDividerRef}
                            transition:fade={{ duration: 150 }}
                            role="separator"
                            aria-label="New messages"
                            data-testid="new-messages-divider"
                            class="text-foreground mt-4 -mb-4 flex items-center gap-3 text-xs font-medium">
                            <div class="bg-input h-px flex-1"></div>
                            New
                            <div class="bg-input h-px flex-1"></div>
                        </div>
                    {/if}
                    {#if message.role === 'user'}
                        <!-- User Message -->
                        {#if i === lastUserMessageIndex}
                            <div
                                data-testid={`chat-message-${message.origMessageId}`}
                                data-seekmap-key={message.renderKey}
                                class="group relative mt-8 flex w-full min-w-0 flex-col items-end"
                                bind:this={lastUserMessageRef}>
                                {@render userMessageContent(message)}
                            </div>
                        {:else}
                            <div
                                data-testid={`chat-message-${message.origMessageId}`}
                                data-seekmap-key={message.renderKey}
                                class="group relative mt-8 flex w-full min-w-0 flex-col items-end">
                                {@render userMessageContent(message)}
                            </div>
                        {/if}
                    {:else if message.role === 'assistant'}
                        <!-- Assistant Message -->
                        <div
                            data-testid={`chat-message-${message.origMessageId}`}
                            class="group mt-8 flex w-full min-w-0 flex-col gap-4">
                            <div
                                class="prose prose-base prose-headings:font-semibold prose-h1:text-lg prose-h2:text-lg prose-h3:text-base prose-headings:mt-6 prose-headings:mb-2 prose-p:my-3 prose-headings:text-foreground prose-p:text-foreground prose-li:text-foreground prose-strong:text-foreground prose-code:text-foreground prose-code:before:content-none prose-code:after:content-none prose-a:text-link dark:prose-invert max-w-none min-w-0 overflow-visible [&_pre_code]:text-inherit">
                                <ToolCallsGroup
                                    content={message.content}
                                    isStreaming={isStreaming && i === processedMessages.length - 1}
                                    {stripThinkingContent}
                                    isAdmin={data.user.role === 'admin'}
                                    hasError={Boolean(message.error) ||
                                        (Boolean(error) && i === processedMessages.length - 1)}
                                    startedAt={message.startedAt}
                                    completedAt={message.completedAt}
                                    onOAuthComplete={() => streamResponse(data.chat.id)}
                                    {thinkingText}
                                    isPaused={(Boolean(pendingApproval) || oauthBlockerActive) &&
                                        i === processedMessages.length - 1}
                                    activeArtifactKey={artifactPaneOpen ? activeArtifactKey : null}
                                    emphasizeArtifactKey={isStreaming &&
                                    !artifactPaneOpen &&
                                    panelArtifacts.length > 0
                                        ? panelArtifacts[panelArtifacts.length - 1].key
                                        : null}
                                    onOpenArtifact={toggleArtifactPane}
                                    {resolveCitation}
                                    onPreviewCitation={previewCitation}
                                    subagentRuns={subagents.runs} />
                            </div>
                            {#if message.error}
                                {@const failure = describeChatError(
                                    message.error.message,
                                    message.error,
                                    { isAdmin: data.user.role === 'admin' },
                                )}
                                {@render errorAlert(
                                    failure,
                                    i !== processedMessages.length - 1 ||
                                        isStreaming ||
                                        message.error.usageDenied
                                        ? null
                                        : message.error.kind
                                          ? () => continueTurn(message.origMessageId)
                                          : retryLastUserMessage,
                                    message.error.kind ? 'Continue' : 'Retry',
                                    streamErrorDetail(message.error),
                                    !message.error.kind &&
                                        (!message.error.usageDenied ||
                                            message.error.usageDenied.scope ===
                                                TOKEN_ALLOWANCE_SCOPE),
                                )}
                            {/if}
                            {#if error && i === processedMessages.length - 1}
                                {@render errorAlert(
                                    describeChatError(error, { statusCode: null }),
                                    isStreaming ? null : retryLastUserMessage,
                                    'Retry',
                                    errorDetail,
                                )}
                            {/if}
                            {#if pendingApproval && !oauthBlockerActive && i === processedMessages.length - 1}
                                {@render pendingApprovalCards(pendingApproval)}
                            {/if}
                            {#if !isStreaming}
                                {@const sources = collectSources(message)}
                                {#if sources.length > 0}
                                    <div>
                                        <SourcesSheet
                                            {sources}
                                            userConfiguration={data.user.configuration}
                                            onPreviewCitation={previewCitation} />
                                    </div>
                                {/if}
                            {/if}
                            <div
                                class={cn(
                                    '-mt-1 -ml-2 flex items-center gap-1',
                                    i !== processedMessages.length - 1 &&
                                        'can-hover:opacity-0 can-hover:group-hover:opacity-100 can-hover:group-focus-within:opacity-100 transition-opacity',
                                )}>
                                {#if message.siblingIds && message.siblingIds.length > 1}
                                    {@render branchNavigation(message)}
                                {/if}
                                {#if !(isStreaming && i === processedMessages.length - 1) && !(error && i === processedMessages.length - 1) && !(message.error && !message.error.kind)}
                                    {@render messageControls(
                                        message,
                                        i === processedMessages.length - 1,
                                    )}
                                {/if}
                            </div>
                        </div>
                    {/if}
                {/each}

                {#each pendingSteeringMessages as pending (pending.message.id)}
                    <div
                        data-testid={`queued-chat-message-${pending.message.id}`}
                        class="group mt-8 flex w-full min-w-0 flex-col items-end">
                        {@render userMessageContent(pending.processed, true)}
                    </div>
                {/each}

                {#if pendingApproval && !oauthBlockerActive && processedMessages[processedMessages.length - 1]?.role !== 'assistant'}
                    {@render pendingApprovalCards(pendingApproval)}
                {/if}

                <!-- Streaming AI Response -->
                {#if (isStreaming && !streamingContentVisible) || (error && processedMessages[processedMessages.length - 1]?.role !== 'assistant')}
                    <div class="mt-8">
                        {#if error}
                            {@render errorAlert(
                                describeChatError(error),
                                isStreaming ? null : retryLastUserMessage,
                                'Retry',
                                errorDetail,
                            )}
                        {:else if isStreaming}
                            <ThinkingIndicator text={thinkingText} />
                        {/if}
                    </div>
                {:else if awaitingResponse}
                    <!-- The request that should start this reply was lost, e.g. the
                    tab closed or the connection dropped right after sending. -->
                    <div class="mt-8">
                        <InlineAlert
                            tone="info"
                            title="No response yet"
                            description="The last message has not been answered.">
                            {#snippet action()}
                                <Button
                                    size="sm"
                                    variant="outline"
                                    class="cursor-pointer"
                                    onclick={() => streamResponse(data.chat.id)}>
                                    Get response
                                </Button>
                            {/snippet}
                        </InlineAlert>
                    </div>
                {/if}

                <ExtensionSlot
                    name="chat.afterMessages"
                    extensionData={data.extensions}
                    props={{
                        chatId: data.chat.id,
                        assistantMessageIds,
                        lastAssistantMessageId: assistantMessageIds.at(-1) ?? null,
                        isBusy:
                            isStreaming ||
                            Boolean(pendingApproval) ||
                            oauthBlockerActive ||
                            Boolean(error) ||
                            Boolean(processedMessages.at(-1)?.error),
                        submitFeedback: handleFeedback,
                    }} />
            </div>

            <QuoteSelection
                content={chatContentRef}
                scroller={chatContainerRef}
                composer={composerRef}
                onReply={(text) => {
                    if (text.length > MAX_QUOTE_LENGTH) {
                        toast.error('That selection is too long to quote', {
                            description: 'Select a shorter part of the text.',
                        })
                        return
                    }
                    quote = text
                    userInputRef?.focusAtEnd()
                }} />

            {#snippet uploadChips()}
                {#if quote}
                    <div
                        data-testid="composer-quote"
                        class="bg-accent text-muted-foreground mb-1 flex items-start gap-2 rounded-lg py-1.5 pr-1.5 pl-3 text-sm leading-5">
                        <Reply class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                        <span class="sr-only">Replying to</span>
                        <div class="line-clamp-2 min-w-0 flex-1 py-px break-words" title={quote}>
                            {quote}
                        </div>
                        <!-- Enter on this button must not reach the composer, which would send. -->
                        <button
                            type="button"
                            aria-label="Remove quote"
                            class="hover:text-foreground focus-visible:ring-ring grid size-6 shrink-0 cursor-pointer place-items-center rounded-md outline-none focus-visible:ring-2 pointer-coarse:size-8"
                            onkeydown={(e) => e.stopPropagation()}
                            onclick={() => {
                                quote = null
                                userInputRef?.focus()
                            }}>
                            <X class="size-4" />
                        </button>
                    </div>
                {/if}
                {#if pendingUploads.length > 0}
                    <div class="flex flex-wrap items-center gap-2">
                        {#each pendingUploads as up (up.id)}
                            <UploadChip
                                filename={up.filename}
                                uploading={up.uploading}
                                previewUrl={up.previewUrl}
                                onRemove={() => removePendingUpload(up.id)} />
                        {/each}
                    </div>
                {/if}
            {/snippet}

            <!-- Input -->
            <!-- mt-auto keeps the composer at the bottom of a chat shorter than the screen, where sticky alone would not move it. -->
            <div
                bind:this={composerRef}
                class="sticky bottom-0 isolate z-20 mt-auto flex flex-col items-center">
                <div
                    class="from-background pointer-events-none h-4 w-full bg-gradient-to-t to-transparent sm:h-6">
                </div>
                <div
                    class="bg-background flex w-full flex-col items-center pb-[max(0.5rem,env(safe-area-inset-bottom))] sm:pb-4">
                    {#if isAwayFromBottom}
                        <div
                            class="pointer-events-none absolute inset-x-0 bottom-full z-20 mb-3 flex justify-center">
                            <Button
                                type="button"
                                variant="outline"
                                size="icon"
                                class="bg-popover pointer-events-auto size-8 cursor-pointer rounded-full shadow-md pointer-coarse:size-10"
                                aria-label="Scroll to bottom"
                                title="Scroll to bottom"
                                onclick={scrollToBottom}>
                                <ArrowDown class="h-4 w-4" />
                            </Button>
                        </div>
                    {/if}
                    <div class="w-full max-w-3xl px-3 sm:px-6">
                        <input
                            bind:this={uploadInputEl}
                            type="file"
                            multiple
                            class="hidden"
                            onchange={(e) =>
                                handleFilesSelected((e.target as HTMLInputElement).files)} />
                        {#snippet folderMenuItems({ close }: { close: () => void })}
                            <ChatFolderMenuItems
                                folder={chatFolders.folderOf(data.chat.id)}
                                onChoose={chooseFolder}
                                {close} />
                        {/snippet}
                        {#snippet folderStrip()}
                            {@const folder = chatFolders.folderOf(data.chat.id)}
                            {#if folder}
                                <ChatFolderStrip {folder} onChoose={chooseFolder} />
                            {/if}
                        {/snippet}
                        <UserInput
                            bind:this={userInputRef}
                            bind:value={userMessage}
                            bind:mentionedDocs
                            inputMode="chat"
                            onSubmit={async () => {
                                await handleSubmit()
                            }}
                            onInput={(v) => (userMessage = v)}
                            onAttachClick={() => uploadInputEl?.click()}
                            addMenuItems={canUseFolders ? folderMenuItems : undefined}
                            header={canUseFolders && chatFolders.folderOf(data.chat.id)
                                ? folderStrip
                                : undefined}
                            onFilesDropped={(files) => handleFilesSelected(files)}
                            attachments={uploadChips}
                            placeholders={{
                                chat: questionPending ? 'Or reply directly…' : 'Reply...',
                                search: 'Search for something else...',
                            }}
                            {isStreaming}
                            allowSubmitWhileStreaming
                            {stopInProgress}
                            isLoading={isSending}
                            canSubmit={!isSending &&
                                !pendingUploads.some((u) => u.uploading) &&
                                (userMessage.trim().length > 0 ||
                                    mentionedDocs.length > 0 ||
                                    pendingUploads.filter((u) => !u.uploading).length > 0)}
                            onStop={handleStop}
                            fixedModelLabel={modelLabel}
                            maxWidth="max-w-none">
                            {#snippet toolbar()}
                                <ApprovalModeMenu
                                    mode={approvalMode}
                                    autoAllowed={data.skipApprovalsEnabled}
                                    hasLocalFolder={chatFolders.folderOf(data.chat.id) !== null}
                                    onChange={changeApprovalMode} />
                            {/snippet}
                        </UserInput>
                    </div>
                </div>
            </div>
        </div>
    </div>
</div>

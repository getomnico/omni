import type { MessageContent, TextMessageContent, ToolMessageContent } from '$lib/types/message'
import { RENDER_WIDGET_TOOL_NAME } from '$lib/widgets/schema'
import { isMemoryWrite } from './memory-tool'

const TOOL_INPUT_KEYS: Record<string, string> = {
    search: 'query',
    search_documents: 'query',
    web_search: 'query',
    fetch_web_page: 'url',
    read_document: 'name',
    write_file: 'path',
    edit_file: 'path',
    read_file: 'path',
    run_bash: 'command',
    run_python: 'code',
    present_artifact: 'title',
    render_widget: 'title',
    search_people: 'query',
    search_chats: 'query',
    list_chats: 'since',
    read_chat: 'chat_id',
    tool_search: 'query',
    load_tool: 'tool_name',
    skill_search: 'query',
    load_skill: 'skill',
    send_email: 'subject',
    get_settings: 'area',
    create_scheduled_task: 'name',
    update_scheduled_task: 'name',
    send_message: 'text',
    local_read_file: 'path',
    local_list_dir: 'path',
    local_glob: 'pattern',
    local_grep: 'pattern',
    local_edit_file: 'path',
    local_write_file: 'path',
    local_run_command: 'command',
}

/** The input field that best describes a call. Connector actions have none. */
export function toolInputKey(toolName: string): string | null {
    return TOOL_INPUT_KEYS[toolName] ?? (toolName.includes('__') ? null : 'query')
}

export type ToolCallDisplayGroup = {
    key: string
    toolName: string
    messages: ToolMessageContent[]
}

export type ToolCallDisplayItem =
    | { type: 'text'; block: TextMessageContent }
    | { type: 'tools'; group: ToolCallDisplayGroup }

export type ToolCallContentParts = {
    work: MessageContent
    // Final text, plus any widgets and memory lines shown alongside it, in order.
    response: Array<TextMessageContent | ToolMessageContent>
}

/** A widget the model rendered, which shows in the conversation rather than the work log. */
export function isShownWidget(block: MessageContent[number]): block is ToolMessageContent {
    return (
        block.type === 'tool' &&
        block.toolUse.name === RENDER_WIDGET_TOOL_NAME &&
        block.status !== 'failed'
    )
}

/** Tool calls that are part of the conversation: widgets and the memory lines. */
export function isShownInline(block: MessageContent[number]): block is ToolMessageContent {
    if (block.type !== 'tool') return false
    return isShownWidget(block) || isMemoryWrite(block)
}

/**
 * The final assistant response is everything after the last working tool call.
 * Text before a tool call is model narration and belongs to the expandable work
 * history; widgets and memory lines count as part of the response wherever they fall
 * after it.
 */
export function splitToolCallContent(content: MessageContent): ToolCallContentParts {
    const lastToolIndex = content.findLastIndex(
        (block) => block.type === 'tool' && !isShownInline(block),
    )

    return {
        work: lastToolIndex === -1 ? [] : content.slice(0, lastToolIndex + 1),
        response: content
            .slice(lastToolIndex + 1)
            .filter(
                (block): block is TextMessageContent | ToolMessageContent =>
                    block.type === 'text' || isShownInline(block),
            ),
    }
}

/**
 * Groups tool calls having the same tool name when they come from the same
 * assistant message, or follow one another with nothing in between. The first
 * occurrence determines the group's position in the timeline, while later
 * result updates append to the existing group.
 */
export function groupToolCallContent(content: MessageContent): ToolCallDisplayItem[] {
    const items: ToolCallDisplayItem[] = []
    const groups = new Map<string, ToolCallDisplayGroup>()

    for (const block of content) {
        if (block.type === 'text') {
            items.push({ type: 'text', block })
            continue
        }
        if (block.type !== 'tool') continue

        const last = items[items.length - 1]
        if (last?.type === 'tools' && last.group.toolName === block.toolUse.name) {
            last.group.messages.push(block)
            continue
        }

        const batchId = block.batchId ?? `tool:${block.toolUse.id}`
        const key = `${batchId}:${block.toolUse.name}`
        const existing = groups.get(key)
        if (existing) {
            existing.messages.push(block)
            continue
        }

        const group: ToolCallDisplayGroup = {
            key,
            toolName: block.toolUse.name,
            messages: [block],
        }
        groups.set(key, group)
        items.push({ type: 'tools', group })
    }

    return items
}

// How a row of several calls of one tool reads, e.g. "Read 3 documents". The single-call labels
// already name their object ("Searched people"), so a count can't just be put after them.
const GROUPED_TOOL_LABELS: Record<string, { loading: string; loaded: string; noun: string }> = {
    fetch_web_page: { loading: 'Fetching', loaded: 'Fetched', noun: 'web pages' },
    read_document: { loading: 'Reading', loaded: 'Read', noun: 'documents' },
    write_file: { loading: 'Writing', loaded: 'Wrote', noun: 'files' },
    edit_file: { loading: 'Editing', loaded: 'Edited', noun: 'files' },
    read_file: { loading: 'Reading', loaded: 'Read', noun: 'files' },
    present_artifact: { loading: 'Presenting', loaded: 'Presented', noun: 'artifacts' },
    search_people: { loading: 'Running', loaded: 'Ran', noun: 'people searches' },
    search_chats: { loading: 'Running', loaded: 'Ran', noun: 'chat searches' },
    list_chats: { loading: 'Listing', loaded: 'Listed', noun: 'chat lists' },
    read_chat: { loading: 'Reading', loaded: 'Read', noun: 'chats' },
    tool_search: { loading: 'Running', loaded: 'Ran', noun: 'tool searches' },
    load_tool: { loading: 'Loading', loaded: 'Loaded', noun: 'tools' },
    load_tool_set: { loading: 'Loading', loaded: 'Loaded', noun: 'tool sets' },
    skill_search: { loading: 'Running', loaded: 'Ran', noun: 'skill searches' },
    load_skill: { loading: 'Loading', loaded: 'Loaded', noun: 'skills' },
    get_settings: { loading: 'Checking', loaded: 'Checked', noun: 'settings areas' },
    get_sync_history: { loading: 'Checking', loaded: 'Checked', noun: 'sync histories' },
    change_setting: { loading: 'Changing', loaded: 'Changed', noun: 'settings' },
    send_email: { loading: 'Sending', loaded: 'Sent', noun: 'emails' },
}

/**
 * The summary of a row grouping `count` calls of one built-in tool. `blocked` is the status to
 * show instead of the verb when the calls need auth or approval, or one failed.
 */
export function groupedToolSummary(
    toolName: string,
    count: number,
    isComplete: boolean,
    blocked: string | null,
    fallback: string,
): string {
    const label = GROUPED_TOOL_LABELS[toolName]
    if (!label) return `${blocked ?? fallback} ×${count}`
    if (blocked) return `${blocked} (${count} ${label.noun})`
    return `${isComplete ? label.loaded : label.loading} ${count} ${label.noun}`
}

export function isToolCallComplete(message: ToolMessageContent): boolean {
    return message.status !== 'running'
}

export type StreamingWorkPartition = {
    collapseActive: boolean
    collapsed: ToolCallDisplayItem[]
    visible: ToolCallDisplayItem[]
    previousStepsCount: number
}

function isGroupComplete(group: ToolCallDisplayGroup): boolean {
    return group.messages.every((message) => isToolCallComplete(message))
}

/**
 * While a multi-round agent run is live (streaming, or paused on an
 * approval/OAuth card that keeps the run open), keep only the newest steps
 * expanded and fold older completed work into a "N previous steps" section.
 * Once the run finishes the caller switches to the single "Worked for X
 * seconds" collapse instead.
 */
export function partitionStreamingWork(
    items: ToolCallDisplayItem[],
    isLive: boolean,
): StreamingWorkPartition {
    const noCollapse: StreamingWorkPartition = {
        collapseActive: false,
        collapsed: [],
        visible: items,
        previousStepsCount: 0,
    }
    if (!isLive) return noCollapse

    const toolGroupIndexes = items
        .map((item, index) => (item.type === 'tools' ? index : -1))
        .filter((index) => index !== -1)
    // Keep up to four completed steps visible before folding older work, and
    // leave the three latest steps expanded once folding starts.
    if (toolGroupIndexes.length <= 4) return noCollapse

    const visibleStart = toolGroupIndexes[toolGroupIndexes.length - 3]
    const collapsed = items.slice(0, visibleStart)
    const visible = items.slice(visibleStart)
    const previousStepsCount = collapsed.filter(
        (item): item is Extract<ToolCallDisplayItem, { type: 'tools' }> =>
            item.type === 'tools' && isGroupComplete(item.group),
    ).length
    return { collapseActive: true, collapsed, visible, previousStepsCount }
}

export function isToolCallFailed(message: ToolMessageContent): boolean {
    return message.status === 'failed'
}

export function formatDuration(start: Date | undefined, end: Date | undefined): string {
    if (!start || !end) return '0s'

    const seconds = Math.max(0, Math.round((end.getTime() - start.getTime()) / 1000))
    if (seconds < 60) return `${seconds}s`

    const minutes = Math.floor(seconds / 60)
    const remainingSeconds = seconds % 60
    if (minutes < 60) {
        return remainingSeconds > 0 ? `${minutes}m ${remainingSeconds}s` : `${minutes}m`
    }

    const hours = Math.floor(minutes / 60)
    const remainingMinutes = minutes % 60
    return remainingMinutes > 0 ? `${hours}h ${remainingMinutes}m` : `${hours}h`
}

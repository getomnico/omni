import type { MessageParam } from '@anthropic-ai/sdk/resources/messages'
import type { ToolMessageContent } from '$lib/types/message'
import {
    MESSAGE_MAIN_AGENT_TOOL_NAME,
    WAIT_FOR_MAIN_AGENT_TOOL_NAME,
    type SubagentRunView,
    type SubagentStatus,
    type SubagentStreamEvent,
} from '$lib/types/subagent'
import { isToolCallComplete, toolInputKey } from './tool-call-display'

const MAX_RESULT_TEXT_CHARS = 4000
const INTERRUPTED_ERROR = 'The sub-agent was interrupted before it finished.'

export type SubagentTranscript = {
    steps: ToolMessageContent[]
    sourceCount: number
}

/** The text of a message one agent sent the other, from its tool call. */
export function messageText(step: ToolMessageContent): string | null {
    const input = step.toolUse.input as Record<string, unknown> | null
    const text = input?.text
    return typeof text === 'string' ? text : null
}

/** Turns a sub-agent's stored conversation into the tool rows the chat draws. */
export function readSubagentTranscript(messages: MessageParam[]): SubagentTranscript {
    const steps = new Map<string, ToolMessageContent>()
    const sources = new Set<string>()

    for (const message of messages) {
        if (typeof message.content === 'string') continue
        for (const block of message.content) {
            if (block.type === 'tool_use') {
                steps.set(block.id, {
                    id: steps.size,
                    type: 'tool',
                    status: 'running',
                    toolUse: { id: block.id, name: block.name, input: block.input },
                })
            } else if (block.type === 'tool_result') {
                const step = steps.get(block.tool_use_id)
                if (!step) continue
                const content =
                    typeof block.content === 'string'
                        ? [{ type: 'text' as const, text: block.content }]
                        : (block.content ?? [])
                const results = content.flatMap((item) => {
                    if (item.type !== 'search_result') return []
                    sources.add(item.source)
                    const sourceType =
                        'source_type' in item && typeof item.source_type === 'string'
                            ? item.source_type
                            : null
                    return [{ title: item.title, source: item.source, source_type: sourceType }]
                })
                const text = content
                    .flatMap((item) => (item.type === 'text' ? [item.text] : []))
                    .join('\n')
                steps.set(block.tool_use_id, {
                    ...step,
                    status: block.is_error ? 'failed' : 'completed',
                    toolResult: { toolUseId: block.tool_use_id, content: results },
                    actionResult: text
                        ? {
                              toolUseId: block.tool_use_id,
                              text: text.slice(0, MAX_RESULT_TEXT_CHARS),
                          }
                        : undefined,
                })
            }
        }
    }

    return { steps: [...steps.values()], sourceCount: sources.size }
}

export function isLiveStatus(status: SubagentStatus): boolean {
    return status === 'running' || status === 'waiting_for_approval'
}

/** What the stream has said about a sub-agent since the page connected. */
export type LiveSubagent = Omit<SubagentRunView, 'report' | 'tokens' | 'sourceCount'>

export function applySubagentEvent(
    live: Record<string, LiveSubagent>,
    event: SubagentStreamEvent,
    now: Date,
): Record<string, LiveSubagent> {
    const current = live[event.runId]
    if (event.type === 'subagent_started') {
        return {
            ...live,
            [event.runId]: {
                runId: event.runId,
                toolCallId: event.toolCallId,
                taskIndex: event.taskIndex,
                title: event.title,
                modelName: event.modelName,
                status: 'running',
                error: null,
                startedAt: current?.startedAt ?? now.toISOString(),
                endedAt: null,
                steps: current?.steps ?? [],
            },
        }
    }
    // A reconnect can start past a run's `subagent_started`; the stored run
    // covers it.
    if (!current) return live

    if (event.type === 'subagent_waiting') {
        return {
            ...live,
            [event.runId]: {
                ...current,
                status: 'waiting_for_approval',
                endedAt: now.toISOString(),
            },
        }
    }
    // Messages from the main agent are shown from the main agent's own
    // message_subagent call, so they don't change the run.
    if (event.type === 'subagent_message') return live
    if (event.type === 'subagent_finished') {
        return {
            ...live,
            [event.runId]: {
                ...current,
                status: event.status,
                error: event.error,
                endedAt: now.toISOString(),
            },
        }
    }

    const index = current.steps.findIndex((step) => step.toolUse.id === event.toolUseId)
    const steps = [...current.steps]
    if (event.kind === 'tool_call') {
        if (index !== -1 || event.toolName === null) return live
        steps.push({
            id: steps.length,
            type: 'tool',
            status: 'running',
            toolUse: {
                id: event.toolUseId,
                name: event.toolName,
                input: { [toolInputKey(event.toolName) ?? 'input']: event.summary },
            },
        })
    } else {
        if (index === -1) return live
        steps[index] = { ...steps[index], status: event.isError ? 'failed' : 'completed' }
    }
    return { ...live, [event.runId]: { ...current, steps } }
}

function mergeSteps(
    stored: ToolMessageContent[],
    live: ToolMessageContent[],
): ToolMessageContent[] {
    const liveById = new Map(live.map((step) => [step.toolUse.id, step]))
    const storedIds = new Set(stored.map((step) => step.toolUse.id))
    return [
        ...stored.map((step) => {
            const update = liveById.get(step.toolUse.id)
            return update && !isToolCallComplete(step) && isToolCallComplete(update)
                ? { ...step, status: update.status }
                : step
        }),
        ...live.filter((step) => !storedIds.has(step.toolUse.id)),
    ]
}

/**
 * Combines stored runs with the stream's updates. A finished run never starts
 * again, so a stored finished status always wins; otherwise the stream is
 * newer than the last fetch.
 */
export function mergeSubagentRuns(
    stored: SubagentRunView[],
    live: Record<string, LiveSubagent>,
): SubagentRunView[] {
    const merged = new Map<string, SubagentRunView>()
    for (const run of stored) merged.set(run.runId, run)

    for (const update of Object.values(live)) {
        const run = merged.get(update.runId)
        if (!run) {
            merged.set(update.runId, { ...update, report: null, tokens: 0, sourceCount: 0 })
            continue
        }
        const steps = mergeSteps(run.steps, update.steps)
        merged.set(
            update.runId,
            isLiveStatus(run.status)
                ? {
                      ...run,
                      status: update.status,
                      error: update.error,
                      endedAt: update.status === 'running' ? null : (run.endedAt ?? update.endedAt),
                      steps,
                  }
                : { ...run, steps },
        )
    }

    return [...merged.values()].sort((a, b) => a.taskIndex - b.taskIndex)
}

/**
 * Sub-agents only run while their chat's run does, so one that still says
 * it's running after the run ended was cut off by a restart.
 */
export function settleSubagentRun(run: SubagentRunView, runEnded: boolean): SubagentRunView {
    if (!runEnded || run.status !== 'running') return run
    return { ...run, status: 'failed', error: INTERRUPTED_ERROR }
}

export function formatClock(milliseconds: number): string {
    const seconds = Math.max(0, Math.floor(milliseconds / 1000))
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

export function formatTokens(tokens: number): string {
    if (tokens < 1000) return `${tokens} tokens`
    return `${Math.round(tokens / 1000)}k tokens`
}

function plural(count: number, noun: string): string {
    return `${count} ${noun}${count === 1 ? '' : 's'}`
}

export function elapsedMs(run: SubagentRunView, now: number): number {
    const end = run.endedAt ? Date.parse(run.endedAt) : now
    return end - Date.parse(run.startedAt)
}

export function delegateLabel(runs: SubagentRunView[], taskCount: number | null): string {
    const count = runs.length > 0 ? runs.length : taskCount
    const subject = count === null ? 'sub-agents' : plural(count, 'sub-agent')
    if (runs.length === 0 || runs.some((run) => isLiveStatus(run.status))) {
        return `Running ${subject}`
    }
    return runs.some((run) => run.status === 'stopped') ? `Stopped ${subject}` : `Ran ${subject}`
}

export function delegateMeta(runs: SubagentRunView[], now: number): string | null {
    if (runs.length === 0) return null
    const waiting = runs.filter((run) => run.status === 'waiting_for_approval').length
    const failed = runs.filter((run) => run.status === 'failed').length
    const cutShort = runs.filter((run) => run.status === 'partial').length
    const counts = [
        waiting > 0 ? `${waiting} waiting for approval` : null,
        failed > 0 ? `${failed} failed` : null,
        cutShort > 0 ? `${cutShort} cut short` : null,
    ].filter((count) => count !== null)
    if (counts.length > 0) return counts.join(' · ')

    const start = Math.min(...runs.map((run) => Date.parse(run.startedAt)))
    const end = Math.max(...runs.map((run) => (run.endedAt ? Date.parse(run.endedAt) : now)))
    return formatClock(end - start)
}

function stepText(step: ToolMessageContent): string {
    const name = step.toolUse.name
    const key = toolInputKey(name)
    const input = step.toolUse.input as Record<string, unknown> | null
    const value = key && input ? input[key] : null
    const detail = typeof value === 'string' ? value : null

    if (name.includes('__')) {
        const [source, action] = name.split('__')
        const sourceName = source.charAt(0).toUpperCase() + source.slice(1).replaceAll('_', ' ')
        return `${sourceName}: ${action.replaceAll('_', ' ')}`
    }
    switch (name) {
        case 'search':
        case 'search_documents':
            return detail ? `Searching for "${detail}"` : 'Searching'
        case 'web_search':
            return detail ? `Searching the web for "${detail}"` : 'Searching the web'
        case 'fetch_web_page':
            return detail ? `Reading ${detail}` : 'Reading a web page'
        case 'read_document':
        case 'read_file':
            return detail ? `Reading ${detail}` : 'Reading a file'
        case 'run_bash':
            return 'Running a command'
        case 'run_python':
            return 'Running a script'
        case 'write_file':
        case 'edit_file':
            return detail ? `Writing ${detail}` : 'Writing a file'
        case MESSAGE_MAIN_AGENT_TOOL_NAME:
            return 'Messaging the main agent'
        case WAIT_FOR_MAIN_AGENT_TOOL_NAME:
            return 'Waiting for the main agent'
        default: {
            const words = name.replaceAll('_', ' ')
            return words.charAt(0).toUpperCase() + words.slice(1)
        }
    }
}

export function subagentLineText(run: SubagentRunView): string {
    switch (run.status) {
        case 'running': {
            const last = run.steps.at(-1)
            if (!last) return 'Starting'
            return isToolCallComplete(last) ? 'Thinking' : stepText(last)
        }
        case 'waiting_for_approval':
            return 'Waiting for your approval'
        case 'completed':
            return [
                run.sourceCount > 0 ? plural(run.sourceCount, 'source') : null,
                run.tokens > 0 ? formatTokens(run.tokens) : null,
            ]
                .filter((part) => part !== null)
                .join(' · ')
        case 'partial': {
            const reason = run.error
                ? run.error.replace(/^Stopped/, 'Cut short').replace(/\.$/, '')
                : 'Cut short'
            return run.tokens > 0 ? `${reason} · ${formatTokens(run.tokens)}` : reason
        }
        case 'failed': {
            // The chat loop prefixes provider errors with its own "Failed to ...".
            const reason = run.error?.replace(/^Failed to generate response: /, '')
            return reason ? `Failed: ${reason}` : 'Failed'
        }
        case 'stopped':
            return `Stopped after ${plural(run.steps.filter(isToolCallComplete).length, 'step')}`
    }
}

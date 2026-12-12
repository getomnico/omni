import type { ToolMessageContent } from './message'

export const DELEGATE_TOOL_NAME = 'delegate'
// The delegate row shows what a wait brings back, so waits get no row of their own.
export const WAIT_TOOL_NAME = 'wait_for_subagents'
export const MESSAGE_SUBAGENT_TOOL_NAME = 'message_subagent'
// A sub-agent's tools for talking to the main agent.
export const MESSAGE_MAIN_AGENT_TOOL_NAME = 'message_main_agent'
export const WAIT_FOR_MAIN_AGENT_TOOL_NAME = 'wait_for_main_agent'

const SUBAGENT_STATUSES = [
    'running',
    'waiting_for_approval',
    'completed',
    'partial',
    'failed',
    'stopped',
] as const

export type SubagentStatus = (typeof SUBAGENT_STATUSES)[number]

export function parseSubagentStatus(value: unknown): SubagentStatus {
    const status = SUBAGENT_STATUSES.find((candidate) => candidate === value)
    if (!status) throw new Error(`Unknown sub-agent status: ${String(value)}`)
    return status
}

// One sub-agent of a `delegate` call, as the chat shows it.
export type SubagentRunView = {
    runId: string
    toolCallId: string
    taskIndex: number
    title: string
    modelName: string | null
    status: SubagentStatus
    error: string | null
    report: string | null
    tokens: number
    sourceCount: number
    startedAt: string
    // Null while the sub-agent is running.
    endedAt: string | null
    steps: ToolMessageContent[]
}

type SubagentEventBase = {
    runId: string
    toolCallId: string
}

export type SubagentStreamEvent = SubagentEventBase &
    (
        | { type: 'subagent_started'; taskIndex: number; title: string; modelName: string }
        | {
              type: 'subagent_step'
              kind: 'tool_call' | 'tool_result'
              toolUseId: string
              toolName: string | null
              summary: string
              isError: boolean
          }
        | { type: 'subagent_waiting' }
        | { type: 'subagent_message'; text: string }
        | { type: 'subagent_finished'; status: SubagentStatus; error: string | null }
    )

export const SUBAGENT_EVENT_TYPES = [
    'subagent_started',
    'subagent_step',
    'subagent_waiting',
    'subagent_message',
    'subagent_finished',
] as const

export type SubagentEventType = (typeof SUBAGENT_EVENT_TYPES)[number]

function stringField(data: Record<string, unknown>, key: string): string {
    const value = data[key]
    if (typeof value !== 'string') throw new Error(`Sub-agent event is missing ${key}`)
    return value
}

export function parseSubagentEvent(type: SubagentEventType, json: string): SubagentStreamEvent {
    const data = JSON.parse(json) as Record<string, unknown>
    const base = {
        runId: stringField(data, 'run_id'),
        toolCallId: stringField(data, 'tool_call_id'),
    }
    switch (type) {
        case 'subagent_started': {
            if (typeof data.task_index !== 'number') {
                throw new Error('Sub-agent event is missing task_index')
            }
            return {
                ...base,
                type,
                taskIndex: data.task_index,
                title: stringField(data, 'title'),
                modelName: stringField(data, 'model_name'),
            }
        }
        case 'subagent_step': {
            const kind = data.kind
            if (kind !== 'tool_call' && kind !== 'tool_result') {
                throw new Error(`Unknown sub-agent step kind: ${String(kind)}`)
            }
            return {
                ...base,
                type,
                kind,
                toolUseId: stringField(data, 'tool_use_id'),
                toolName: typeof data.tool_name === 'string' ? data.tool_name : null,
                summary: stringField(data, 'summary'),
                isError: data.is_error === true,
            }
        }
        case 'subagent_waiting':
            return { ...base, type }
        case 'subagent_message':
            return { ...base, type, text: stringField(data, 'text') }
        case 'subagent_finished':
            return {
                ...base,
                type,
                status: parseSubagentStatus(data.status),
                error: typeof data.error === 'string' ? data.error : null,
            }
    }
}

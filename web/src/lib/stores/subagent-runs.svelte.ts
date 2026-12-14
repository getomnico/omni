import {
    parseSubagentEvent,
    type SubagentEventType,
    type SubagentRunView,
} from '$lib/types/subagent'
import { applySubagentEvent, mergeSubagentRuns, type LiveSubagent } from '$lib/utils/subagents'

// Sub-agents often finish close together, so one fetch covers several.
const REFRESH_DELAY_MS = 400

/** The sub-agents of one chat: stored runs plus the stream's live updates. */
export class SubagentRunsState {
    private chatId: string | null = null
    private requestCounter = 0
    private refreshTimer: ReturnType<typeof setTimeout> | null = null
    private stored = $state.raw<SubagentRunView[]>([])
    private live = $state.raw<Record<string, LiveSubagent>>({})

    runs = $derived(mergeSubagentRuns(this.stored, this.live))

    load(chatId: string) {
        if (chatId !== this.chatId) {
            this.chatId = chatId
            this.stored = []
            this.live = {}
        }
        void this.fetchRuns()
    }

    apply(type: SubagentEventType, data: string) {
        this.live = applySubagentEvent(this.live, parseSubagentEvent(type, data), new Date())
        // Steps and messages show from the stream itself. Only a change of
        // status brings stored data worth fetching, such as a report.
        if (type !== 'subagent_step' && type !== 'subagent_message') this.refresh()
    }

    refresh() {
        if (this.refreshTimer) return
        this.refreshTimer = setTimeout(() => {
            this.refreshTimer = null
            void this.fetchRuns()
        }, REFRESH_DELAY_MS)
    }

    private async fetchRuns() {
        const chatId = this.chatId
        if (!chatId) return
        const request = ++this.requestCounter
        try {
            const response = await fetch(`/api/chat/${chatId}/subagents`)
            if (!response.ok) throw new Error(`Request failed with status ${response.status}`)
            const body = (await response.json()) as { runs: SubagentRunView[] }
            if (request !== this.requestCounter || chatId !== this.chatId) return
            this.stored = body.runs
        } catch (err) {
            console.warn('Failed to load sub-agent runs', err)
        }
    }

    dispose() {
        if (this.refreshTimer) clearTimeout(this.refreshTimer)
        this.refreshTimer = null
    }
}

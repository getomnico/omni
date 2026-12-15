import { SourceType } from '$lib/types'

export interface HomeSuggestion {
    prompt: string
    sourceType: SourceType
}

const SUGGESTION_PROMPTS: Partial<Record<SourceType, string>> = {
    [SourceType.SLACK]: 'Summarise this week in Slack',
    [SourceType.JIRA]: 'What is open in the current sprint?',
    [SourceType.CONFLUENCE]: 'What changed in Confluence this week?',
    [SourceType.NOTION]: 'Find the latest planning notes',
    [SourceType.GITHUB]: 'What changed in our repositories this week?',
    [SourceType.GOOGLE_DRIVE]: 'Which documents changed in Drive this week?',
    [SourceType.GMAIL]: 'Summarise my unread email',
    [SourceType.LINEAR]: 'What is in progress in Linear?',
    [SourceType.HUBSPOT]: 'Which deals are closing this month?',
    [SourceType.SALESFORCE]: 'Which opportunities are closing this month?',
    [SourceType.ZENDESK]: 'Which tickets are still open?',
    [SourceType.CLICKUP]: 'What tasks are due this week?',
    [SourceType.MS_TEAMS]: 'Summarise this week in Teams',
    [SourceType.ONE_DRIVE]: 'Which documents changed in OneDrive this week?',
    [SourceType.SHARE_POINT]: 'What changed in SharePoint this week?',
    [SourceType.FIREFLIES]: 'What were the action items from recent meetings?',
}

const MAX_SUGGESTIONS = 4

/** One suggestion per connected source type, in the order the sources were connected. */
export function buildHomeSuggestions(connectedTypes: readonly string[]): HomeSuggestion[] {
    const suggestions: HomeSuggestion[] = []
    for (const type of new Set(connectedTypes)) {
        const sourceType = type as SourceType
        const prompt = SUGGESTION_PROMPTS[sourceType]
        if (prompt) suggestions.push({ prompt, sourceType })
        if (suggestions.length === MAX_SUGGESTIONS) break
    }
    return suggestions
}

export function greetingFor(hour: number): string {
    if (hour < 12) return 'Good morning'
    if (hour < 18) return 'Good afternoon'
    return 'Good evening'
}

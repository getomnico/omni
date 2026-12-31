// The `ask_user_question` tool: the model asks, the user picks options and/or types.
export const ASK_USER_TOOL_NAME = 'ask_user_question'

export type QuestionOption = {
    label: string
    description?: string
}

export type Question = {
    question: string
    options: QuestionOption[]
    allowMultiple: boolean
}

export type QuestionAnswer = {
    selected: string[]
    text?: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value)
}

// The AI service validates the call before it creates the approval, so a
// malformed input here means a bug upstream.
export function parseQuestion(input: unknown): Question | null {
    if (!isRecord(input) || typeof input.question !== 'string' || !Array.isArray(input.options)) {
        return null
    }
    const options: QuestionOption[] = []
    for (const option of input.options) {
        if (!isRecord(option) || typeof option.label !== 'string') return null
        options.push({
            label: option.label,
            description: typeof option.description === 'string' ? option.description : undefined,
        })
    }
    return {
        question: input.question,
        options,
        allowMultiple: input.allow_multiple === true,
    }
}

export function parseQuestionAnswer(value: unknown): QuestionAnswer | null {
    if (!isRecord(value) || !Array.isArray(value.selected)) return null
    if (!value.selected.every((item): item is string => typeof item === 'string')) return null
    const text = typeof value.text === 'string' && value.text.trim() ? value.text.trim() : undefined
    if (value.selected.length === 0 && !text) return null
    return { selected: value.selected, text }
}

export function parseQuestionAnswerJson(text: string): QuestionAnswer | null {
    try {
        return parseQuestionAnswer(JSON.parse(text))
    } catch {
        return null
    }
}

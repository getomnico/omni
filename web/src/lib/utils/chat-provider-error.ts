export interface ChatErrorInfo {
    kind?: string | null
    usageDenied?: { reason: string; scope?: string } | null
    provider?: string | null
    model?: string | null
    statusCode?: number | null
}

/** The usage-denial scope core uses when a provider's monthly token allowance is used up. */
export const TOKEN_ALLOWANCE_SCOPE = 'monthly_token_allowance'

export interface ChatErrorDisplay {
    title: string
    description: string | null
    details: string | null
}

const FAILED_PREFIX = 'Failed to generate response:'

function providerName(provider: string | null | undefined): string | null {
    if (!provider) return null
    const names: Record<string, string> = {
        openai: 'OpenAI',
        anthropic: 'Anthropic',
        gemini: 'Google Gemini',
        bedrock: 'AWS Bedrock',
        azure: 'Azure OpenAI',
    }
    return names[provider.toLowerCase()] ?? provider
}

function matches(message: string, ...needles: string[]): boolean {
    const lower = message.toLowerCase()
    return needles.some((needle) => lower.includes(needle))
}

/**
 * Turns a model-provider failure into a title and cause a person can act on.
 * The raw message is kept as `details`.
 */
export function describeChatError(
    message: string,
    info: ChatErrorInfo = {},
    opts: { isAdmin?: boolean } = {},
): ChatErrorDisplay {
    const details = message.startsWith(FAILED_PREFIX)
        ? message.slice(FAILED_PREFIX.length).trim()
        : message
    if (info.usageDenied?.scope === TOKEN_ALLOWANCE_SCOPE) {
        return {
            title: info.usageDenied.reason,
            description: opts.isAdmin
                ? 'Add your own API key in AI providers to keep chatting, or wait for the allowance to reset.'
                : 'Ask an admin to add an API key in AI providers, or wait for the allowance to reset.',
            details: null,
        }
    }
    if (info.usageDenied) {
        return { title: info.usageDenied.reason, description: null, details }
    }
    if (info.kind) {
        return {
            title: message,
            description: 'Continue to pick up where it stopped.',
            details: null,
        }
    }
    if (!message.startsWith(FAILED_PREFIX) && info.statusCode == null) {
        return { title: message, description: null, details: null }
    }
    const provider = providerName(info.provider)
    const account = provider ? `The ${provider} account` : 'The model provider account'
    const status = info.statusCode ?? null

    if (status === 402 || matches(message, 'credits', 'billing', 'quota exceeded')) {
        return {
            title: 'The model provider rejected the request',
            description: `${account} is out of credits. Add credits or pick another model.`,
            details,
        }
    }
    if (status === 401 || status === 403 || matches(message, 'invalid x-api-key', 'api key')) {
        return {
            title: 'The model provider rejected the request',
            description: `${account} did not accept the API key. Check the key in AI providers or pick another model.`,
            details,
        }
    }
    if (status === 429 || matches(message, 'rate limit', 'rate_limit', 'too many requests')) {
        return {
            title: 'The model provider is rate limiting requests',
            description: 'Wait a moment and retry, or pick another model.',
            details,
        }
    }
    if (status !== null && status >= 500) {
        return {
            title: 'The model provider had a problem',
            description: 'This is usually temporary. Retry in a moment.',
            details,
        }
    }
    return {
        title: 'Something went wrong while generating a response',
        description: provider
            ? `The request to ${provider} failed. Retry, or pick another model.`
            : null,
        details,
    }
}

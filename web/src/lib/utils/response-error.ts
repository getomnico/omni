/**
 * The error message from a failed fetch response. API routes answer `{ error }` and SvelteKit's
 * `error()` answers `{ message }`, but a proxy or crash can return HTML, so the body is checked
 * rather than trusted.
 */
export async function responseErrorMessage(response: Response, fallback: string): Promise<string> {
    let body: unknown
    try {
        body = await response.json()
    } catch {
        return fallback
    }
    if (typeof body !== 'object' || body === null) return fallback
    const { error, message } = body as { error?: unknown; message?: unknown }
    if (typeof error === 'string' && error.trim()) return error
    if (typeof message === 'string' && message.trim()) return message
    return fallback
}

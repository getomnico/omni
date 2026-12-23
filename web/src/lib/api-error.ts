/** The `error` text an Omni API route answered with, or the status when it gave none. */
export async function apiErrorMessage(response: Response): Promise<string> {
    const body: unknown = await response.json().catch(() => null)
    if (
        body !== null &&
        typeof body === 'object' &&
        'error' in body &&
        typeof body.error === 'string'
    ) {
        return body.error
    }
    return `The server answered ${response.status}.`
}

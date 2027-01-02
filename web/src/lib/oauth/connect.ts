import { toast } from 'svelte-sonner'

const POLL_INTERVAL_MS = 2000
const POLL_TIMEOUT_MS = 5 * 60 * 1000

export interface ConnectResult {
    ok: boolean
    sourceId: string | null
    approvalId: string | null
    message: string | null
    location: string | null
}

interface StartLink {
    url: string
    linkId: string
}

function parseStartLink(body: unknown): StartLink {
    const { url, link_id: linkId } = (body ?? {}) as Record<string, unknown>
    if (typeof url !== 'string' || typeof linkId !== 'string') {
        throw new Error('Unexpected response from /api/oauth/start-link')
    }
    return { url, linkId }
}

function parseStatus(body: unknown): ConnectResult | null {
    const value = (body ?? {}) as Record<string, unknown>
    if (value.status === 'pending') return null
    const optional = (v: unknown): string | null => (typeof v === 'string' ? v : null)
    if (value.status !== 'done' || typeof value.ok !== 'boolean') {
        throw new Error('Unexpected OAuth link status')
    }
    return {
        ok: value.ok,
        sourceId: optional(value.sourceId),
        approvalId: optional(value.approvalId),
        message: optional(value.message),
        location: optional(value.location),
    }
}

async function errorMessage(response: Response): Promise<string> {
    const body = (await response.json().catch(() => null)) as { message?: unknown } | null
    return typeof body?.message === 'string' ? body.message : 'Could not start the connection.'
}

async function waitForResult(linkId: string): Promise<ConnectResult | null> {
    const deadline = Date.now() + POLL_TIMEOUT_MS
    while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS))
        const response = await fetch(`/api/oauth/start-link/${encodeURIComponent(linkId)}`)
        if (!response.ok) return null
        const result = parseStatus(await response.json())
        if (result) return result
    }
    return null
}

/**
 * Opens a connector OAuth flow given its /api/oauth/start URL. In a browser this calls
 * `openInBrowser`, as before. Providers refuse consent screens in embedded windows, so in
 * the desktop app the flow runs in the system browser and this waits for it to finish,
 * resolving with the result (null if it gave up). A flow that would have ended on a
 * page of the app, such as connecting a new source, navigates there here too.
 */
export async function openConnectorOAuth(
    startUrl: string,
    openInBrowser: (url: string) => void,
): Promise<ConnectResult | null> {
    const bridge = window.omniDesktop
    if (!bridge) {
        openInBrowser(startUrl)
        return null
    }

    const params = Object.fromEntries(new URL(startUrl, window.location.origin).searchParams)
    const response = await fetch('/api/oauth/start-link', {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'application/json' },
        body: JSON.stringify(params),
    })
    if (!response.ok) {
        toast.error(await errorMessage(response))
        return null
    }
    const link = parseStartLink(await response.json())
    await bridge.openExternal(new URL(link.url, window.location.origin).toString())

    const toastId = toast.loading('Finish connecting in your browser…')
    const result = await waitForResult(link.linkId)
    toast.dismiss(toastId)

    if (!result) {
        toast.info('Stopped waiting for the browser. Try connecting again.')
    } else if (result.location) {
        window.location.assign(result.location)
    } else if (!result.ok) {
        toast.error(result.message ?? 'Connection failed.')
    } else {
        toast.success('Connected.')
        if (result.message) toast.info(result.message)
    }
    return result
}

/** Click handler for links to /api/oauth/start: leaves browsers alone. */
export function connectorOAuthLinkClick(event: MouseEvent, startUrl: string): void {
    if (!window.omniDesktop) return
    event.preventDefault()
    void openConnectorOAuth(startUrl, () => {})
}

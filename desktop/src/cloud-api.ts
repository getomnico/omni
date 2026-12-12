import { net } from 'electron';

/** The device was revoked, or its token is no longer valid. */
export class DeviceRevokedError extends Error {}

export interface DesktopSession {
    token: string;
    cookieName: string;
    expiresAt: Date;
}

/** What Omni Cloud says about a workspace. Asking also starts a wake if it's asleep. */
export type WorkspaceState =
    | { state: 'ready'; appUrl: string }
    | { state: 'waking' }
    | { state: 'unavailable' };

async function post(
    url: string,
    init: { token?: string; body?: unknown; method?: string } = {},
): Promise<Response> {
    const headers: Record<string, string> = { accept: 'application/json' };
    if (init.token) headers.authorization = `Bearer ${init.token}`;
    if (init.body !== undefined) headers['content-type'] = 'application/json';
    return net.fetch(url, {
        method: init.method ?? 'POST',
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        credentials: 'omit',
        cache: 'no-store',
    });
}

export async function exchangeCode(
    origin: string,
    code: string,
    verifier: string,
): Promise<{ deviceId: string; deviceToken: string }> {
    const res = await post(`${origin}/api/desktop/token`, {
        body: { code, code_verifier: verifier },
    });
    const body = (await res.json().catch(() => null)) as {
        device_id?: string;
        device_token?: string;
    } | null;
    if (!res.ok || !body?.device_id || !body.device_token)
        throw new Error(`Sign-in failed (${res.status}).`);
    return { deviceId: body.device_id, deviceToken: body.device_token };
}

export async function requestSession(origin: string, deviceToken: string): Promise<DesktopSession> {
    const res = await post(`${origin}/api/desktop/session`, { token: deviceToken });
    if (res.status === 401 || res.status === 403) throw new DeviceRevokedError();
    const body = (await res.json().catch(() => null)) as {
        session_token?: string;
        cookie_name?: string;
        expires_at?: string;
    } | null;
    if (!res.ok || !body?.session_token || !body.cookie_name || !body.expires_at) {
        throw new Error(`Couldn't open a session (${res.status}).`);
    }
    return {
        token: body.session_token,
        cookieName: body.cookie_name,
        expiresAt: new Date(body.expires_at),
    };
}

/** Revokes this device at the workspace. A device that's already revoked counts as done. */
export async function revokeDevice(origin: string, deviceToken: string): Promise<void> {
    const res = await post(`${origin}/api/desktop/device`, {
        token: deviceToken,
        method: 'DELETE',
    });
    if (!res.ok && res.status !== 401) throw new Error(`Couldn't sign out (${res.status}).`);
}

export async function workspaceState(cloudUrl: URL, slug: string): Promise<WorkspaceState> {
    const res = await net.fetch(
        new URL(`/wake/${encodeURIComponent(slug)}/status`, cloudUrl).toString(),
        {
            headers: { accept: 'application/json' },
            credentials: 'omit',
            cache: 'no-store',
        },
    );
    if (!res.ok) throw new Error(`Omni Cloud answered ${res.status}.`);
    const body = (await res.json()) as { state?: string; app_url?: string };
    if (body.state === 'ready' && body.app_url) return { state: 'ready', appUrl: body.app_url };
    if (body.state === 'waking') return { state: 'waking' };
    return { state: 'unavailable' };
}

/**
 * Whether a workspace is asleep, without waking it. Omni Cloud's /redirect page answers with a
 * redirect: to /wake/<slug> when the workspace is asleep or unavailable, to the workspace otherwise.
 * Anything else counts as asleep, so the caller never wakes it by mistake.
 */
export function workspaceAsleep(cloudUrl: URL, slug: string): Promise<boolean> {
    return new Promise((resolve) => {
        const request = net.request({
            url: new URL(`/redirect/${encodeURIComponent(slug)}`, cloudUrl).toString(),
            redirect: 'manual',
            credentials: 'omit',
            useSessionCookies: false,
            cache: 'no-store',
        });
        let settled = false;
        const finish = (asleep: boolean) => {
            if (settled) return;
            settled = true;
            request.abort();
            resolve(asleep);
        };
        request.on('redirect', (_status, _method, redirectUrl) => {
            const target = new URL(redirectUrl, cloudUrl);
            finish(target.origin === cloudUrl.origin);
        });
        request.on('response', () => finish(true));
        request.on('error', () => finish(true));
        request.end();
    });
}

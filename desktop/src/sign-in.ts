import { createHash, randomBytes } from 'node:crypto';

/** What the browser sign-in returned, once the state matched. */
export type SignInResult =
    | { ok: true; code: string; workspace: CloudWorkspace }
    | { ok: false; error: string };

export interface CloudWorkspace {
    origin: string;
    slug: string;
}

export interface Pkce {
    verifier: string;
    challenge: string;
}

const SLUG_PATTERN = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;

export function createPkce(): Pkce {
    const verifier = randomBytes(32).toString('base64url');
    return { verifier, challenge: createHash('sha256').update(verifier).digest('base64url') };
}

export function createState(): string {
    return randomBytes(24).toString('base64url');
}

export function desktopPlatform(platform: NodeJS.Platform = process.platform): string {
    if (platform === 'darwin') return 'macos';
    if (platform === 'win32') return 'windows';
    return 'linux';
}

export function authorizeUrl(
    cloudUrl: URL,
    params: {
        redirectUri: string;
        challenge: string;
        state: string;
        deviceName: string;
        platform: string;
    },
): string {
    const url = new URL('/desktop', cloudUrl);
    url.searchParams.set('redirect_uri', params.redirectUri);
    url.searchParams.set('code_challenge', params.challenge);
    url.searchParams.set('code_challenge_method', 'S256');
    url.searchParams.set('state', params.state);
    url.searchParams.set('device_name', params.deviceName.slice(0, 100));
    url.searchParams.set('platform', params.platform);
    return url.toString();
}

/**
 * The workspace that answered, from the redirect's iss. It must be exactly https://<slug>.<base
 * domain>. With the base domain localhost, for development, http and a port are allowed too.
 */
export function parseIssuer(iss: string | null, baseDomain: string): CloudWorkspace | null {
    if (!iss) return null;
    let url: URL;
    try {
        url = new URL(iss);
    } catch {
        return null;
    }
    if (url.origin !== iss.replace(/\/$/, '')) return null;
    const dev = baseDomain === 'localhost';
    if (url.protocol !== 'https:' && !(dev && url.protocol === 'http:')) return null;
    if (url.port !== '' && !dev) return null;
    const suffix = `.${baseDomain}`;
    if (!url.hostname.endsWith(suffix)) return null;
    const slug = url.hostname.slice(0, -suffix.length);
    if (!SLUG_PATTERN.test(slug)) return null;
    return { origin: url.origin, slug };
}

/** Reads the redirect back to the app. Returns null when the state doesn't match, so the caller keeps waiting. */
export function readCallback(
    params: URLSearchParams,
    expectedState: string,
    baseDomain: string,
): SignInResult | null {
    if (params.get('state') !== expectedState) return null;
    const error = params.get('error');
    if (error === 'access_denied') return { ok: false, error: 'Sign-in was cancelled.' };
    if (error) return { ok: false, error: 'Sign-in failed. Try again.' };
    const code = params.get('code');
    const workspace = parseIssuer(params.get('iss'), baseDomain);
    if (!code) return { ok: false, error: 'Sign-in failed. Try again.' };
    if (!workspace)
        return { ok: false, error: "Omni couldn't tell which workspace answered. Try again." };
    return { ok: true, code, workspace };
}

/**
 * Where Omni Cloud is. Workspaces live at https://<slug>.<base domain>. Both can be changed for
 * development: OMNI_CLOUD_URL for the Cloud web app, OMNI_CLOUD_BASE_DOMAIN for the workspaces.
 */
const DEFAULT_CLOUD_URL = 'https://app.cloud.getomni.co';
const DEFAULT_BASE_DOMAIN = 'cloud.getomni.co';

export interface CloudConfig {
    url: URL;
    baseDomain: string;
}

export function cloudConfig(env: NodeJS.ProcessEnv = process.env): CloudConfig {
    const url = new URL(env.OMNI_CLOUD_URL || DEFAULT_CLOUD_URL);
    const local = url.hostname === 'localhost' || url.hostname === '127.0.0.1';
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && local)) {
        throw new Error(`OMNI_CLOUD_URL must use https: ${url}`);
    }
    return { url, baseDomain: (env.OMNI_CLOUD_BASE_DOMAIN || DEFAULT_BASE_DOMAIN).toLowerCase() };
}

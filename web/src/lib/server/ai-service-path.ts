/**
 * Encodes a path taken from a request so it can be appended to an AI service
 * URL. Returns null for paths that could leave the intended prefix: `fetch`
 * resolves `.` and `..` segments, even when they arrive percent-encoded.
 */
export function encodeUpstreamPath(path: string): string | null {
    const segments = path.split('/')
    if (segments.some((s) => s === '' || s === '.' || s === '..' || s.includes('\\'))) return null
    return segments.map(encodeURIComponent).join('/')
}

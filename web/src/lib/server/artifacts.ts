export const GENERATED_HTML_ARTIFACT_CSP = [
    "default-src 'none'",
    "base-uri 'none'",
    "script-src 'unsafe-inline'",
    "style-src 'unsafe-inline'",
    "img-src 'none' data: blob:",
    "font-src 'none'",
    "connect-src 'none'",
    "media-src 'none'",
    "object-src 'none'",
    "form-action 'none'",
    "frame-ancestors 'self'",
    "navigate-to 'none'",
    'sandbox allow-scripts allow-downloads',
].join('; ')

// SVG, XHTML and other XML can run scripts when opened in a tab of their own, and new types keep
// appearing, so every type gets a policy unless it is known not to need one.
export const ARTIFACT_CSP = [
    "default-src 'none'",
    "base-uri 'none'",
    "style-src 'unsafe-inline'",
    'img-src data: blob:',
    'font-src data:',
    "form-action 'none'",
    "frame-ancestors 'self'",
    'sandbox allow-downloads',
].join('; ')

function artifactCsp(contentType: string): string | null {
    const mime = contentType.split(';', 1)[0].trim().toLowerCase()
    if (mime === 'text/html') return GENERATED_HTML_ARTIFACT_CSP
    // Browsers don't open their PDF viewer in a sandbox, and it can't reach the app.
    if (mime === 'application/pdf') return null
    return ARTIFACT_CSP
}

export function artifactResponseHeaders(
    contentType: string,
    cacheControl: string,
): Record<string, string> {
    const headers: Record<string, string> = {
        'Content-Type': contentType,
        'Cache-Control': cacheControl,
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
        // Artifact previews use opaque iframe origins and do not need CORS
        // access. This header also preserves the existing download behavior.
        'Access-Control-Allow-Origin': '*',
    }
    const csp = artifactCsp(contentType)
    if (csp) headers['Content-Security-Policy'] = csp
    return headers
}

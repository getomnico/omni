import { describe, expect, it } from 'vitest'
import { ARTIFACT_CSP, artifactResponseHeaders, GENERATED_HTML_ARTIFACT_CSP } from './artifacts'

describe('artifact response security', () => {
    it('sandboxes generated HTML without runtime network or form access', () => {
        const headers = artifactResponseHeaders('text/html; charset=utf-8', 'private, max-age=1')
        const csp = headers['Content-Security-Policy']

        expect(csp).toBe(GENERATED_HTML_ARTIFACT_CSP)
        expect(csp).toContain("connect-src 'none'")
        expect(csp).toContain("form-action 'none'")
        expect(csp).toContain("font-src 'none'")
        expect(csp).toContain("frame-ancestors 'self'")
        expect(csp).toContain('sandbox allow-scripts allow-downloads')
        expect(headers['X-Content-Type-Options']).toBe('nosniff')
    })

    it.each([
        'image/svg+xml',
        'IMAGE/SVG+XML; charset=utf-8',
        'application/xhtml+xml',
        'application/xml',
        'text/xml',
        'application/mathml+xml',
        'image/png',
        'application/octet-stream',
    ])('sandboxes %s without scripts', (contentType) => {
        const csp = artifactResponseHeaders(contentType, 'private')['Content-Security-Policy']
        expect(csp).toBe(ARTIFACT_CSP)
        expect(csp).toContain('sandbox')
        expect(csp).not.toContain('allow-scripts')
        expect(csp).not.toContain('allow-same-origin')
        expect(csp).not.toContain('script-src')
    })

    it('leaves PDFs to the browser viewer', () => {
        const headers = artifactResponseHeaders('application/pdf', 'private, max-age=1')
        expect(headers['Content-Security-Policy']).toBeUndefined()
    })
})

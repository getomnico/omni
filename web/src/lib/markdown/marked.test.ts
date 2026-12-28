import { describe, expect, it } from 'vitest'
import { createMarkdownParser, safeHref } from './marked'

const RAW_HTML = [
    '<details>\n<summary>Rollout steps</summary>\n\n1. Tag the release\n\n</details>',
    '<img src="https://example.com/logo.png" width="64" alt="Logo">',
    '<a href="https://example.com">Example</a>',
].join('\n\n')

describe('createMarkdownParser', () => {
    it('shows raw HTML as text by default', () => {
        const html = createMarkdownParser().parse(RAW_HTML, { async: false })

        expect(html).not.toContain('<details>')
        expect(html).not.toContain('<img')
        expect(html).not.toContain('<a href="https://example.com">')
        expect(html).toContain('&lt;summary&gt;Rollout steps&lt;/summary&gt;')
    })

    it('keeps raw HTML for the sandboxed artifact viewer', () => {
        const html = createMarkdownParser({ keepRawHtml: true }).parse(RAW_HTML, { async: false })

        expect(html).toContain('<details>\n<summary>Rollout steps</summary>')
        expect(html).toContain('<img src="https://example.com/logo.png" width="64" alt="Logo">')
        expect(html).toContain('<a href="https://example.com">Example</a>')
    })

    it('drops links that run code', () => {
        const parser = createMarkdownParser()
        for (const url of ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,x']) {
            expect(parser.parseInline(`[Click](${url})`, { async: false })).toBe('Click')
        }
        expect(parser.parseInline('[Docs](https://example.com)', { async: false })).toContain(
            'href="https://example.com"',
        )
    })
})

describe('safeHref', () => {
    it('keeps web links and drops links that run code', () => {
        expect(safeHref('https://example.com/a b')).toBe('https://example.com/a b')
        expect(safeHref('java\tscript:alert(1)')).toBeUndefined()
        expect(safeHref('data:text/html,x')).toBeUndefined()
        expect(safeHref(null)).toBeUndefined()
    })
})

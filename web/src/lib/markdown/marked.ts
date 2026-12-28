import { Marked, Renderer, type RendererObject } from 'marked'

export const MARKDOWN_LINK_TARGET = '_blank'
export const MARKDOWN_LINK_REL = 'noopener noreferrer'
// A table sits in a scroll box, so a wide one scrolls on its own and a narrow
// one still fills the width: a table element itself cannot scroll.
export const MARKDOWN_TABLE_SCROLL_CLASS = 'omni-table-scroll'

const HTML_ATTRIBUTE_CHARACTERS = /[&<>"']/g
const HTML_ATTRIBUTE_ENTITIES: Record<string, string> = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
}

function escapeHtmlAttribute(value: string): string {
    return value.replace(HTML_ATTRIBUTE_CHARACTERS, (character) => {
        const entity = HTML_ATTRIBUTE_ENTITIES[character]
        if (!entity) throw new Error(`Unsupported HTML attribute character: ${character}`)
        return entity
    })
}

const SAFE_URL_PROTOCOLS = new Set(['http', 'https', 'mailto', 'tel'])
// Browsers drop control characters and spaces before they read a URL's scheme,
// so "java\tscript:" is still JavaScript.
function withoutUrlIgnoredCharacters(value: string): string {
    return Array.from(value)
        .filter((character) => {
            const code = character.charCodeAt(0)
            return code > 0x20 && code !== 0x7f
        })
        .join('')
}

/**
 * Encodes a Markdown link or image target for an attribute, or returns null
 * when it must not become one: markdown here is model output, often quoting
 * documents and web pages, so a `javascript:` link is an attack, not a link.
 */
export function encodeMarkdownUrl(value: string): string | null {
    const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(withoutUrlIgnoredCharacters(value))
    if (scheme && !SAFE_URL_PROTOCOLS.has(scheme[1].toLowerCase())) return null
    try {
        return encodeURI(value).replace(/%25/g, '%')
    } catch {
        return null
    }
}

/** The address of an indexed document if it is safe to link to. A connector or the document's author may have set it. */
export function safeHref(url: string | null | undefined): string | undefined {
    return url && encodeMarkdownUrl(url) !== null ? url : undefined
}

// Formatting tags without attributes cannot run anything, and models use them
// (a <br> inside a table cell, <sup> for footnotes); every other tag is shown as text.
const ALLOWED_RAW_TAGS = new Set([
    'b',
    'br',
    'code',
    'del',
    'em',
    'i',
    'ins',
    'kbd',
    'mark',
    's',
    'small',
    'span',
    'strong',
    'sub',
    'sup',
    'u',
])
const ESCAPED_PLAIN_TAG = /&lt;(\/?)([a-z][a-z0-9]*)\s*(\/?)&gt;/gi
// The placeholder preprocessCitationPlaceholders writes for an inline citation.
const ESCAPED_CITATION_PLACEHOLDER =
    /&lt;span class=&quot;omni-reflink&quot; data-citation-idx=&quot;(\d+)&quot;&gt;/g

/**
 * Raw HTML in markdown, made inert: it is escaped, then only attribute-free
 * formatting tags and Omni's own citation placeholders are restored.
 */
export function sanitizeRawHtml(html: string): string {
    return escapeHtmlAttribute(html)
        .replace(ESCAPED_PLAIN_TAG, (escaped, closing: string, tag: string, selfClosing: string) =>
            ALLOWED_RAW_TAGS.has(tag.toLowerCase()) ? `<${closing}${tag}${selfClosing}>` : escaped,
        )
        .replace(
            ESCAPED_CITATION_PLACEHOLDER,
            (_, index: string) => `<span class="omni-reflink" data-citation-idx="${index}">`,
        )
}

function createRenderer(keepRawHtml: boolean): RendererObject {
    return {
        html({ text }): string {
            return keepRawHtml ? text : sanitizeRawHtml(text)
        },
        table(token): string {
            const table = Renderer.prototype.table.call(this, token)
            return `<div class="${MARKDOWN_TABLE_SCROLL_CLASS}">${table}</div>`
        },
        link({ href, title, tokens }): string {
            const text = this.parser.parseInline(tokens)
            const encodedHref = encodeMarkdownUrl(href)
            if (encodedHref === null) return text

            const titleAttribute = title ? ` title="${escapeHtmlAttribute(title)}"` : ''
            return `<a href="${escapeHtmlAttribute(encodedHref)}" target="${MARKDOWN_LINK_TARGET}" rel="${MARKDOWN_LINK_REL}"${titleAttribute}>${text}</a>`
        },
        image({ href, title, text, tokens }): string {
            const alt = tokens ? this.parser.parseInline(tokens, this.parser.textRenderer) : text
            const encodedHref = encodeMarkdownUrl(href)
            if (encodedHref === null) return escapeHtmlAttribute(alt)

            const titleAttribute = title ? ` title="${escapeHtmlAttribute(title)}"` : ''
            return `<img src="${escapeHtmlAttribute(encodedHref)}" alt="${escapeHtmlAttribute(alt)}"${titleAttribute}>`
        },
    }
}

type MarkdownParserOptions = {
    /**
     * Passes raw HTML through. Only for output shown in a sandboxed iframe
     * without scripts, like the Markdown artifact viewer, where it cannot run.
     */
    keepRawHtml?: boolean
}

/** A Markdown parser for untrusted text: see sanitizeRawHtml and encodeMarkdownUrl. */
export function createMarkdownParser({ keepRawHtml = false }: MarkdownParserOptions = {}): Marked {
    return new Marked({ renderer: createRenderer(keepRawHtml) })
}

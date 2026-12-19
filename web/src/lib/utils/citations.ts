import type { TextCitationParam } from '@anthropic-ai/sdk/resources'
import { SourceType } from '$lib/types'
import {
    inferSourceFromUrl,
    getIconFromSearchResult,
    getSourceDisplayName,
    getSourceIconPath,
    parseUrlMetadata,
} from '$lib/utils/icons'
import type { CitedDocument } from '$lib/utils/citation-documents'

export type NormalizedCitation = {
    citationId: string
    /** Distinct per cited document, for listing each source once. */
    sourceId: string
    /** The indexed document the citation resolved to, when the chat history tells. */
    documentId: string | null
    title: string
    citedText: string
    href: string | null
    /** Raw source string (URL or IMAP label) the icon and email location are read from. */
    iconHint: string | null
    iconSrc: string | null
    isImap: boolean
    sourceName: string
    locationLabel: string | null
    /** ISO-8601 time the cited document last changed, when known. */
    date: string | null
}

function exhaustiveCheck(citation: never): never {
    throw new Error(`Unknown citation type: ${(citation as { type: string }).type ?? 'undefined'}`)
}

// ---------------------------------------------------------------------------
// Per-citation identity (presentation-exact, includes title + cited_text)
// ---------------------------------------------------------------------------

export function citationIdFromCitation(citation: TextCitationParam): string {
    switch (citation.type) {
        case 'search_result_location':
            return JSON.stringify([
                citation.type,
                citation.source,
                citation.search_result_index,
                citation.start_block_index,
                citation.end_block_index,
                citation.title,
                citation.cited_text,
            ])
        case 'web_search_result_location':
            return JSON.stringify([
                citation.type,
                citation.url,
                citation.encrypted_index,
                citation.title,
                citation.cited_text,
            ])
        case 'char_location':
            return JSON.stringify([
                citation.type,
                citation.document_index,
                citation.document_title,
                citation.start_char_index,
                citation.end_char_index,
                citation.cited_text,
            ])
        case 'page_location':
            return JSON.stringify([
                citation.type,
                citation.document_index,
                citation.document_title,
                citation.start_page_number,
                citation.end_page_number,
                citation.cited_text,
            ])
        case 'content_block_location':
            return JSON.stringify([
                citation.type,
                citation.document_index,
                citation.document_title,
                citation.start_block_index,
                citation.end_block_index,
                citation.cited_text,
            ])
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Source identity (drawer deduplication)
// ---------------------------------------------------------------------------

export function sourceIdentityFromCitation(citation: TextCitationParam): string {
    switch (citation.type) {
        case 'search_result_location':
            return JSON.stringify(['source', citation.source])
        case 'web_search_result_location':
            return JSON.stringify(['source', citation.url])
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return JSON.stringify(['document', citation.document_index])
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Source display name
// ---------------------------------------------------------------------------

function sourceNameFromUrl(url: string): string | null {
    const metadataSourceType = parseUrlMetadata(url).sourceType
    if (metadataSourceType) {
        const metadataName = getSourceDisplayName(metadataSourceType as SourceType)
        if (metadataName) return metadataName
    }

    const inferredSourceType = inferSourceFromUrl(url)
    return inferredSourceType ? (getSourceDisplayName(inferredSourceType) ?? null) : null
}

function sourceDisplayName(citation: TextCitationParam): string {
    switch (citation.type) {
        case 'search_result_location': {
            const source = citation.source
            if (source.startsWith('imap:')) {
                return getSourceDisplayName(SourceType.IMAP) ?? 'IMAP'
            }
            if (source.startsWith('http://') || source.startsWith('https://')) {
                return sourceNameFromUrl(source) ?? 'Web'
            }
            return 'Files'
        }
        case 'web_search_result_location':
            return sourceNameFromUrl(citation.url) ?? 'Web'
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return 'Files'
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Fallback title
// ---------------------------------------------------------------------------

function fallbackTitle(citation: TextCitationParam): string {
    switch (citation.type) {
        case 'search_result_location':
            return citation.title ?? citation.source
        case 'web_search_result_location':
            return citation.title ?? citation.url
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return citation.document_title ?? `Document ${citation.document_index + 1}`
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Location label
// ---------------------------------------------------------------------------

function locationLabel(citation: TextCitationParam): string | null {
    switch (citation.type) {
        case 'search_result_location':
            return null
        case 'web_search_result_location':
            return null
        case 'char_location':
            return 'Document excerpt'
        case 'page_location':
            if (citation.start_page_number === citation.end_page_number) {
                return `Page ${citation.start_page_number}`
            }
            return `Pages ${citation.start_page_number}–${citation.end_page_number}`
        case 'content_block_location':
            return 'Document excerpt'
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Icon hint
// ---------------------------------------------------------------------------

function iconHintFromCitation(citation: TextCitationParam): string | null {
    switch (citation.type) {
        case 'search_result_location':
            return citation.source ?? null
        case 'web_search_result_location':
            return citation.url ?? null
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return null
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Navigable href
// ---------------------------------------------------------------------------

function navigableHref(citation: TextCitationParam): string | null {
    switch (citation.type) {
        case 'search_result_location':
            if (citation.source.startsWith('http://') || citation.source.startsWith('https://')) {
                return citation.source
            }
            return null
        case 'web_search_result_location':
            if (citation.url.startsWith('http://') || citation.url.startsWith('https://')) {
                return citation.url
            }
            return null
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return null
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// IMAP check
// ---------------------------------------------------------------------------

function isImapFromCitation(citation: TextCitationParam): boolean {
    switch (citation.type) {
        case 'search_result_location':
            return citation.source?.startsWith('imap:') === true
        case 'web_search_result_location':
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            return false
    }
    return exhaustiveCheck(citation)
}

// ---------------------------------------------------------------------------
// Public normalizer
// ---------------------------------------------------------------------------

function navigableDocumentUrl(document: CitedDocument | null): string | null {
    const url = document?.url
    if (url && (url.startsWith('http://') || url.startsWith('https://'))) return url
    return null
}

function iconSrcFor(iconHint: string | null, sourceType: string | null): string | null {
    const fromHint = iconHint ? getIconFromSearchResult(iconHint) : null
    if (fromHint) return fromHint
    return sourceType ? getSourceIconPath(sourceType) : null
}

/**
 * Normalizes a citation for display. `document` is what the chat history says
 * about the cited document; it supplies the link, app and date that citations of
 * fully read documents do not carry themselves.
 */
export function normalizeCitation(
    citation: TextCitationParam,
    document: CitedDocument | null = null,
): NormalizedCitation {
    const sourceType = document?.sourceType ?? null
    const sourceTypeName = sourceType ? getSourceDisplayName(sourceType as SourceType) : undefined
    const iconHint = iconHintFromCitation(citation) ?? document?.source ?? document?.url ?? null
    const isImap =
        isImapFromCitation(citation) ||
        sourceType === SourceType.IMAP ||
        iconHint?.startsWith('imap:') === true
    return {
        citationId: citationIdFromCitation(citation),
        sourceId: document?.documentId
            ? JSON.stringify(['indexed_document', document.documentId])
            : sourceIdentityFromCitation(citation),
        documentId: document?.documentId ?? null,
        title: fallbackTitle(citation),
        citedText: citation.cited_text,
        sourceName: sourceTypeName ?? sourceDisplayName(citation),
        href: navigableHref(citation) ?? navigableDocumentUrl(document),
        iconHint,
        iconSrc: iconSrcFor(iconHint, sourceType),
        isImap,
        locationLabel: locationLabel(citation),
        date: document?.date ?? null,
    }
}

/**
 * An email has no original to link to unless a webmail URL template is set, and
 * the chat is the only place it can be read, so it opens in the stored-content dialog.
 */
export function opensStoredPreview(citation: NormalizedCitation): boolean {
    return citation.href === null && citation.isImap
}

import type {
    ContentBlockParam,
    DocumentBlockParam,
    MessageParam,
    SearchResultBlockParam,
    TextCitationParam,
    ToolResultBlockParam,
} from '@anthropic-ai/sdk/resources/messages'
import type { OmniMentionBlock } from '$lib/types/message'

const READ_DOCUMENT_TOOL_NAME = 'read_document'
const REF_PREFIX = '_ref:'
const REF_MARKER_PATTERN = /^\[_ref:([^\]\s]+)\]$/

/** Search results carry Omni's internal fields next to the SDK fields. */
export type OmniSearchResultBlockParam = SearchResultBlockParam & {
    document_id?: string
    source_type?: string | null
    /** ISO-8601 time the document's content last changed. */
    date?: string
    /** The indexed document's content type, e.g. `email_thread`. */
    content_type?: string
}

/** Documents returned by read_document carry the indexed document's link and metadata. */
export type OmniDocumentBlockParam = DocumentBlockParam & {
    document_id?: string
    url?: string
    source_type?: string
    date?: string
    content_type?: string
}

/** The indexed document a citation points to, as far as the chat history tells. */
export type CitedDocument = {
    documentId: string | null
    /** Link to the original in its app. */
    url: string | null
    /** The search result's source: a URL or a connector label such as an IMAP location. */
    source: string | null
    sourceType: string | null
    date: string | null
    /** The indexed document's content type, e.g. `email_thread`; unknown in older chats. */
    contentType: string | null
}

/**
 * Maps citation identities to the documents they cite. A `null` value marks an
 * identity that matched more than one document, so it cannot be resolved safely.
 */
export type CitationDocumentIndex = ReadonlyMap<string, CitedDocument | null>

type ToolResultContentItem = Exclude<ToolResultBlockParam['content'], string | undefined>[number]

function searchResultKey(source: string, title: string | null): string {
    return JSON.stringify(['search_result', source, title])
}

function documentKey(title: string): string {
    return JSON.stringify(['document', title])
}

function addEntry(index: Map<string, CitedDocument | null>, key: string, document: CitedDocument) {
    if (!index.has(key)) {
        index.set(key, document)
        return
    }
    const existing = index.get(key)
    if (existing && existing.documentId !== document.documentId) {
        index.set(key, null)
    }
}

function isHttpUrl(value: string): boolean {
    return value.startsWith('http://') || value.startsWith('https://')
}

function stripRefPrefix(documentId: string): string {
    return documentId.startsWith(REF_PREFIX) ? documentId.slice(REF_PREFIX.length) : documentId
}

function readDocumentIdFromInput(input: unknown): string | null {
    if (typeof input !== 'object' || input === null || !('id' in input)) return null
    const id = input.id
    if (typeof id !== 'string') return null
    const documentId = stripRefPrefix(id.trim())
    return documentId.length > 0 ? documentId : null
}

function searchResultDocumentId(block: OmniSearchResultBlockParam): string | null {
    if (typeof block.document_id === 'string' && block.document_id.length > 0) {
        return block.document_id
    }
    // Results persisted before document_id existed only carry the ID in the
    // [_ref:ULID] marker the AI service adds for the read_document tool.
    for (const item of block.content) {
        if (item.type !== 'text') continue
        const match = REF_MARKER_PATTERN.exec(item.text)
        if (match) return match[1]
    }
    return null
}

function searchResultDocument(block: OmniSearchResultBlockParam): CitedDocument {
    return {
        documentId: searchResultDocumentId(block),
        url: isHttpUrl(block.source) ? block.source : null,
        source: block.source,
        sourceType: block.source_type ?? null,
        date: block.date ?? null,
        contentType: block.content_type ?? null,
    }
}

function isSearchResultBlock(item: ToolResultContentItem): item is OmniSearchResultBlockParam {
    return item.type === 'search_result'
}

function isDocumentBlock(item: ToolResultContentItem): item is OmniDocumentBlockParam {
    return item.type === 'document'
}

// Mentions are stored unexpanded; the AI service expands each into a document
// block titled after the mentioned document before calling the model.
function asMentionBlock(block: ContentBlockParam): OmniMentionBlock | null {
    if (block.type !== 'document') return null
    const source: unknown = block.source
    if (typeof source !== 'object' || source === null) return null
    if (!('type' in source) || source.type !== 'omni_mention') return null
    if (!('document_id' in source) || typeof source.document_id !== 'string') return null
    if (!('title' in source) || typeof source.title !== 'string') return null
    const contentType =
        'content_type' in source && typeof source.content_type === 'string'
            ? { content_type: source.content_type }
            : {}
    return {
        type: 'document',
        source: {
            type: 'omni_mention',
            document_id: source.document_id,
            title: source.title,
            ...contentType,
        },
    }
}

function contentBlocks(message: MessageParam): ContentBlockParam[] {
    return typeof message.content === 'string' ? [] : message.content
}

function toolResultItems(block: ContentBlockParam): ToolResultContentItem[] {
    if (block.type !== 'tool_result' || !Array.isArray(block.content)) return []
    return block.content
}

/**
 * Builds the citation-to-document index from the raw messages of a chat path.
 *
 * Citations only carry presentation fields (title/source), so they are matched
 * against the blocks that produced them: search results by source + title,
 * read_document results and mentioned documents by document title. Documents
 * read or mentioned without their own link metadata (results persisted before
 * read_document returned it, and mentions) borrow it from a search result for
 * the same document.
 */
export function buildCitationDocumentIndex(messages: MessageParam[]): CitationDocumentIndex {
    const readDocumentIdsByToolUseId = new Map<string, string>()
    const searchResultsByDocumentId = new Map<string, CitedDocument>()
    for (const message of messages) {
        for (const block of contentBlocks(message)) {
            if (block.type === 'tool_use' && block.name === READ_DOCUMENT_TOOL_NAME) {
                const documentId = readDocumentIdFromInput(block.input)
                if (documentId) readDocumentIdsByToolUseId.set(block.id, documentId)
            }
            for (const item of toolResultItems(block)) {
                if (!isSearchResultBlock(item)) continue
                const document = searchResultDocument(item)
                if (document.documentId && !searchResultsByDocumentId.has(document.documentId)) {
                    searchResultsByDocumentId.set(document.documentId, document)
                }
            }
        }
    }

    function knownDocument(documentId: string): CitedDocument {
        return (
            searchResultsByDocumentId.get(documentId) ?? {
                documentId,
                url: null,
                source: null,
                sourceType: null,
                date: null,
                contentType: null,
            }
        )
    }

    const index = new Map<string, CitedDocument | null>()
    for (const message of messages) {
        for (const block of contentBlocks(message)) {
            const mention = asMentionBlock(block)
            if (mention) {
                const known = knownDocument(mention.source.document_id)
                addEntry(index, documentKey(mention.source.title), {
                    ...known,
                    contentType: known.contentType ?? mention.source.content_type ?? null,
                })
                continue
            }
            if (block.type !== 'tool_result') continue
            const readDocumentId = readDocumentIdsByToolUseId.get(block.tool_use_id) ?? null

            for (const item of toolResultItems(block)) {
                if (isSearchResultBlock(item)) {
                    addEntry(
                        index,
                        searchResultKey(item.source, item.title),
                        searchResultDocument(item),
                    )
                } else if (isDocumentBlock(item) && readDocumentId && item.title) {
                    const documentId = item.document_id ?? readDocumentId
                    const known = knownDocument(documentId)
                    addEntry(index, documentKey(item.title), {
                        documentId,
                        url: item.url ?? known.url,
                        source: known.source ?? item.url ?? null,
                        sourceType: item.source_type ?? known.sourceType,
                        date: item.date ?? known.date,
                        contentType: item.content_type ?? known.contentType,
                    })
                }
            }
        }
    }
    return index
}

export function resolveCitationDocument(
    index: CitationDocumentIndex,
    citation: TextCitationParam,
): CitedDocument | null {
    switch (citation.type) {
        case 'search_result_location':
            return index.get(searchResultKey(citation.source, citation.title)) ?? null
        case 'char_location':
        case 'page_location':
        case 'content_block_location':
            if (!citation.document_title) return null
            return index.get(documentKey(citation.document_title)) ?? null
        case 'web_search_result_location':
            return null
    }
}

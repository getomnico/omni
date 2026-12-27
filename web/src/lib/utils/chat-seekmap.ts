import { marked, type Token, type Tokens } from 'marked'
import type { ProcessedMessage, TextMessageContent } from '$lib/types/message'
import { parseWidgetResponse } from '$lib/widgets/response'

// One tick of the seekmap: a user message and everything answered to it.
export type SeekmapTurn = {
    key: string
    question: ProcessedMessage
    replies: ProcessedMessage[]
}

// The preview shows a few lines, and lexing whole answers is wasted work.
const PREVIEW_SOURCE_CHARS = 600

export function buildSeekmapTurns(messages: ProcessedMessage[]): SeekmapTurn[] {
    const turns: SeekmapTurn[] = []
    for (const message of messages) {
        if (message.role === 'user') {
            turns.push({ key: message.renderKey, question: message, replies: [] })
        } else {
            turns.at(-1)?.replies.push(message)
        }
    }
    return turns
}

function textBlocks(message: ProcessedMessage): TextMessageContent[] {
    return message.content.filter((block): block is TextMessageContent => block.type === 'text')
}

// Unchanged rows keep their object while a reply streams, so each is read once.
const questionPreviews = new WeakMap<ProcessedMessage, string>()

export function questionPreview(turn: SeekmapTurn): string {
    let preview = questionPreviews.get(turn.question)
    if (preview === undefined) {
        preview = readQuestion(turn.question)
        questionPreviews.set(turn.question, preview)
    }
    return preview
}

function readQuestion(question: ProcessedMessage): string {
    const block = textBlocks(question).at(0)
    if (!block) return 'Attachment'
    if (parseWidgetResponse(block.text)) return 'Form response'
    return block.text.slice(0, PREVIEW_SOURCE_CHARS).replace(/\s+/g, ' ').trim()
}

export function replyPreview(turn: SeekmapTurn, clean: (text: string) => string): string | null {
    let source = ''
    for (const block of turn.replies.flatMap(textBlocks)) {
        source += `${clean(block.text)}\n\n`
        if (source.length >= PREVIEW_SOURCE_CHARS) break
    }
    const text = marked
        .lexer(source.slice(0, PREVIEW_SOURCE_CHARS))
        .map((token) => plainText([token]))
        .join(' ')
        .replace(/\s+/g, ' ')
        .trim()
    return text.length > 0 ? text : null
}

function plainText(tokens: Token[]): string {
    return tokens
        .map((token) => {
            if (token.type === 'list') return plainText(token.items)
            if (token.type === 'table') {
                const table = token as Tokens.Table
                return [table.header, ...table.rows]
                    .map((row) => row.map((cell) => plainText(cell.tokens)).join(' '))
                    .join(' ')
            }
            if (token.type === 'html') return ''
            if ('tokens' in token && token.tokens) {
                const separator = token.type === 'list_item' ? ' ' : ''
                return `${plainText(token.tokens)}${separator}`
            }
            return 'text' in token ? token.text : ' '
        })
        .join(tokens.some((token) => token.type === 'paragraph') ? ' ' : '')
}

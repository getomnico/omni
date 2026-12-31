const MAX_TITLE_LENGTH = 60
const EMPTY_CHAT_TITLE = 'New chat'

/** The title to show for a chat: its own, else the first message, else "New chat". */
export function chatDisplayTitle(title: string | null, firstUserText: string | null): string {
    const own = title?.trim()
    if (own) return own
    const text = firstUserText?.replace(/\s+/g, ' ').trim()
    if (!text) return EMPTY_CHAT_TITLE
    return text.length > MAX_TITLE_LENGTH ? `${text.slice(0, MAX_TITLE_LENGTH).trimEnd()}...` : text
}

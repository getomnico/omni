import { z } from 'zod'
import { chatRepository, type ChatRepository, type ChatSummary } from '$lib/server/db/chats'
import { chatDisplayTitle } from '$lib/utils/chat-title'

const highlightPartSchema = z.object({ text: z.string(), match: z.boolean() })

const searchResponseSchema = z.object({
    results: z.array(
        z.object({
            chat_id: z.string(),
            title_parts: z.array(highlightPartSchema),
            source: z.enum(['title', 'message']),
            snippet: z
                .object({ message_id: z.string(), parts: z.array(highlightPartSchema) })
                .nullable(),
        }),
    ),
})

type HighlightPart = z.infer<typeof highlightPartSchema>

export type ChatSearchHit = {
    chat: ChatSummary
    titleParts: HighlightPart[]
    snippet: {
        source: 'title' | 'message'
        messageId: string
        parts: HighlightPart[]
    } | null
}

type ChatSearchDeps = {
    searcherUrl: string
    fetch: typeof fetch
    chats?: ChatRepository
}

/** Search a user's chats. omni-searcher matches and ranks; the chats are read here. */
export async function searchChats(
    userId: string,
    query: string,
    { searcherUrl, fetch, chats = chatRepository }: ChatSearchDeps,
): Promise<ChatSearchHit[]> {
    const response = await fetch(`${searcherUrl}/chats/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, query, scope: { kind: 'all_projects' } }),
    })
    if (!response.ok) {
        throw new Error(`Chat search failed with status ${response.status}`)
    }
    const { results } = searchResponseSchema.parse(await response.json())

    const summaries = await chats.getSummaries(
        userId,
        results.map((result) => result.chat_id),
    )
    const byId = new Map(summaries.map((chat) => [chat.id, chat]))

    return results.flatMap(({ chat_id, title_parts, source, snippet }) => {
        const chat = byId.get(chat_id)
        // Deleted since the search ran.
        if (!chat) return []

        const showSnippet =
            snippet !== null &&
            (source === 'message'
                ? snippet.parts.some((part) => part.match)
                : snippet.parts.some((part) => part.text.trim().length > 0))

        return [
            {
                chat,
                titleParts:
                    title_parts.length > 0
                        ? title_parts
                        : [
                              {
                                  text: chatDisplayTitle(chat.title, chat.firstUserText),
                                  match: false,
                              },
                          ],
                snippet: showSnippet
                    ? { source, messageId: snippet.message_id, parts: snippet.parts }
                    : null,
            },
        ]
    })
}

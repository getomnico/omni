import { describe, it, expect, beforeAll, afterAll } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { searchChats } from './chat-search'
import { ChatRepository } from './db/chats'
import { startTestDb, stopTestDb, createTestUser, createTestChat } from './db/test-setup'
import type * as schema from './db/schema'

let db: PostgresJsDatabase<typeof schema>
let chats: ChatRepository

beforeAll(async () => {
    db = await startTestDb()
    chats = new ChatRepository(db)
})

afterAll(async () => {
    await stopTestDb()
})

describe('searchChats', () => {
    it("shows the searcher's matches for the user's own chats, in its order", async () => {
        const userId = await createTestUser(db)
        const titled = await createTestChat(db, userId, 'Narwhal roadmap')
        const untitled = await createTestChat(db, userId)
        const foreign = await createTestChat(db, await createTestUser(db), 'Not yours')
        const result = (chatId: string, extra: object) => ({
            chat_id: chatId,
            title_parts: [],
            source: 'message',
            snippet: null,
            ...extra,
        })
        const fetch = async () =>
            Response.json({
                results: [
                    result(untitled, {
                        snippet: { message_id: 'm1', parts: [{ text: 'no match', match: false }] },
                    }),
                    result(foreign, {}),
                    result(titled, {
                        source: 'title',
                        title_parts: [{ text: 'Narwhal', match: true }],
                        snippet: { message_id: 'm2', parts: [{ text: 'First', match: false }] },
                    }),
                ],
            })

        const hits = await searchChats(userId, 'narwhal', {
            searcherUrl: 'http://searcher',
            fetch,
            chats,
        })

        expect(hits.map((hit) => hit.chat.id)).toEqual([untitled, titled])
        expect(hits[0].snippet).toBeNull()
        expect(hits[0].titleParts[0].match).toBe(false)
        expect(hits[1].titleParts).toEqual([{ text: 'Narwhal', match: true }])
        expect(hits[1].snippet?.messageId).toBe('m2')
    })

    it('fails when the searcher does', async () => {
        const fetch = async () => new Response('down', { status: 503 })

        await expect(
            searchChats('user', 'narwhal', { searcherUrl: 'http://searcher', fetch, chats }),
        ).rejects.toThrow('503')
    })
})

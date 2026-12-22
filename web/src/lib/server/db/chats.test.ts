import { describe, it, expect, beforeAll, afterAll, beforeEach } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import type { MessageParam } from '@anthropic-ai/sdk/resources/messages.js'
import { eq } from 'drizzle-orm'
import { ulid } from 'ulid'
import { startTestDb, stopTestDb, createTestUser, createTestChat } from './test-setup'
import {
    ChatMessageRepository,
    ChatRepository,
    continuationMessageId,
    highlightPartsFromHeadline,
} from './chats'
import * as schema from './schema'

let db: PostgresJsDatabase<typeof schema>
let repo: ChatMessageRepository
let chatRepo: ChatRepository
let userId: string
let chatId: string

function userMsg(text: string): MessageParam {
    return { role: 'user', content: text }
}

function assistantMsg(text: string): MessageParam {
    return { role: 'assistant', content: text }
}

beforeAll(async () => {
    db = await startTestDb()
    repo = new ChatMessageRepository(db)
    chatRepo = new ChatRepository(db)
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    userId = await createTestUser(db)
    chatId = await createTestChat(db, userId)
})

describe('ChatMessageRepository branching', () => {
    it('continues a limited turn idempotently and only while it is the active leaf', async () => {
        const user = await repo.create(chatId, userMsg('question'))
        const exhausted = await repo.create(chatId, assistantMsg('partial answer'), user.id)
        const continuationId = continuationMessageId(exhausted.id)

        const [first, duplicate] = await Promise.all([
            repo.continueLimitedTurn(chatId, exhausted.id, continuationId),
            repo.continueLimitedTurn(chatId, exhausted.id, continuationId),
        ])
        expect(first?.id).toBe(duplicate?.id)
        expect(first?.parentId).toBe(exhausted.id)
        expect(first?.message).toEqual({
            role: 'user',
            content: 'Continue from where you left off.',
        })
        expect((await repo.getActivePath(chatId)).at(-1)?.id).toBe(first?.id)

        const laterUser = await repo.create(chatId, userMsg('new request'), first?.id)
        const retryAfterProgress = await repo.continueLimitedTurn(
            chatId,
            exhausted.id,
            continuationId,
        )
        expect(retryAfterProgress?.id).toBe(first?.id)
        expect((await repo.getActivePath(chatId)).at(-1)?.id).toBe(laterUser.id)

        await repo.create(chatId, userMsg('different branch'), user.id)
        expect(await repo.continueLimitedTurn(chatId, exhausted.id, continuationId)).toBeNull()
    })

    it('does not continue an exhausted ancestor on another active branch', async () => {
        const user = await repo.create(chatId, userMsg('question'))
        const exhausted = await repo.create(chatId, assistantMsg('partial answer'), user.id)
        const branch = await repo.create(chatId, userMsg('different follow-up'), user.id)

        expect(
            await repo.continueLimitedTurn(
                chatId,
                exhausted.id,
                continuationMessageId(exhausted.id),
            ),
        ).toBeNull()
        expect((await repo.getActivePath(chatId)).at(-1)?.id).toBe(branch.id)
    })

    it('getActivePath returns empty array for chat with no messages', async () => {
        const path = await repo.getActivePath(chatId)
        expect(path).toEqual([])
    })

    it('getActivePath returns single message for root-only chat', async () => {
        const root = await repo.create(chatId, userMsg('hello'))
        const path = await repo.getActivePath(chatId)
        expect(path.map((m) => m.id)).toEqual([root.id])
    })

    it('reuses a stable message id on an idempotent retry', async () => {
        const messageId = ulid()
        const first = await repo.create(chatId, userMsg('retry me'), undefined, messageId)
        const retry = await repo.create(chatId, userMsg('retry me'), undefined, messageId)
        const messages = await repo.getByChatId(chatId)

        expect(retry.id).toBe(first.id)
        expect(messages.filter((message) => message.id === messageId)).toHaveLength(1)
    })

    it('getActivePath returns linear chain in order', async () => {
        const root = await repo.create(chatId, userMsg('hello'))
        const a = await repo.create(chatId, assistantMsg('hi'), root.id)
        const b = await repo.create(chatId, userMsg('how are you?'), a.id)
        const c = await repo.create(chatId, assistantMsg('good!'), b.id)

        const path = await repo.getActivePath(chatId)

        expect(path.map((m) => m.id)).toEqual([root.id, a.id, b.id, c.id])
    })

    it('getActivePath returns path to highest seq leaf in branched tree', async () => {
        // root(1) -> A(2) -> B(3) -> C(4)
        //                 -> B'(5) -> C'(6)
        const root = await repo.create(chatId, userMsg('hello'))
        const a = await repo.create(chatId, assistantMsg('hi'), root.id)
        const b = await repo.create(chatId, userMsg('option 1'), a.id)
        await repo.create(chatId, assistantMsg('response 1'), b.id)
        const bPrime = await repo.create(chatId, userMsg('option 2'), a.id)
        const cPrime = await repo.create(chatId, assistantMsg('response 2'), bPrime.id)

        const path = await repo.getActivePath(chatId)

        expect(path.map((m) => m.id)).toEqual([root.id, a.id, bPrime.id, cPrime.id])
    })

    it('adding to non-active branch shifts active path', async () => {
        const root = await repo.create(chatId, userMsg('hello'))
        const a = await repo.create(chatId, assistantMsg('hi'), root.id)
        const b = await repo.create(chatId, userMsg('option 1'), a.id)
        const c = await repo.create(chatId, assistantMsg('response 1'), b.id)
        const bPrime = await repo.create(chatId, userMsg('option 2'), a.id)
        await repo.create(chatId, assistantMsg('response 2'), bPrime.id)

        // Add D as child of C (the non-active branch) — this should shift the active path
        const d = await repo.create(chatId, userMsg('follow up'), c.id)

        const path = await repo.getActivePath(chatId)

        expect(path.map((m) => m.id)).toEqual([root.id, a.id, b.id, c.id, d.id])
    })

    it('edit creates sibling and active path follows new branch', async () => {
        const root = await repo.create(chatId, userMsg('hello'))
        const a = await repo.create(chatId, assistantMsg('hi'), root.id)
        const b = await repo.create(chatId, userMsg('original'), a.id)

        // Simulate edit: create B' with same parent as B (i.e., A)
        const bPrime = await repo.create(chatId, userMsg('edited'), a.id)

        expect(b.parentId).toBe(a.id)
        expect(bPrime.parentId).toBe(a.id)

        const path = await repo.getActivePath(chatId)

        expect(path.map((m) => m.id)).toEqual([root.id, a.id, bPrime.id])
    })

    it('getActivePath returns empty-content assistant row with its error column', async () => {
        // A failed assistant turn is persisted as an empty-content assistant
        // row with the error payload in the dedicated column; a fresh page
        // load must fetch it (with the error) so the UI can render the alert.
        const root = await repo.create(chatId, userMsg('hello'))
        const errorPayload = {
            message: 'Rate limited',
            provider: 'anthropic',
            model: 'test-model',
            statusCode: 429,
        }
        const errorRowId = ulid()
        await db.insert(schema.chatMessages).values({
            id: errorRowId,
            chatId,
            parentId: root.id,
            messageSeqNum: root.messageSeqNum + 1,
            message: { role: 'assistant', content: [] } as MessageParam,
            error: errorPayload,
        })

        const path = await repo.getActivePath(chatId)

        expect(path.map((m) => m.id)).toEqual([root.id, errorRowId])
        const failed = path[1]
        expect(failed.message).toEqual({ role: 'assistant', content: [] })
        expect(failed.error).toEqual(errorPayload)
    })
})

describe('ChatRepository history and search', () => {
    it('getByUserId() paginates full history and includes starred chats unless filtered', async () => {
        const older = chatId
        const starred = await createTestChat(db, userId, 'starred middle')
        const newest = await createTestChat(db, userId, 'newest chat')

        await db
            .update(schema.chats)
            .set({ updatedAt: new Date('2026-01-01T00:00:00.000Z') })
            .where(eq(schema.chats.id, older))
        await db
            .update(schema.chats)
            .set({ updatedAt: new Date('2026-01-02T00:00:00.000Z'), isStarred: true })
            .where(eq(schema.chats.id, starred))
        await db
            .update(schema.chats)
            .set({ updatedAt: new Date('2026-01-03T00:00:00.000Z') })
            .where(eq(schema.chats.id, newest))

        const secondPage = await chatRepo.getByUserId(userId, { limit: 2, offset: 1 })
        expect(secondPage.map((chat) => chat.id)).toEqual([starred, older])

        const unstarred = await chatRepo.getByUserId(userId, { isStarred: false })
        expect(unstarred.map((chat) => chat.id)).toContain(newest)
        expect(unstarred.map((chat) => chat.id)).toContain(older)
        expect(unstarred.map((chat) => chat.id)).not.toContain(starred)
    })

    it("getByUserId() returns each chat's first user message for untitled chats", async () => {
        const first = await repo.create(chatId, userMsg('first question'))
        const answer = await repo.create(chatId, assistantMsg('an answer'), first.id)
        await repo.create(chatId, userMsg('second question'), answer.id)
        const empty = await createTestChat(db, userId)

        const chats = await chatRepo.getByUserId(userId)

        expect(chats.find((chat) => chat.id === chatId)?.firstUserText).toBe('first question')
        expect(chats.find((chat) => chat.id === empty)?.firstUserText).toBeNull()
    })

    it('search() includes starred chats', async () => {
        const starred = await createTestChat(db, userId, 'Unique Narwhal Roadmap')
        await db.update(schema.chats).set({ isStarred: true }).where(eq(schema.chats.id, starred))

        const results = await chatRepo.search(userId, 'narwhal')

        expect(results.map((hit) => hit.chat.id)).toContain(starred)
        expect(results.find((hit) => hit.chat.id === starred)?.chat.isStarred).toBe(true)
    })

    it('search() shows chat content preview when the title matches', async () => {
        const titleMatch = await createTestChat(db, userId, 'Unique Narwhal Roadmap')
        const preview = await repo.create(
            titleMatch,
            userMsg('Discuss Q3 launch risks, customer rollout sequencing, and owner follow-ups.'),
        )

        const results = await chatRepo.search(userId, 'narwhal')
        const result = results.find((hit) => hit.chat.id === titleMatch)

        expect(result?.titleParts.some((part) => part.match && /narwhal/i.test(part.text))).toBe(
            true,
        )
        expect(result?.snippet?.source).toBe('title')
        expect(result?.snippet?.messageId).toBe(preview.id)
        expect(result?.snippet?.parts.map((part) => part.text).join('')).toContain(
            'Discuss Q3 launch risks',
        )
    })

    it('search() returns the best matching message snippet with safe highlight parts', async () => {
        const searchChat = await createTestChat(db, userId, 'Kitchen planning')
        await repo.create(searchChat, userMsg('This mentions dragonfruit once.'))
        const bestMessage = await repo.create(
            searchChat,
            assistantMsg('dragonfruit dragonfruit dragonfruit shows the best matching context.'),
        )

        const results = await chatRepo.search(userId, 'dragonfruit')
        const result = results.find((hit) => hit.chat.id === searchChat)

        expect(result).toBeDefined()
        expect(result?.snippet?.source).toBe('message')
        expect(result?.snippet?.messageId).toBe(bestMessage.id)
        expect(
            result?.snippet?.parts.some((part) => part.match && /dragonfruit/i.test(part.text)),
        ).toBe(true)
    })

    it('highlightPartsFromHeadline() converts marker output to structured non-HTML parts', () => {
        expect(
            highlightPartsFromHeadline('alpha \u0002bravo\u0003 <script>charlie</script>'),
        ).toEqual([
            { text: 'alpha ', match: false },
            { text: 'bravo', match: true },
            { text: ' <script>charlie</script>', match: false },
        ])
    })
})

describe('ChatRepository soft-delete', () => {
    it('delete() flips is_deleted instead of removing the row', async () => {
        const ok = await chatRepo.delete(chatId)
        expect(ok).toBe(true)

        const [row] = await db
            .select({ id: schema.chats.id, isDeleted: schema.chats.isDeleted })
            .from(schema.chats)
            .where(eq(schema.chats.id, chatId))

        expect(row).toBeDefined()
        expect(row.isDeleted).toBe(true)
    })

    it('get() returns null for a soft-deleted chat', async () => {
        await chatRepo.delete(chatId)
        const chat = await chatRepo.get(chatId)
        expect(chat).toBeNull()
    })

    it('getByUserId() excludes soft-deleted chats', async () => {
        const otherChatId = await createTestChat(db, userId, 'kept')
        await chatRepo.delete(chatId)

        const chats = await chatRepo.getByUserId(userId)
        expect(chats.map((c) => c.id)).toEqual([otherChatId])
    })

    it('delete() returns false for an already-deleted chat', async () => {
        expect(await chatRepo.delete(chatId)).toBe(true)
        expect(await chatRepo.delete(chatId)).toBe(false)
    })
})

describe('ChatRepository read state', () => {
    it('is unread from the first reply until the chat is marked read', async () => {
        await repo.create(chatId, userMsg('question'))
        expect(await chatRepo.getUnreadIds(userId)).toEqual([])

        await repo.create(chatId, assistantMsg('answer'))
        expect(await chatRepo.getUnreadIds(userId)).toEqual([chatId])

        expect(await chatRepo.markRead(chatId, { running: false })).toBe(true)
        expect(await chatRepo.markRead(chatId, { running: false })).toBe(false)
        expect(await chatRepo.getLastReadSeq(chatId)).toBe(2)
        expect(await chatRepo.getUnreadIds(userId)).toEqual([])

        await repo.create(chatId, assistantMsg('a later answer'))
        expect(await chatRepo.getUnreadIds(userId)).toEqual([chatId])
    })

    it('leaves reading out of the chat list order', async () => {
        await repo.create(chatId, assistantMsg('answer'))
        const before = await chatRepo.get(chatId)
        await chatRepo.markRead(chatId, { running: false })
        expect((await chatRepo.get(chatId))?.updatedAt).toEqual(before?.updatedAt)
    })

    it('keeps a reply that is still being written unread', async () => {
        await repo.create(chatId, userMsg('question'))
        await repo.create(chatId, assistantMsg('partial'))

        await chatRepo.markRead(chatId, { running: true })
        expect(await chatRepo.getLastReadSeq(chatId)).toBe(1)
        expect(await chatRepo.getUnreadIds(userId)).toEqual([chatId])

        await chatRepo.markRead(chatId, { running: false })
        expect(await chatRepo.getUnreadIds(userId)).toEqual([])
    })
})

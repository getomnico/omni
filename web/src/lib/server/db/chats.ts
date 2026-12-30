import { createHash } from 'node:crypto'
import { eq, desc, and, sql, getTableColumns, inArray } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import type { MessageParam } from '@anthropic-ai/sdk/resources'
import { db } from './index'
import { chats, chatMessages } from './schema'
import type { Chat, ChatMessage } from './schema'
import * as schema from './schema'
import { ulid } from 'ulid'
import type { ApprovalMode } from '$lib/types/approvals'

const ULID_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'

export function continuationMessageId(terminalMessageId: string): string {
    let value = BigInt(
        `0x${createHash('sha256').update(`chat-continuation:${terminalMessageId}`).digest('hex').slice(0, 32)}`,
    )
    let id = ''
    for (let index = 0; index < 26; index++) {
        id = ULID_ALPHABET[Number(value & 31n)] + id
        value >>= 5n
    }
    return id
}

/** A chat as lists show it: the first user message stands in for a missing title. */
export type ChatSummary = Chat & { firstUserText: string | null }

function extractContentText(message: MessageParam): string | null {
    if (message.role !== 'user' && message.role !== 'assistant') return null

    if (typeof message.content === 'string') return message.content

    const textParts = message.content
        .filter((block) => block.type === 'text')
        .map((block) => block.text)

    return textParts.length > 0 ? textParts.join('\n') : null
}

// Truncated in SQL so a long first message doesn't bloat every chat list. Written with plain
// names because drizzle drops the table qualifier from columns inside a selected expression.
const firstUserTextColumn = sql<string | null>`(
    SELECT left(cm.content_text, 200)
    FROM chat_messages cm
    WHERE cm.chat_id = "chats"."id"
      AND cm.message->>'role' = 'user'
    ORDER BY cm.message_seq_num ASC
    LIMIT 1
)`

// The chats of scheduled runs are on the Scheduled page. One joins the chat list once its
// owner stars it or replies in it. The task's instructions are the message without a parent,
// and tool results have no text.
const belongsInChatList = sql`(
    "chats"."scheduled_run_id" IS NULL
    OR "chats"."is_starred"
    OR EXISTS (
        SELECT 1
        FROM chat_messages cm
        WHERE cm.chat_id = "chats"."id"
          AND cm.parent_id IS NOT NULL
          AND cm.message->>'role' = 'user'
          AND cm.content_text <> ''
    )
)`

export class ChatRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(private dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    async create(
        userId: string,
        title?: string,
        modelId?: string,
        agentId?: string,
        projectId?: string,
        approvalMode: ApprovalMode = 'ask',
    ): Promise<Chat> {
        const chatId = ulid()
        const [newChat] = await this.db
            .insert(chats)
            .values({
                id: chatId,
                userId,
                title,
                modelId: modelId || null,
                agentId: agentId || null,
                projectId: projectId || null,
                approvalMode,
            })
            .returning()

        return newChat
    }

    async get(chatId: string): Promise<Chat | null> {
        const [chat] = await this.db
            .select()
            .from(chats)
            .where(and(eq(chats.id, chatId), eq(chats.isDeleted, false)))
            .limit(1)

        return chat || null
    }

    async getByUserId(
        userId: string,
        options?: { limit?: number; offset?: number; isStarred?: boolean; projectId?: string },
    ): Promise<ChatSummary[]> {
        const conditions = [eq(chats.userId, userId), eq(chats.isDeleted, false), belongsInChatList]
        if (options?.isStarred !== undefined) {
            conditions.push(eq(chats.isStarred, options.isStarred))
        }
        if (options?.projectId !== undefined) {
            conditions.push(eq(chats.projectId, options.projectId))
        }

        let query = this.db
            .select({ ...getTableColumns(chats), firstUserText: firstUserTextColumn })
            .from(chats)
            .where(and(...conditions))
            .orderBy(desc(chats.updatedAt))
            .$dynamic()

        if (options?.limit !== undefined) {
            query = query.limit(options.limit)
        }

        if (options?.offset !== undefined) {
            query = query.offset(options.offset)
        }

        return await query
    }

    async getSummary(userId: string, chatId: string): Promise<ChatSummary | null> {
        const [chat] = await this.db
            .select({ ...getTableColumns(chats), firstUserText: firstUserTextColumn })
            .from(chats)
            .where(and(eq(chats.id, chatId), eq(chats.userId, userId), eq(chats.isDeleted, false)))
            .limit(1)

        return chat ?? null
    }

    /** The user's live chats among these ids, in no particular order. */
    async getSummaries(userId: string, chatIds: string[]): Promise<ChatSummary[]> {
        if (chatIds.length === 0) return []

        return await this.db
            .select({ ...getTableColumns(chats), firstUserText: firstUserTextColumn })
            .from(chats)
            .where(
                and(
                    inArray(chats.id, chatIds),
                    eq(chats.userId, userId),
                    eq(chats.isDeleted, false),
                ),
            )
    }

    async updateTitle(chatId: string, title: string): Promise<Chat | null> {
        const [updatedChat] = await this.db
            .update(chats)
            .set({
                title,
                updatedAt: new Date(),
            })
            .where(eq(chats.id, chatId))
            .returning()

        return updatedChat || null
    }

    async moveChatToProject(chatId: string, projectId: string | null): Promise<Chat | null> {
        const [updatedChat] = await this.db
            .update(chats)
            .set({
                projectId,
                updatedAt: new Date(),
            })
            .where(and(eq(chats.id, chatId), eq(chats.isDeleted, false)))
            .returning()

        return updatedChat || null
    }

    // Leaves updatedAt alone, so the chat keeps its place in the list.
    async setApprovalMode(chatId: string, approvalMode: ApprovalMode): Promise<Chat | null> {
        const [updatedChat] = await this.db
            .update(chats)
            .set({ approvalMode })
            .where(eq(chats.id, chatId))
            .returning()

        return updatedChat || null
    }

    async toggleStar(chatId: string, isStarred: boolean): Promise<Chat | null> {
        const [updatedChat] = await this.db
            .update(chats)
            .set({
                isStarred,
                updatedAt: new Date(),
            })
            .where(eq(chats.id, chatId))
            .returning()

        return updatedChat || null
    }

    async delete(chatId: string): Promise<boolean> {
        const updated = await this.db
            .update(chats)
            .set({ isDeleted: true, updatedAt: new Date() })
            .where(and(eq(chats.id, chatId), eq(chats.isDeleted, false)))
            .returning({ id: chats.id })

        return updated.length > 0
    }
}

export class ChatMessageRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(private dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    async create(
        chatId: string,
        message: MessageParam,
        parentId?: string,
        messageId = ulid(),
    ): Promise<ChatMessage> {
        const nextSeqNum = await this.getNextSequenceNumber(chatId)
        const contentText = extractContentText(message)
        const [newMessage] = await this.db
            .insert(chatMessages)
            .values({
                id: messageId,
                chatId,
                parentId: parentId || null,
                messageSeqNum: nextSeqNum,
                message,
                contentText,
            })
            .onConflictDoNothing({ target: chatMessages.id })
            .returning()

        if (newMessage) return newMessage

        const existingMessage = await this.getByIdInChat(chatId, messageId)
        if (existingMessage) return existingMessage
        throw new Error(`Message id ${messageId} is already used by another chat`)
    }

    async continueLimitedTurn(
        chatId: string,
        terminalMessageId: string,
        continuationId: string,
    ): Promise<ChatMessage | null> {
        const continuationText = 'Continue from where you left off.'

        return this.db.transaction(async (tx) => {
            const chatRows = await tx
                .select({
                    id: chatMessages.id,
                    parentId: chatMessages.parentId,
                    messageSeqNum: chatMessages.messageSeqNum,
                })
                .from(chatMessages)
                .where(eq(chatMessages.chatId, chatId))
            const parentIds = new Set(
                chatRows.flatMap((row) => (row.parentId ? [row.parentId] : [])),
            )
            const activeLeaf = chatRows
                .filter((row) => !parentIds.has(row.id))
                .sort((left, right) => right.messageSeqNum - left.messageSeqNum)[0]
            const activePathIds = new Set<string>()
            let cursor: (typeof chatRows)[number] | undefined = activeLeaf
            while (cursor) {
                activePathIds.add(cursor.id)
                const parentId: string | null = cursor.parentId
                cursor = parentId
                    ? (chatRows.find((row) => row.id === parentId) ?? undefined)
                    : undefined
            }

            const [existingMessage] = await tx
                .select()
                .from(chatMessages)
                .where(and(eq(chatMessages.id, continuationId), eq(chatMessages.chatId, chatId)))
                .limit(1)
            if (existingMessage) {
                return activePathIds.has(existingMessage.id) ? existingMessage : null
            }
            if (activeLeaf?.id !== terminalMessageId) return null

            const nextSeqNum = await tx
                .select({ maxSeq: sql<number>`coalesce(max(${chatMessages.messageSeqNum}), 0)` })
                .from(chatMessages)
                .where(eq(chatMessages.chatId, chatId))
            const [message] = await tx
                .insert(chatMessages)
                .values({
                    id: continuationId,
                    chatId,
                    parentId: terminalMessageId,
                    messageSeqNum: (nextSeqNum[0]?.maxSeq ?? 0) + 1,
                    message: { role: 'user', content: continuationText },
                    contentText: continuationText,
                })
                .onConflictDoNothing({ target: chatMessages.id })
                .returning()
            if (message) return message

            const [concurrentMessage] = await tx
                .select()
                .from(chatMessages)
                .where(and(eq(chatMessages.id, continuationId), eq(chatMessages.chatId, chatId)))
                .limit(1)
            return concurrentMessage ?? null
        })
    }

    async update(
        chatId: string,
        messageId: string,
        message: MessageParam,
    ): Promise<ChatMessage | null> {
        const contentText = extractContentText(message)
        const [updatedMessage] = await this.db
            .update(chatMessages)
            .set({
                message,
                contentText,
            })
            .where(and(eq(chatMessages.id, messageId), eq(chatMessages.chatId, chatId)))
            .returning()

        return updatedMessage || null
    }

    async getByChatId(chatId: string): Promise<ChatMessage[]> {
        return await this.db
            .select()
            .from(chatMessages)
            .where(eq(chatMessages.chatId, chatId))
            .orderBy(chatMessages.messageSeqNum)
    }

    async getByIdInChat(chatId: string, messageId: string): Promise<ChatMessage | null> {
        const [message] = await this.db
            .select()
            .from(chatMessages)
            .where(and(eq(chatMessages.chatId, chatId), eq(chatMessages.id, messageId)))
            .limit(1)

        return message || null
    }

    private async getNextSequenceNumber(chatId: string): Promise<number> {
        const [lastMessage] = await this.db
            .select({ maxSeq: chatMessages.messageSeqNum })
            .from(chatMessages)
            .where(eq(chatMessages.chatId, chatId))
            .orderBy(desc(chatMessages.messageSeqNum))
            .limit(1)

        return (lastMessage?.maxSeq || 0) + 1
    }

    async getActivePath(chatId: string): Promise<ChatMessage[]> {
        const rows = await this.db.execute<ChatMessage>(sql`
            WITH RECURSIVE walk_up AS (
                SELECT cm.id, cm.chat_id, cm.parent_id, cm.message_seq_num, cm.message, cm.content_text, cm.error, cm.created_at
                FROM (
                    SELECT *
                    FROM chat_messages
                    WHERE chat_id = ${chatId}
                    AND id NOT IN (
                        SELECT DISTINCT parent_id FROM chat_messages
                        WHERE chat_id = ${chatId} AND parent_id IS NOT NULL
                    )
                    ORDER BY message_seq_num DESC
                    LIMIT 1
                ) cm

                UNION ALL

                SELECT cm.id, cm.chat_id, cm.parent_id, cm.message_seq_num, cm.message, cm.content_text, cm.error, cm.created_at
                FROM chat_messages cm
                JOIN walk_up wu ON cm.id = wu.parent_id
            )
            SELECT id,
                   chat_id AS "chatId",
                   parent_id AS "parentId",
                   message_seq_num AS "messageSeqNum",
                   message,
                   content_text AS "contentText",
                   error,
                   created_at AS "createdAt"
            FROM walk_up
            ORDER BY message_seq_num
        `)

        return [...rows]
    }

    async getLastMessageInActivePath(chatId: string): Promise<ChatMessage | null> {
        const path = await this.getActivePath(chatId)
        return path.length > 0 ? path[path.length - 1] : null
    }

    async deleteByChat(chatId: string): Promise<number> {
        const deleted = await this.db
            .delete(chatMessages)
            .where(eq(chatMessages.chatId, chatId))
            .returning({ id: chatMessages.id })

        return deleted.length
    }
}

export const chatRepository = new ChatRepository()
export const chatMessageRepository = new ChatMessageRepository()

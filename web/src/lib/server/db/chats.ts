import { createHash } from 'node:crypto'
import { eq, desc, and, sql, getTableColumns } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import type { MessageParam } from '@anthropic-ai/sdk/resources'
import { db } from './index'
import { chats, chatMessages, chatReads } from './schema'
import type { Chat, ChatMessage } from './schema'
import * as schema from './schema'
import { ulid } from 'ulid'
import { chatDisplayTitle } from '$lib/utils/chat-title'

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

const DEFAULT_CHAT_SEARCH_LIMIT = 20
const DEFAULT_CHAT_SEARCH_MESSAGE_CANDIDATE_LIMIT = 50
const TEXT_SEARCH_CONFIG = 'simple'
const HEADLINE_START_MARKER = '\u0002'
const HEADLINE_STOP_MARKER = '\u0003'
const TITLE_HEADLINE_OPTIONS = `StartSel=${HEADLINE_START_MARKER}, StopSel=${HEADLINE_STOP_MARKER}, HighlightAll=true`
const SNIPPET_HEADLINE_OPTIONS = `StartSel=${HEADLINE_START_MARKER}, StopSel=${HEADLINE_STOP_MARKER}, MaxFragments=2, MaxWords=24, MinWords=6`

type HighlightPart = { text: string; match: boolean }

/** A chat as lists show it: the first user message stands in for a missing title. */
export type ChatSummary = Chat & { firstUserText: string | null }

export type ChatSearchHit = {
    chat: ChatSummary
    titleParts: HighlightPart[]
    snippet: {
        source: 'title' | 'message'
        messageId: string | null
        parts: HighlightPart[]
    } | null
}

export function highlightPartsFromHeadline(headline: string | null | undefined): HighlightPart[] {
    if (!headline) return []

    const parts: HighlightPart[] = []
    let cursor = 0

    while (cursor < headline.length) {
        const start = headline.indexOf(HEADLINE_START_MARKER, cursor)
        if (start === -1) {
            parts.push({ text: headline.slice(cursor), match: false })
            break
        }

        if (start > cursor) {
            parts.push({ text: headline.slice(cursor, start), match: false })
        }

        const matchStart = start + HEADLINE_START_MARKER.length
        const end = headline.indexOf(HEADLINE_STOP_MARKER, matchStart)
        if (end === -1) {
            parts.push({ text: headline.slice(start), match: false })
            break
        }

        if (end > matchStart) {
            parts.push({ text: headline.slice(matchStart, end), match: true })
        }

        cursor = end + HEADLINE_STOP_MARKER.length
    }

    return parts.filter((part) => part.text.length > 0)
}

function extractContentText(message: MessageParam): string | null {
    if (message.role !== 'user' && message.role !== 'assistant') return null

    if (typeof message.content === 'string') return message.content

    const textParts = message.content
        .filter((block) => block.type === 'text')
        .map((block) => block.text)

    return textParts.length > 0 ? textParts.join('\n') : null
}

type ChatSearchSqlRow = ChatSummary & {
    titleHeadline: string | null
    snippetMessageId: string | null
    snippetSource: 'title' | 'message'
    snippetHeadline: string | null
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
        const conditions = [eq(chats.userId, userId), eq(chats.isDeleted, false)]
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

    async getLastReadSeq(chatId: string): Promise<number> {
        const [row] = await this.db
            .select({ lastReadSeq: chatReads.lastReadSeq })
            .from(chatReads)
            .where(eq(chatReads.chatId, chatId))
            .limit(1)

        return row?.lastReadSeq ?? 0
    }

    /**
     * Marks the stored messages as read and returns false when there was nothing new.
     * omni-ai stores a reply as soon as the model starts it, so while the chat is
     * running a trailing assistant message stays unread.
     */
    async markRead(chatId: string, { running }: { running: boolean }): Promise<boolean> {
        const rows = await this.db.execute(sql`
            INSERT INTO chat_reads (chat_id, last_read_seq)
            SELECT chat_id,
                   message_seq_num
                       - CASE WHEN ${running}::boolean AND message->>'role' = 'assistant' THEN 1 ELSE 0 END
            FROM chat_messages
            WHERE chat_id = ${chatId}
            ORDER BY message_seq_num DESC
            LIMIT 1
            ON CONFLICT (chat_id) DO UPDATE SET last_read_seq = EXCLUDED.last_read_seq
            WHERE chat_reads.last_read_seq < EXCLUDED.last_read_seq
            RETURNING chat_id
        `)

        return rows.length > 0
    }

    /** Chats with a reply from the assistant that their owner has not read. */
    async getUnreadIds(userId: string): Promise<string[]> {
        const rows = await this.db.execute<{ id: string }>(sql`
            SELECT c.id
            FROM chats c
            LEFT JOIN chat_reads r ON r.chat_id = c.id
            -- LIMIT keeps this one index probe per chat. As a plain EXISTS the planner
            -- reads every message of every user instead.
            JOIN LATERAL (
                SELECT 1
                FROM chat_messages cm
                WHERE cm.chat_id = c.id
                  AND cm.message_seq_num > COALESCE(r.last_read_seq, 0)
                  AND cm.message->>'role' = 'assistant'
                ORDER BY cm.message_seq_num
                LIMIT 1
            ) reply ON TRUE
            WHERE c.user_id = ${userId}
              AND c.is_deleted = FALSE
        `)

        return rows.map((row) => row.id)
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

    async search(userId: string, query: string): Promise<ChatSearchHit[]> {
        const results = await this.db.execute<ChatSearchSqlRow>(sql`
            WITH title_matches AS (
                SELECT c.id, c.user_id, c.title, c.is_starred, c.model_id, c.agent_id, c.project_id, c.is_deleted, c.created_at, c.updated_at,
                       NULL::varchar AS message_id, NULL::text AS content_text,
                       pdb.score(c.id) AS score, 'title'::text AS source
                FROM chats c
                WHERE c.title ||| ${query}
                  AND c.user_id = ${userId}
                  AND c.is_deleted = FALSE
                ORDER BY score DESC
                LIMIT ${DEFAULT_CHAT_SEARCH_LIMIT}
            ),
            top_message_matches AS (
                SELECT cm.id AS message_id, cm.chat_id, cm.content_text, pdb.score(cm.id) AS score
                FROM chat_messages cm
                JOIN chats c ON c.id = cm.chat_id
                WHERE cm.content_text ||| ${query}
                  AND c.user_id = ${userId}
                  AND c.is_deleted = FALSE
                ORDER BY score DESC
                LIMIT ${DEFAULT_CHAT_SEARCH_MESSAGE_CANDIDATE_LIMIT}
            ),
            message_matches AS (
                SELECT DISTINCT ON (c.id)
                       c.id, c.user_id, c.title, c.is_starred, c.model_id, c.agent_id, c.project_id, c.is_deleted, c.created_at, c.updated_at,
                       tmm.message_id, tmm.content_text, tmm.score, 'message'::text AS source
                FROM top_message_matches tmm
                JOIN chats c ON c.id = tmm.chat_id
                ORDER BY c.id, tmm.score DESC
            ),
            ranked_matches AS (
                SELECT DISTINCT ON (id)
                       id, user_id, title, is_starred, model_id, agent_id, project_id, is_deleted, created_at, updated_at,
                       message_id, content_text, score, source
                FROM (
                    SELECT * FROM title_matches
                    UNION ALL
                    SELECT * FROM message_matches
                ) AS all_matches
                ORDER BY id, score DESC
            ),
            final_candidates AS (
                SELECT *
                FROM ranked_matches
                ORDER BY score DESC
                LIMIT ${DEFAULT_CHAT_SEARCH_LIMIT}
            )
            SELECT id,
                   user_id AS "userId",
                   title,
                   is_starred AS "isStarred",
                   model_id AS "modelId",
                   agent_id AS "agentId",
                   project_id AS "projectId",
                   is_deleted AS "isDeleted",
                   created_at AS "createdAt",
                   updated_at AS "updatedAt",
                   (
                       SELECT left(cm.content_text, 200)
                       FROM chat_messages cm
                       WHERE cm.chat_id = final_candidates.id
                         AND cm.message->>'role' = 'user'
                       ORDER BY cm.message_seq_num ASC
                       LIMIT 1
                   ) AS "firstUserText",
                   ts_headline(
                       ${TEXT_SEARCH_CONFIG}::regconfig,
                       COALESCE(title, ''),
                       plainto_tsquery(${TEXT_SEARCH_CONFIG}::regconfig, ${query}),
                       ${TITLE_HEADLINE_OPTIONS}
                   ) AS "titleHeadline",
                   COALESCE(final_candidates.message_id, preview.preview_message_id) AS "snippetMessageId",
                   final_candidates.source AS "snippetSource",
                   CASE
                       WHEN final_candidates.source = 'message' THEN ts_headline(
                           ${TEXT_SEARCH_CONFIG}::regconfig,
                           COALESCE(final_candidates.content_text, ''),
                           plainto_tsquery(${TEXT_SEARCH_CONFIG}::regconfig, ${query}),
                           ${SNIPPET_HEADLINE_OPTIONS}
                       )
                       ELSE NULLIF(
                           left(regexp_replace(COALESCE(preview.preview_content_text, ''), '[[:space:]]+', ' ', 'g'), 180),
                           ''
                       )
                   END AS "snippetHeadline"
            FROM final_candidates
            LEFT JOIN LATERAL (
                SELECT cm.id AS preview_message_id, cm.content_text AS preview_content_text
                FROM chat_messages cm
                WHERE final_candidates.source = 'title'
                  AND cm.chat_id = final_candidates.id
                  AND cm.content_text IS NOT NULL
                  AND btrim(cm.content_text) <> ''
                ORDER BY cm.message_seq_num ASC
                LIMIT 1
            ) preview ON TRUE
            ORDER BY final_candidates.score DESC
        `)

        return results.map((row) => {
            const { titleHeadline, snippetMessageId, snippetSource, snippetHeadline, ...chat } = row
            const titleParts = highlightPartsFromHeadline(titleHeadline)
            const snippetParts = highlightPartsFromHeadline(snippetHeadline)
            const hasHighlightedSnippetMatch = snippetParts.some((part) => part.match)
            const hasSnippetText = snippetParts.some((part) => part.text.trim().length > 0)

            return {
                chat,
                titleParts:
                    titleParts.length > 0
                        ? titleParts
                        : [{ text: chatDisplayTitle(row.title, row.firstUserText), match: false }],
                snippet:
                    (snippetSource === 'message' && hasHighlightedSnippetMatch) ||
                    (snippetSource === 'title' && hasSnippetText)
                        ? {
                              source: snippetSource,
                              messageId: snippetMessageId,
                              parts: snippetParts,
                          }
                        : null,
            }
        })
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

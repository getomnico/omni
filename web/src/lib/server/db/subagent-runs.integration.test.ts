import { describe, it, expect, beforeAll, afterAll } from 'vitest'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { startTestDb, stopTestDb, createTestUser, createTestChat } from './test-setup'
import { SubagentRunRepository } from './subagent-runs'
import { ChatRepository } from './chats'
import * as schema from './schema'

let db: PostgresJsDatabase<typeof schema>
let repo: SubagentRunRepository

beforeAll(async () => {
    db = await startTestDb()
    repo = new SubagentRunRepository(db)
})

afterAll(async () => {
    await stopTestDb()
})

describe('SubagentRunRepository', () => {
    it("lists a chat's sub-agents in task order with their steps", async () => {
        const userId = await createTestUser(db)
        const chatId = await createTestChat(db, userId)
        const startedAt = new Date('2026-01-01T10:00:00Z')
        const run = (taskIndex: number, status: string) => ({
            id: ulid(),
            triggerType: 'subagent',
            status,
            startedAt,
            completedAt: status === 'completed' ? new Date('2026-01-01T10:01:00Z') : null,
            chatId,
            transcriptChatId: ulid(),
            toolCallId: 'toolu_delegate',
            taskIndex,
            title: `Task ${taskIndex}`,
            modelName: 'test-model',
            summary: status === 'completed' ? 'All good.' : null,
            inputTokens: 900,
            outputTokens: 100,
        })
        const done = run(0, 'completed')
        const waiting = run(1, 'waiting_for_approval')
        // `instructions` is required by the table but unused by the web app.
        for (const row of [waiting, done]) {
            await db
                .insert(schema.chats)
                .values({ id: row.transcriptChatId, userId, parentChatId: chatId })
            await db.execute(sql`
                INSERT INTO agent_runs (id, trigger_type, status, started_at, completed_at,
                    chat_id, transcript_chat_id, tool_call_id, task_index, title, instructions, model_name,
                    summary, input_tokens, output_tokens)
                VALUES (${row.id}, ${row.triggerType}, ${row.status}, ${row.startedAt.toISOString()},
                    ${row.completedAt?.toISOString() ?? null}, ${row.chatId}, ${row.transcriptChatId}, ${row.toolCallId}, ${row.taskIndex},
                    ${row.title}, 'Do it', ${row.modelName}, ${row.summary},
                    ${row.inputTokens}, ${row.outputTokens})`)
        }
        const pausedAt = new Date('2026-01-01T10:00:30Z')
        const log = (
            run: { transcriptChatId: string },
            seq: number,
            message: schema.ChatMessage['message'],
        ) => ({
            id: ulid(),
            chatId: run.transcriptChatId,
            messageSeqNum: seq,
            message,
            createdAt: pausedAt,
        })
        await db.insert(schema.chatMessages).values([
            log(done, 0, { role: 'user', content: 'Do it' }),
            log(done, 1, {
                role: 'assistant',
                content: [{ type: 'tool_use', id: 't1', name: 'search', input: { query: 'a' } }],
            }),
            log(done, 2, {
                role: 'user',
                content: [
                    {
                        type: 'tool_result',
                        tool_use_id: 't1',
                        content: [
                            {
                                type: 'search_result',
                                title: 'Doc',
                                source: 'https://example.com/doc',
                                content: [{ type: 'text', text: 'x' }],
                            },
                        ],
                    },
                ],
            }),
            log(waiting, 0, {
                role: 'assistant',
                content: [{ type: 'tool_use', id: 't2', name: 'gmail__send_email', input: {} }],
            }),
        ])

        await db.insert(schema.toolApprovals).values({
            id: ulid(),
            chatId,
            userId,
            toolName: 'search',
            toolInput: {},
            toolCallId: 't1',
            agentRunId: done.id,
            status: 'completed',
            approvalSource: 'model_check',
            reviewReason: 'A small change.',
        })

        const runs = await repo.listForChat(chatId)

        expect(runs.map((r) => r.title)).toEqual(['Task 0', 'Task 1'])
        expect(runs[0]).toMatchObject({
            status: 'completed',
            report: 'All good.',
            tokens: 1000,
            sourceCount: 1,
            modelName: 'test-model',
            endedAt: '2026-01-01T10:01:00.000Z',
        })
        expect(runs[0].steps).toHaveLength(1)
        expect(runs[0].steps[0].status).toBe('completed')
        expect(runs[0].steps[0].automaticApproval).toEqual({
            source: 'model_check',
            reason: 'A small change.',
        })
        expect(runs[1].endedAt).toBe(pausedAt.toISOString())
        expect(runs[1].steps[0].approval?.status).toBe('pending')

        const chats = new ChatRepository(db)
        expect((await chats.getByUserId(userId)).map((chat) => chat.id)).toEqual([chatId])
        expect(await chats.get(done.transcriptChatId)).toBeNull()
        expect(await chats.getSummary(userId, done.transcriptChatId)).toBeNull()
        expect(await chats.getSummaries(userId, [done.transcriptChatId])).toEqual([])
    })

    it('returns nothing for a chat without sub-agents', async () => {
        const chatId = await createTestChat(db, await createTestUser(db))
        await expect(repo.listForChat(chatId)).resolves.toEqual([])
    })
})

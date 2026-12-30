import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { eq, sql } from 'drizzle-orm'
import { ulid } from 'ulid'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatMessageRepository, ChatRepository } from './chats'
import * as schema from './schema'
import { createTestChat, createTestUser, startTestDb, stopTestDb } from './test-setup'

const connection = vi.hoisted(() => ({ db: undefined as unknown }))
vi.mock('./index', () => connection)

import {
    findScheduledChats,
    getRunOfChat,
    getScheduledTask,
    listScheduledTaskRuns,
    listScheduledTasks,
} from './scheduled-tasks'

let db: PostgresJsDatabase<typeof schema>
let messages: ChatMessageRepository
let chatRepo: ChatRepository
let userId: string

beforeAll(async () => {
    db = await startTestDb()
    connection.db = db
    messages = new ChatMessageRepository(db)
    chatRepo = new ChatRepository(db)
})

afterAll(async () => {
    await stopTestDb()
})

beforeEach(async () => {
    userId = await createTestUser(db)
})

async function addTask(
    values: Partial<typeof schema.scheduledTasks.$inferInsert> = {},
): Promise<string> {
    const id = ulid()
    await db.insert(schema.scheduledTasks).values({
        id,
        userId,
        name: 'Morning brief',
        instructions: 'Go through my calendar.',
        cron: '0 8 * * *',
        timezone: 'UTC',
        nextRunAt: new Date('2027-01-02T08:00:00Z'),
        ...values,
    })
    return id
}

async function addRun(
    taskId: string,
    status: 'completed' | 'waiting' | 'failed',
    scheduledFor: string,
): Promise<{ runId: string; chatId: string; answerId: string }> {
    const chatId = await createTestChat(db, userId, 'Morning brief')
    const asked = await messages.create(chatId, { role: 'user', content: 'Go through it.' })
    const answer = await messages.create(
        chatId,
        { role: 'assistant', content: [{ type: 'text', text: '**Two** meetings today.' }] },
        asked.id,
    )
    const runId = ulid()
    await db.insert(schema.scheduledTaskRuns).values({
        id: runId,
        taskId,
        chatId,
        trigger: 'schedule',
        status,
        scheduledFor: new Date(scheduledFor),
        // From Postgres, like the messages' times: a JS date can come out just before them.
        finishedAt: status === 'waiting' ? null : sql`clock_timestamp()`,
    })
    await db.update(schema.chats).set({ scheduledRunId: runId }).where(eq(schema.chats.id, chatId))
    return { runId, chatId, answerId: answer.id }
}

describe('listScheduledTasks', () => {
    it("lists the user's tasks by next run, with the latest and the waiting run", async () => {
        const once = await addTask({ cron: null, runAt: new Date(), nextRunAt: null })
        const later = await addTask({ nextRunAt: new Date('2027-01-03T08:00:00Z') })
        const sooner = await addTask()
        await addTask({ isDeleted: true })
        await addTask({ userId: await createTestUser(db) })
        const waiting = await addRun(sooner, 'waiting', '2026-12-28T08:00:00Z')
        const latest = await addRun(sooner, 'failed', '2026-12-29T08:00:00Z')

        const tasks = await listScheduledTasks(userId)

        expect(tasks.map((task) => task.id)).toEqual([sooner, later, once])
        expect(tasks[0].latestRun?.id).toBe(latest.runId)
        expect(tasks[0].waitingRun?.id).toBe(waiting.runId)
        expect(tasks[1].latestRun).toBeNull()
    })
})

describe('getScheduledTask', () => {
    it("doesn't return another user's task or a deleted one", async () => {
        const taskId = await addTask()
        expect((await getScheduledTask(userId, taskId))?.name).toBe('Morning brief')
        expect(await getScheduledTask(await createTestUser(db), taskId)).toBeNull()
        expect(await getScheduledTask(userId, await addTask({ isDeleted: true }))).toBeNull()
    })
})

describe('listScheduledTaskRuns', () => {
    it('previews what the run answered, not what was said later', async () => {
        const taskId = await addTask()
        const run = await addRun(taskId, 'completed', '2026-12-29T08:00:00Z')
        const reply = await messages.create(
            run.chatId,
            { role: 'user', content: 'And tomorrow?' },
            run.answerId,
        )
        await messages.create(run.chatId, { role: 'assistant', content: 'Nothing.' }, reply.id)

        const [row] = await listScheduledTaskRuns(taskId)

        expect(row.preview).toBe('Two meetings today.')
    })
})

describe('chats of scheduled runs', () => {
    it('join the chat list once the owner replies or stars them', async () => {
        const taskId = await addTask()
        const untouched = await addRun(taskId, 'completed', '2026-12-27T08:00:00Z')
        const replied = await addRun(taskId, 'completed', '2026-12-28T08:00:00Z')
        const starred = await addRun(taskId, 'completed', '2026-12-29T08:00:00Z')
        const listed = async () => (await chatRepo.getByUserId(userId)).map((chat) => chat.id)
        expect(await listed()).toEqual([])

        await messages.create(
            replied.chatId,
            { role: 'user', content: 'And tomorrow?' },
            replied.answerId,
        )
        await db
            .update(schema.chats)
            .set({ isStarred: true })
            .where(eq(schema.chats.id, starred.chatId))
        // An approval is saved as a tool result, which isn't a reply.
        await messages.create(
            untouched.chatId,
            {
                role: 'user',
                content: [{ type: 'tool_result', tool_use_id: 'tool_1', content: 'Sent' }],
            },
            untouched.answerId,
        )

        expect((await listed()).sort()).toEqual([replied.chatId, starred.chatId].sort())
    })

    it('are found by chat, until the task is deleted', async () => {
        const taskId = await addTask()
        const { chatId } = await addRun(taskId, 'completed', '2026-12-29T08:00:00Z')
        const ordinary = await createTestChat(db, userId)
        expect(await findScheduledChats(userId, [chatId, ordinary])).toEqual([{ chatId, taskId }])
        expect((await getRunOfChat(chatId))?.taskName).toBe('Morning brief')

        await db
            .update(schema.scheduledTasks)
            .set({ isDeleted: true })
            .where(eq(schema.scheduledTasks.id, taskId))

        expect(await findScheduledChats(userId, [chatId])).toEqual([])
        expect(await getRunOfChat(chatId)).toBeNull()
    })
})

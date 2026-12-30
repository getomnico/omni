import { and, desc, eq, inArray, sql } from 'drizzle-orm'
import { db } from './index'
import { chats, scheduledTaskRuns, scheduledTasks } from './schema'
import type { ScheduledTaskRecord, ScheduledTaskRunRecord } from './schema'
import type {
    ChatPageRun,
    ScheduledTask,
    ScheduledTaskRun,
    ScheduledTaskRunRow,
    ScheduledTaskSummary,
    TaskSchedule,
} from '$lib/types/scheduled-task'
import { plainPreview } from '$lib/utils/task-schedule'

// omni-ai writes these tables. Changes go through $lib/server/scheduled-tasks.

const RUNS_SHOWN = 50

function toSchedule(row: ScheduledTaskRecord): TaskSchedule {
    if (row.cron !== null) return { cron: row.cron, runAt: null, timezone: row.timezone }
    if (row.runAt !== null) return { cron: null, runAt: row.runAt, timezone: row.timezone }
    throw new Error(`Scheduled task ${row.id} has no schedule`)
}

function toTask(row: ScheduledTaskRecord): ScheduledTask {
    return {
        id: row.id,
        name: row.name,
        instructions: row.instructions,
        schedule: toSchedule(row),
        modelId: row.modelId,
        status: row.status,
        emailWhen: row.emailWhen,
        nextRunAt: row.nextRunAt,
        projectId: row.projectId,
    }
}

function toRun(row: ScheduledTaskRunRecord): ScheduledTaskRun {
    return {
        id: row.id,
        taskId: row.taskId,
        chatId: row.chatId,
        status: row.status,
        scheduledFor: row.scheduledFor,
        error: row.error,
    }
}

/** The next to run first, and those with no next run last. */
export async function listScheduledTasks(userId: string): Promise<ScheduledTaskSummary[]> {
    const tasks = await db
        .select()
        .from(scheduledTasks)
        .where(and(eq(scheduledTasks.userId, userId), eq(scheduledTasks.isDeleted, false)))
        .orderBy(sql`${scheduledTasks.nextRunAt} ASC NULLS LAST`, scheduledTasks.id)
    if (tasks.length === 0) return []

    const taskIds = tasks.map((task) => task.id)
    const [latest, waiting] = await Promise.all([
        db
            .selectDistinctOn([scheduledTaskRuns.taskId])
            .from(scheduledTaskRuns)
            .where(inArray(scheduledTaskRuns.taskId, taskIds))
            .orderBy(
                scheduledTaskRuns.taskId,
                desc(scheduledTaskRuns.scheduledFor),
                desc(scheduledTaskRuns.id),
            ),
        db
            .select()
            .from(scheduledTaskRuns)
            .where(
                and(
                    inArray(scheduledTaskRuns.taskId, taskIds),
                    eq(scheduledTaskRuns.status, 'waiting'),
                ),
            )
            .orderBy(scheduledTaskRuns.scheduledFor),
    ])
    const latestRuns = new Map(latest.map((run) => [run.taskId, toRun(run)]))
    const waitingRuns = new Map(waiting.map((run) => [run.taskId, toRun(run)]))
    return tasks.map((task) => ({
        ...toTask(task),
        latestRun: latestRuns.get(task.id) ?? null,
        waitingRun: waitingRuns.get(task.id) ?? null,
    }))
}

export async function getScheduledTask(
    userId: string,
    taskId: string,
): Promise<ScheduledTask | null> {
    const [task] = await db
        .select()
        .from(scheduledTasks)
        .where(
            and(
                eq(scheduledTasks.id, taskId),
                eq(scheduledTasks.userId, userId),
                eq(scheduledTasks.isDeleted, false),
            ),
        )
        .limit(1)
    return task ? toTask(task) : null
}

/** The latest runs of a task, newest first. */
export async function listScheduledTaskRuns(taskId: string): Promise<ScheduledTaskRunRow[]> {
    const rows = await db
        .select({
            run: scheduledTaskRuns,
            // What the owner and Omni said after the run doesn't belong to its result. Cut in
            // SQL with room for the Markdown that the preview leaves out.
            answer: sql<string | null>`(
                SELECT left(cm.content_text, 400)
                FROM chat_messages cm
                WHERE cm.chat_id = "scheduled_task_runs"."chat_id"
                  AND cm.message->>'role' = 'assistant'
                  AND cm.content_text <> ''
                  AND cm.created_at <= COALESCE("scheduled_task_runs"."finished_at", NOW())
                ORDER BY cm.message_seq_num DESC
                LIMIT 1
            )`,
        })
        .from(scheduledTaskRuns)
        .where(eq(scheduledTaskRuns.taskId, taskId))
        .orderBy(desc(scheduledTaskRuns.scheduledFor), desc(scheduledTaskRuns.id))
        .limit(RUNS_SHOWN)
    return rows.map(({ run, answer }) => ({
        ...toRun(run),
        preview: answer === null ? null : plainPreview(answer),
    }))
}

/** The run a chat belongs to, unless its task was deleted. */
export async function getRunOfChat(chatId: string): Promise<ChatPageRun | null> {
    const [run] = await db
        .select({
            taskId: scheduledTasks.id,
            taskName: scheduledTasks.name,
            timezone: scheduledTasks.timezone,
            scheduledFor: scheduledTaskRuns.scheduledFor,
        })
        .from(chats)
        .innerJoin(scheduledTaskRuns, eq(scheduledTaskRuns.id, chats.scheduledRunId))
        .innerJoin(scheduledTasks, eq(scheduledTasks.id, scheduledTaskRuns.taskId))
        .where(and(eq(chats.id, chatId), eq(scheduledTasks.isDeleted, false)))
        .limit(1)
    return run ?? null
}

/** Which of these chats are runs of the user's scheduled tasks. */
export async function findScheduledChats(
    userId: string,
    chatIds: string[],
): Promise<{ chatId: string; taskId: string }[]> {
    if (chatIds.length === 0) return []
    return await db
        .select({ chatId: chats.id, taskId: scheduledTasks.id })
        .from(chats)
        .innerJoin(scheduledTaskRuns, eq(scheduledTaskRuns.id, chats.scheduledRunId))
        .innerJoin(scheduledTasks, eq(scheduledTasks.id, scheduledTaskRuns.taskId))
        .where(
            and(
                inArray(chats.id, chatIds),
                eq(chats.userId, userId),
                eq(chats.isDeleted, false),
                eq(scheduledTasks.isDeleted, false),
            ),
        )
}

import { and, asc, eq } from 'drizzle-orm'
import type { PostgresJsDatabase } from 'drizzle-orm/postgres-js'
import { db } from './index'
import { agentRuns, chatMessages, models } from './schema'
import * as schema from './schema'
import { parseSubagentStatus, type SubagentRunView } from '$lib/types/subagent'
import { ToolApprovalStatus } from '$lib/types/message'
import { readSubagentTranscript } from '$lib/utils/subagents'
import { ToolApprovalRepository } from './tool-approvals'

export class SubagentRunRepository {
    private db: PostgresJsDatabase<typeof schema>

    constructor(dbInstance: PostgresJsDatabase<typeof schema> = db) {
        this.db = dbInstance
    }

    async listForChat(chatId: string): Promise<SubagentRunView[]> {
        const rows = await this.db
            .select({ run: agentRuns, modelDisplayName: models.displayName })
            .from(agentRuns)
            .leftJoin(models, eq(models.id, agentRuns.modelId))
            .where(and(eq(agentRuns.chatId, chatId), eq(agentRuns.triggerType, 'subagent')))
            .orderBy(asc(agentRuns.startedAt), asc(agentRuns.taskIndex))
        if (rows.length === 0) return []

        const messages = await this.db
            .select({
                chatId: chatMessages.chatId,
                message: chatMessages.message,
                createdAt: chatMessages.createdAt,
            })
            .from(chatMessages)
            .innerJoin(agentRuns, eq(agentRuns.transcriptChatId, chatMessages.chatId))
            .where(and(eq(agentRuns.chatId, chatId), eq(agentRuns.triggerType, 'subagent')))
            .orderBy(asc(chatMessages.messageSeqNum))

        const automaticApprovals = new Map(
            (await new ToolApprovalRepository(this.db).getAutomaticForChat(chatId)).flatMap(
                ({ toolCallId, agentRunId, approval }) =>
                    agentRunId === null ? [] : [[`${agentRunId}:${toolCallId}`, approval]],
            ),
        )

        return rows.map(({ run, modelDisplayName }) => {
            const { toolCallId, taskIndex, title, startedAt } = run
            if (toolCallId === null || taskIndex === null || title === null || !startedAt) {
                throw new Error(`Sub-agent run ${run.id} is missing required fields`)
            }
            const status = parseSubagentStatus(run.status)
            const transcript = messages.filter((row) => row.chatId === run.transcriptChatId)
            const { steps: toolSteps, sourceCount } = readSubagentTranscript(
                transcript.map((row) => row.message),
            )
            const steps = toolSteps.map((step) => ({
                ...step,
                automaticApproval: automaticApprovals.get(`${run.id}:${step.toolUse.id}`),
            }))
            // A paused run has no end time; it stopped when it saved its last message.
            const pausedAt =
                status === 'waiting_for_approval'
                    ? (transcript.at(-1)?.createdAt ?? startedAt)
                    : null

            return {
                runId: run.id,
                toolCallId,
                taskIndex,
                title,
                modelName: modelDisplayName ?? run.modelName,
                status,
                error: run.errorMessage,
                report: run.summary,
                tokens: run.inputTokens + run.outputTokens,
                sourceCount,
                startedAt: startedAt.toISOString(),
                endedAt: (run.completedAt ?? pausedAt)?.toISOString() ?? null,
                // While paused, the calls without a result are the ones the
                // user is asked about.
                steps:
                    status === 'waiting_for_approval'
                        ? steps.map((step) =>
                              step.status === 'running' && !step.automaticApproval
                                  ? {
                                        ...step,
                                        approval: {
                                            approvalId: run.id,
                                            status: ToolApprovalStatus.Pending,
                                        },
                                    }
                                  : step,
                          )
                        : steps,
            }
        })
    }
}

export const subagentRunRepository = new SubagentRunRepository()

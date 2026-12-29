import { skipApprovalsEnabled } from '$lib/server/db/configuration'
import type { PageServerLoad } from './$types.js'
import { requireActiveUser } from '$lib/server/authHelpers.js'
import { error } from '@sveltejs/kit'
import { sql } from 'drizzle-orm'
import { db } from '$lib/server/db/index.js'
import { ChatRepository } from '$lib/server/db/chats.js'
import { getReadableDocumentTitles } from '$lib/server/db/documents.js'
import { listAllActiveModels } from '$lib/server/db/model-providers.js'
import { fetchAIModels, isAutoAvailable, modelRouting } from '$lib/server/ai-models.js'
import { ProjectAttachmentRepository, ProjectRepository } from '$lib/server/db/projects.js'

export const load: PageServerLoad = async ({ locals, params }) => {
    const { user } = requireActiveUser(locals)

    const project = await new ProjectRepository().get(params.projectId)
    if (!project || project.userId !== user.id) {
        error(404, 'Project not found')
    }

    const [attachments, chats, allModels, aiModels] = await Promise.all([
        new ProjectAttachmentRepository().listForProject(project.id),
        new ChatRepository().getByUserId(user.id, { projectId: project.id, limit: 50 }),
        listAllActiveModels(),
        fetchAIModels(),
    ])
    const models = allModels.map((model) => ({
        id: model.id,
        displayName: model.displayName,
        providerType: model.providerType,
        isDefault: model.isDefault,
        routing: modelRouting(aiModels, model.id),
        supportsVision: aiModels.get(model.id)?.supportsVision ?? null,
    }))

    const documentIds = attachments
        .filter((a) => a.attachmentType === 'document' && a.documentId)
        .map((a) => a.documentId as string)
    const documentTitles = await getReadableDocumentTitles(user.email, documentIds)

    const uploadIds = attachments
        .filter((a) => a.attachmentType === 'upload' && a.uploadId)
        .map((a) => a.uploadId as string)
    let uploadsById: Record<string, { filename: string }> = {}
    if (uploadIds.length > 0) {
        const rows = await db.execute<{ id: string; filename: string }>(
            sql`SELECT id, filename FROM uploads WHERE id IN (SELECT json_array_elements_text(${JSON.stringify(uploadIds)}::json))`,
        )
        uploadsById = Object.fromEntries(rows.map((row) => [row.id, { filename: row.filename }]))
    }

    return {
        user,
        project,
        chats,
        models,
        autoAvailable: isAutoAvailable(aiModels),
        skipApprovalsEnabled: await skipApprovalsEnabled(),
        attachments: attachments.map((attachment) => ({
            id: attachment.id,
            attachmentType: attachment.attachmentType,
            uploadId: attachment.uploadId,
            documentId: attachment.documentId,
            addedAt: attachment.addedAt,
            title:
                attachment.attachmentType === 'document' && attachment.documentId
                    ? (documentTitles.get(attachment.documentId) ?? 'Unavailable document')
                    : attachment.uploadId
                      ? (uploadsById[attachment.uploadId]?.filename ?? 'Unavailable file')
                      : null,
        })),
    }
}

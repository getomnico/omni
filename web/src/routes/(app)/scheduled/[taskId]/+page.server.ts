import { error } from '@sveltejs/kit'
import { fetchAIModels, isAutoAvailable } from '$lib/server/ai-models.js'
import { requireActiveUser } from '$lib/server/authHelpers.js'
import { scheduledTasksEnabled } from '$lib/server/db/configuration.js'
import { listAllActiveModels } from '$lib/server/db/model-providers.js'
import { getScheduledTask, listScheduledTaskRuns } from '$lib/server/db/scheduled-tasks.js'
import { getEmailProvider } from '$lib/server/email/factory.js'
import type { PageServerLoad } from './$types.js'

export const load: PageServerLoad = async ({ locals, params, depends }) => {
    const { user } = requireActiveUser(locals)
    depends('app:scheduled')
    const task = await getScheduledTask(user.id, params.taskId)
    if (!task) error(404, 'Task not found')

    const [runs, models, aiModels, emailProvider, enabled] = await Promise.all([
        listScheduledTaskRuns(task.id),
        listAllActiveModels(),
        fetchAIModels(),
        getEmailProvider(),
        scheduledTasksEnabled(),
    ])
    return {
        user,
        task,
        runs,
        models: models.map(({ id, displayName, providerType }) => ({
            id,
            displayName,
            providerType,
        })),
        autoAvailable: isAutoAvailable(aiModels),
        canEmail: emailProvider !== null,
        enabled,
    }
}

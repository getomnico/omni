import { requireActiveUser } from '$lib/server/authHelpers.js'
import { scheduledTasksEnabled } from '$lib/server/db/configuration.js'
import { listScheduledTasks } from '$lib/server/db/scheduled-tasks.js'
import type { PageServerLoad } from './$types.js'

export const load: PageServerLoad = async ({ locals, depends }) => {
    const { user } = requireActiveUser(locals)
    depends('app:scheduled')
    const [tasks, enabled] = await Promise.all([
        listScheduledTasks(user.id),
        scheduledTasksEnabled(),
    ])
    return { user, tasks, enabled }
}
